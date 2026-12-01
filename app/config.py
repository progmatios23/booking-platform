"""Configuracao por ambiente. Nenhum segredo tem valor padrao."""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_DATABASE_URL = "sqlite:///./booking.db"
DEFAULT_TIMEZONE = "America/Sao_Paulo"


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    database_url: str = DEFAULT_DATABASE_URL
    public_base_url: str = "http://localhost:8000"
    default_timezone: str = DEFAULT_TIMEZONE
    admin_token: str = ""
    allow_past: bool = False
    slot_buffer_minutes: int = 0

    google_client_id: str = ""
    google_client_secret: str = ""
    google_refresh_token: str = ""
    google_calendar_id: str = "primary"
    google_sync: bool = True

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Settings":
        env = os.environ if env is None else env
        return cls(
            database_url=env.get("DATABASE_URL") or env.get("BOOKING_DATABASE_URL")
            or DEFAULT_DATABASE_URL,
            public_base_url=env.get("BOOKING_PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/"),
            default_timezone=env.get("BOOKING_TIMEZONE", DEFAULT_TIMEZONE),
            admin_token=env.get("BOOKING_ADMIN_TOKEN", ""),
            allow_past=_bool(env.get("BOOKING_ALLOW_PAST")),
            slot_buffer_minutes=int(env.get("BOOKING_SLOT_BUFFER_MINUTES", "0") or 0),
            google_client_id=env.get("GOOGLE_CLIENT_ID", ""),
            google_client_secret=env.get("GOOGLE_CLIENT_SECRET", ""),
            google_refresh_token=env.get("GOOGLE_REFRESH_TOKEN", ""),
            google_calendar_id=env.get("GOOGLE_CALENDAR_ID", "primary") or "primary",
            google_sync=_bool(env.get("GOOGLE_CALENDAR_SYNC"), default=True),
        )

    def google_configured(self) -> bool:
        return bool(
            self.google_client_id
            and self.google_client_secret
            and self.google_refresh_token
        )
