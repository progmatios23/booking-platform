"""Geracao de ICS (RFC 5545) como fallback quando nao ha Google Calendar.

Regras respeitadas: CRLF, dobra em 75 octetos, escape de `\\`, `;`, `,` e quebra
de linha, datas em UTC com `Z`, `UID` estavel por agendamento.
"""

from __future__ import annotations

from datetime import datetime
from urllib.parse import urlsplit

from .models import Appointment, Professional, Service
from .timeutil import UTC, from_naive_utc

PRODID = "-//progmatios23//booking-platform//PT-BR"
FOLD_LIMIT = 75


def escape_text(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def fold(line: str) -> str:
    """Dobra a linha sem cortar caractere UTF-8 ao meio."""
    chunks: list[str] = []
    current = ""
    size = 0
    for char in line:
        width = len(char.encode("utf-8"))
        limit = FOLD_LIMIT if not chunks else FOLD_LIMIT - 1
        if size + width > limit:
            chunks.append(current)
            current = ""
            size = 0
        current += char
        size += width
    chunks.append(current)
    return "\r\n ".join(chunks)


def _stamp(value: datetime) -> str:
    return from_naive_utc(value).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _uid(appointment: Appointment, base_url: str) -> str:
    host = urlsplit(base_url).hostname or "localhost"
    return f"{appointment.id}@{host}"


def _event_lines(
    appointment: Appointment,
    professional: Professional,
    service: Service,
    base_url: str,
    dtstamp: datetime,
) -> list[str]:
    status = "CANCELLED" if appointment.status == "cancelled" else "CONFIRMED"
    description = (
        f"Cliente: {appointment.customer_name}\n"
        f"E-mail: {appointment.customer_email}\n"
        f"Servico: {service.name}\n"
        f"Profissional: {professional.name}"
    )
    if appointment.notes:
        description += f"\nObs: {appointment.notes}"

    return [
        "BEGIN:VEVENT",
        f"UID:{_uid(appointment, base_url)}",
        f"DTSTAMP:{_stamp(from_naive_utc(dtstamp))}",
        f"DTSTART:{_stamp(appointment.starts_at)}",
        f"DTEND:{_stamp(appointment.ends_at)}",
        f"SUMMARY:{escape_text(service.name + ' - ' + appointment.customer_name)}",
        f"DESCRIPTION:{escape_text(description)}",
        f"LOCATION:{escape_text(professional.name)}",
        f"STATUS:{status}",
        "SEQUENCE:0",
        "TRANSP:OPAQUE",
        "END:VEVENT",
    ]


def _calendar(lines: list[str], dtstamp: datetime) -> str:
    header = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:Agenda",
        f"X-WR-TIMEZONE:{UTC}",
    ]
    footer = ["END:VCALENDAR"]
    rendered = header + lines + footer
    return "\r\n".join(fold(line) for line in rendered) + "\r\n"


def appointment_ics(
    appointment: Appointment,
    professional: Professional,
    service: Service,
    *,
    base_url: str = "http://localhost:8000",
    dtstamp: datetime | None = None,
) -> str:
    stamp = dtstamp or datetime.now(UTC)
    return _calendar(
        _event_lines(appointment, professional, service, base_url, stamp), stamp
    )


def calendar_ics(
    rows: list[tuple[Appointment, Professional, Service]],
    *,
    base_url: str = "http://localhost:8000",
    dtstamp: datetime | None = None,
) -> str:
    stamp = dtstamp or datetime.now(UTC)
    lines: list[str] = []
    for appointment, professional, service in rows:
        lines.extend(
            _event_lines(appointment, professional, service, base_url, stamp)
        )
    return _calendar(lines, stamp)
