"""Conversao entre UTC (banco) e fuso do profissional (API)."""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

UTC = timezone.utc


class InvalidTimezone(ValueError):
    pass


def load_timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise InvalidTimezone(f"fuso desconhecido: {name}") from exc


def to_utc(value: datetime) -> datetime:
    """Converte para UTC aware. Datetime sem fuso e tratado como UTC (nunca local)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def to_naive_utc(value: datetime) -> datetime:
    """Formato gravado no SQLite: UTC sem tzinfo."""
    return to_utc(value).replace(tzinfo=None)


def from_naive_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def local_date_bounds(day: str, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """[00:00, 24:00) do dia local, em UTC. `day` no formato YYYY-MM-DD."""
    try:
        day_date = datetime.strptime(day, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError("data precisa estar no formato YYYY-MM-DD") from exc
    start_local = datetime.combine(day_date, time(0, 0), tzinfo=tz)
    end_local = datetime.combine(day_date + timedelta(days=1), time(0, 0), tzinfo=tz)
    return start_local.astimezone(UTC), end_local.astimezone(UTC)


def format_local(value: datetime, tz: ZoneInfo) -> str:
    return from_naive_utc(value).astimezone(tz).isoformat()
