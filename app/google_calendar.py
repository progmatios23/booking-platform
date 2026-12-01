"""Google Calendar via OAuth2 refresh token.

Fluxo: troca `refresh_token` por access token, cria ou remove evento na agenda
do profissional. Tudo best-effort: se o Google falhar, o agendamento local
continua valido e a resposta informa `google_sync_status=failed`.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote

import httpx

from .config import Settings
from .models import Appointment, Professional, Service
from .timeutil import UTC, from_naive_utc, load_timezone

TOKEN_URL = "https://oauth2.googleapis.com/token"
CALENDAR_BASE = "https://www.googleapis.com/calendar/v3"


class GoogleCalendarError(RuntimeError):
    pass


@dataclass
class _CachedToken:
    value: str
    expires_at: float


class GoogleCalendar:
    def __init__(
        self,
        settings: Settings,
        http: httpx.Client | None = None,
        clock=time.time,
    ):
        if not settings.google_configured():
            raise GoogleCalendarError(
                "faltam GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET ou GOOGLE_REFRESH_TOKEN"
            )
        self.settings = settings
        self.http = http or httpx.Client(timeout=15)
        self.clock = clock
        self._token: _CachedToken | None = None

    # -- OAuth ------------------------------------------------------------
    def access_token(self) -> str:
        if self._token and self._token.expires_at - 60 > self.clock():
            return self._token.value

        response = self.http.post(
            TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "client_id": self.settings.google_client_id,
                "client_secret": self.settings.google_client_secret,
                "refresh_token": self.settings.google_refresh_token,
            },
        )
        try:
            body = response.json()
        except ValueError:
            raise GoogleCalendarError(
                f"token do Google respondeu {response.status_code} sem JSON"
            ) from None
        if response.status_code >= 400 or "access_token" not in body:
            raise GoogleCalendarError(
                "refresh do Google falhou: "
                f"{body.get('error', response.status_code)} {body.get('error_description', '')}".strip()
            )

        expires_in = int(body.get("expires_in", 3600))
        self._token = _CachedToken(body["access_token"], self.clock() + expires_in)
        return self._token.value

    # -- eventos ----------------------------------------------------------
    def calendar_url(self) -> str:
        calendar_id = quote(self.settings.google_calendar_id, safe="")
        return f"{CALENDAR_BASE}/calendars/{calendar_id}/events"

    def _event_body(
        self, appointment: Appointment, professional: Professional, service: Service
    ) -> dict:
        tz = load_timezone(professional.timezone)
        start = from_naive_utc(appointment.starts_at).astimezone(tz)
        end = from_naive_utc(appointment.ends_at).astimezone(tz)
        description = (
            f"Cliente: {appointment.customer_name}\n"
            f"E-mail: {appointment.customer_email}\n"
            f"Servico: {service.name}"
        )
        if appointment.notes:
            description += f"\nObs: {appointment.notes}"
        return {
            "summary": f"{service.name} - {appointment.customer_name}",
            "description": description,
            "location": professional.name,
            "start": {"dateTime": start.isoformat(), "timeZone": professional.timezone},
            "end": {"dateTime": end.isoformat(), "timeZone": professional.timezone},
            "extendedProperties": {"private": {"booking_id": appointment.id}},
        }

    def create_event(
        self, appointment: Appointment, professional: Professional, service: Service
    ) -> str:
        response = self.http.post(
            self.calendar_url(),
            headers={"Authorization": f"Bearer {self.access_token()}"},
            json=self._event_body(appointment, professional, service),
        )
        if response.status_code >= 400:
            raise GoogleCalendarError(
                f"criar evento falhou: HTTP {response.status_code} {response.text[:200]}"
            )
        body = response.json()
        event_id = body.get("id")
        if not event_id:
            raise GoogleCalendarError("Google nao devolveu id do evento")
        return str(event_id)

    def delete_event(self, event_id: str) -> None:
        response = self.http.delete(
            f"{self.calendar_url()}/{quote(event_id, safe='')}",
            headers={"Authorization": f"Bearer {self.access_token()}"},
        )
        if response.status_code in (200, 204, 404, 410):
            return
        raise GoogleCalendarError(
            f"remover evento falhou: HTTP {response.status_code} {response.text[:200]}"
        )


def now_utc() -> datetime:  # pragma: no cover - atalho de leitura
    return datetime.now(UTC)
