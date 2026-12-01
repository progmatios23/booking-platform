"""Contratos de entrada e saida da API."""

from __future__ import annotations

from datetime import date, datetime, time

from pydantic import AwareDatetime, BaseModel, Field, field_validator, model_validator

from .models import Appointment, Professional, Service
from .timeutil import format_local, from_naive_utc, load_timezone

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class ProfessionalIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    timezone: str = "America/Sao_Paulo"
    work_start: time = time(9, 0)
    work_end: time = time(18, 0)
    slot_minutes: int = Field(default=30, ge=10, le=240)

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, value: str) -> str:
        load_timezone(value)
        return value

    @model_validator(mode="after")
    def _window(self) -> "ProfessionalIn":
        start = self.work_start.hour * 60 + self.work_start.minute
        end = self.work_end.hour * 60 + self.work_end.minute
        if end <= start:
            raise ValueError("work_end precisa ser depois de work_start")
        if (end - start) % self.slot_minutes != 0:
            raise ValueError("a janela precisa ser multipla de slot_minutes")
        return self


class ProfessionalOut(BaseModel):
    id: int
    name: str
    timezone: str
    work_start: time
    work_end: time
    slot_minutes: int

    @classmethod
    def from_model(cls, professional: Professional) -> "ProfessionalOut":
        return cls(
            id=professional.id,
            name=professional.name,
            timezone=professional.timezone,
            work_start=professional.work_start,
            work_end=professional.work_end,
            slot_minutes=professional.slot_minutes,
        )


class ServiceIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    duration_minutes: int = Field(default=60, ge=10, le=480)
    price_cents: int = Field(default=0, ge=0)


class ServiceOut(BaseModel):
    id: int
    name: str
    duration_minutes: int
    price_cents: int

    @classmethod
    def from_model(cls, service: Service) -> "ServiceOut":
        return cls(
            id=service.id,
            name=service.name,
            duration_minutes=service.duration_minutes,
            price_cents=service.price_cents,
        )


class AppointmentIn(BaseModel):
    professional_id: int
    service_id: int
    starts_at: AwareDatetime
    customer_name: str = Field(min_length=1, max_length=120)
    customer_email: str = Field(pattern=EMAIL_PATTERN, max_length=200)
    customer_phone: str = Field(default="", max_length=40)
    notes: str = Field(default="", max_length=2000)
    timezone: str | None = Field(
        default=None, description="fuso usado na resposta; padrao: fuso do profissional"
    )

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, value: str | None) -> str | None:
        if value:
            load_timezone(value)
        return value


class AppointmentOut(BaseModel):
    id: str
    status: str
    professional_id: int
    service_id: int
    customer_name: str
    customer_email: str
    customer_phone: str
    notes: str
    starts_at: datetime
    ends_at: datetime
    starts_at_local: str
    ends_at_local: str
    timezone: str
    google_sync_status: str
    google_event_id: str | None = None

    @classmethod
    def from_model(cls, appointment: Appointment, timezone: str) -> "AppointmentOut":
        tz = load_timezone(timezone)
        return cls(
            id=appointment.id,
            status=appointment.status,
            professional_id=appointment.professional_id,
            service_id=appointment.service_id,
            customer_name=appointment.customer_name,
            customer_email=appointment.customer_email,
            customer_phone=appointment.customer_phone,
            notes=appointment.notes,
            starts_at=from_naive_utc(appointment.starts_at),
            ends_at=from_naive_utc(appointment.ends_at),
            starts_at_local=format_local(appointment.starts_at, tz),
            ends_at_local=format_local(appointment.ends_at, tz),
            timezone=timezone,
            google_sync_status=appointment.google_sync_status,
            google_event_id=appointment.google_event_id,
        )


class SlotOut(BaseModel):
    start_utc: datetime
    end_utc: datetime
    start_local: str
    end_local: str
    available: bool = Field(description="false quando ocupado, no passado ou fora da grade")


class AvailabilityOut(BaseModel):
    professional_id: int
    date: date
    timezone: str
    service_id: int | None
    slots: list[SlotOut]
