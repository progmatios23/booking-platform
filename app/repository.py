"""Regras de agenda: janela de trabalho, conflito e disponibilidade.

O banco guarda UTC. Cada operacao converte para o fuso do profissional so na
hora de validar a janela e de montar os slots.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Iterable
from uuid import uuid4

from sqlalchemy import exists, insert, literal, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import Appointment, Professional, Service
from .timeutil import (
    UTC,
    InvalidTimezone,
    from_naive_utc,
    load_timezone,
    local_date_bounds,
    to_naive_utc,
    to_utc,
)

STATUS_CONFIRMED = "confirmed"
STATUS_CANCELLED = "cancelled"


class NotFound(LookupError):
    pass


class Conflict(RuntimeError):
    """Horario ja ocupado por outro agendamento confirmado."""


class ValidationError(ValueError):
    """Fora da janela de atendimento, no passado ou dado inconsistente."""


@dataclass(frozen=True)
class Slot:
    start: datetime  # aware UTC
    end: datetime
    available: bool


def _minutes(value: time) -> int:
    return value.hour * 60 + value.minute


def _overlap_condition(
    professional_id: int, start: datetime, end: datetime, buffer_minutes: int
) -> tuple:
    buffer = timedelta(minutes=buffer_minutes)
    return (
        Appointment.professional_id == professional_id,
        Appointment.status == STATUS_CONFIRMED,
        Appointment.starts_at < end + buffer,
        Appointment.ends_at > start - buffer,
    )


def _validate_window(
    professional: Professional,
    service: Service,
    start_utc: datetime,
    end_utc: datetime,
    now: datetime,
    allow_past: bool,
) -> None:
    if not professional.active:
        raise ValidationError(f"profissional {professional.name} esta inativo")
    if not service.active:
        raise ValidationError(f"servico {service.name} esta inativo")

    tz = load_timezone(professional.timezone)
    local_start = start_utc.astimezone(tz)
    local_end = end_utc.astimezone(tz)

    if local_start.date() != local_end.date():
        raise ValidationError("agendamento nao pode atravessar a meia-noite")
    if local_start.weekday() >= 5:
        raise ValidationError("atendimento so de segunda a sexta")

    work_start = professional.work_start
    work_end = professional.work_end
    if local_start.time() < work_start or local_end.time() > work_end:
        raise ValidationError(
            f"fora do horario de atendimento ({work_start.strftime('%H:%M')}"
            f"-{work_end.strftime('%H:%M')} {professional.timezone})"
        )

    offset = _minutes(local_start.time()) - _minutes(work_start)
    if offset % professional.slot_minutes != 0:
        raise ValidationError(
            f"inicio precisa cair na grade de {professional.slot_minutes} minutos"
        )

    if not allow_past and start_utc < now:
        raise ValidationError("nao e possivel agendar no passado")


def create_appointment(
    session: Session,
    *,
    professional: Professional,
    service: Service,
    starts_at: datetime,
    customer_name: str,
    customer_email: str,
    customer_phone: str = "",
    notes: str = "",
    now: datetime | None = None,
    allow_past: bool = False,
    buffer_minutes: int = 0,
) -> Appointment:
    """Grava o agendamento em uma unica instrucao INSERT ... SELECT ... WHERE NOT EXISTS.

    A checagem de conflito e a insercao acontecem na mesma instrucao: no SQLite
    (um escritor por vez) duas requisicoes simultaneas nao passam pela mesma
    janela livre. O indice unico parcial cobre o caso de horario exato repetido.
    """
    current = now or datetime.now(UTC)
    start_utc = to_utc(starts_at)
    end_utc = start_utc + timedelta(minutes=service.duration_minutes)
    _validate_window(professional, service, start_utc, end_utc, current, allow_past)

    start_naive = to_naive_utc(start_utc)
    end_naive = to_naive_utc(end_utc)
    appointment_id = str(uuid4())

    overlap = exists().where(
        *_overlap_condition(professional.id, start_naive, end_naive, buffer_minutes)
    )

    values: list[tuple[str, object]] = [
        ("id", appointment_id),
        ("professional_id", professional.id),
        ("service_id", service.id),
        ("customer_name", customer_name.strip()),
        ("customer_email", customer_email.strip()),
        ("customer_phone", customer_phone.strip()),
        ("notes", notes.strip()),
        ("starts_at", start_naive),
        ("ends_at", end_naive),
        ("status", STATUS_CONFIRMED),
        ("created_at", to_naive_utc(current)),
        ("google_sync_status", "pending"),
    ]
    table = Appointment.__table__
    literal_select = select(
        *[literal(value, type_=table.c[name].type) for name, value in values]
    )
    statement = insert(Appointment).from_select(
        [name for name, _ in values], literal_select.where(~overlap)
    )

    try:
        result = session.execute(statement)
    except IntegrityError as exc:
        raise Conflict("horario ja ocupado para este profissional") from exc
    if result.rowcount == 0:
        raise Conflict("horario ja ocupado para este profissional")
    session.flush()
    appointment = session.get(Appointment, appointment_id)
    if appointment is None:  # pragma: no cover - defensivo
        raise RuntimeError("agendamento inserido mas nao encontrado")
    return appointment


def get_appointment(session: Session, appointment_id: str) -> Appointment:
    appointment = session.get(Appointment, appointment_id)
    if appointment is None:
        raise NotFound(f"agendamento {appointment_id} nao existe")
    return appointment


def cancel_appointment(
    session: Session, appointment_id: str, now: datetime | None = None
) -> Appointment:
    appointment = get_appointment(session, appointment_id)
    if appointment.status == STATUS_CANCELLED:
        return appointment
    current = now or datetime.now(UTC)
    appointment.status = STATUS_CANCELLED
    appointment.cancelled_at = to_naive_utc(current)
    session.flush()
    return appointment


def day_slots(
    session: Session,
    professional: Professional,
    day: date,
    *,
    service: Service | None = None,
    now: datetime | None = None,
    allow_past: bool = False,
    buffer_minutes: int = 0,
) -> list[Slot]:
    tz = load_timezone(professional.timezone)
    start_utc, end_utc = local_date_bounds(day.isoformat(), tz)
    current = now or datetime.now(UTC)

    existing = session.execute(
        select(Appointment.starts_at, Appointment.ends_at).where(
            Appointment.professional_id == professional.id,
            Appointment.status == STATUS_CONFIRMED,
            Appointment.starts_at < to_naive_utc(end_utc) + timedelta(days=1),
            Appointment.ends_at > to_naive_utc(start_utc) - timedelta(days=1),
        )
    ).all()
    busy = [
        (from_naive_utc(row.starts_at), from_naive_utc(row.ends_at)) for row in existing
    ]

    if day.weekday() >= 5:
        return []

    duration = timedelta(
        minutes=service.duration_minutes if service else professional.slot_minutes
    )
    buffer = timedelta(minutes=buffer_minutes)

    cursor = datetime.combine(day, professional.work_start, tzinfo=tz)
    closing = datetime.combine(day, professional.work_end, tzinfo=tz)
    step = timedelta(minutes=professional.slot_minutes)
    slots: list[Slot] = []

    while cursor + duration <= closing:
        slot_start = cursor.astimezone(UTC)
        slot_end = (cursor + duration).astimezone(UTC)
        available = not any(
            slot_start < busy_end + buffer and busy_start < slot_end + buffer
            for busy_start, busy_end in busy
        )
        if not allow_past and slot_start < current:
            available = False
        slots.append(Slot(start=slot_start, end=slot_end, available=available))
        cursor += step

    return slots


def list_professionals(session: Session) -> Iterable[Professional]:
    return session.scalars(
        select(Professional).where(Professional.active.is_(True)).order_by(Professional.id)
    )


def create_professional(
    session: Session,
    *,
    name: str,
    timezone: str = "America/Sao_Paulo",
    work_start: time = time(9, 0),
    work_end: time = time(18, 0),
    slot_minutes: int = 30,
) -> Professional:
    load_timezone(timezone)
    if _minutes(work_end) <= _minutes(work_start):
        raise ValidationError("work_end precisa ser depois de work_start")
    if slot_minutes <= 0:
        raise ValidationError("slot_minutes precisa ser maior que zero")
    professional = Professional(
        name=name.strip(),
        timezone=timezone,
        work_start=work_start,
        work_end=work_end,
        slot_minutes=slot_minutes,
        active=True,
    )
    session.add(professional)
    session.flush()
    return professional


def create_service(
    session: Session, *, name: str, duration_minutes: int = 60, price_cents: int = 0
) -> Service:
    if duration_minutes <= 0:
        raise ValidationError("duration_minutes precisa ser maior que zero")
    service = Service(
        name=name.strip(),
        duration_minutes=duration_minutes,
        price_cents=price_cents,
        active=True,
    )
    session.add(service)
    session.flush()
    return service


def get_professional(session: Session, professional_id: int) -> Professional:
    professional = session.get(Professional, professional_id)
    if professional is None:
        raise NotFound(f"profissional {professional_id} nao existe")
    return professional


def get_service(session: Session, service_id: int) -> Service:
    service = session.get(Service, service_id)
    if service is None:
        raise NotFound(f"servico {service_id} nao existe")
    return service


__all__ = [
    "Conflict",
    "InvalidTimezone",
    "NotFound",
    "Slot",
    "ValidationError",
    "cancel_appointment",
    "create_appointment",
    "create_professional",
    "create_service",
    "day_slots",
    "get_appointment",
    "get_professional",
    "get_service",
    "list_professionals",
]
