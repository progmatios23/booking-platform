from __future__ import annotations

import json
from dataclasses import replace

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.config import Settings
from app.google_calendar import GoogleCalendar, GoogleCalendarError
from app.main import create_app

TOKEN_URL = "https://oauth2.googleapis.com/token"
EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"


@pytest.fixture
def google_settings(settings):
    return replace(
        settings,
        google_client_id="client-id.apps.googleusercontent.com",
        google_client_secret="client-secret",
        google_refresh_token="refresh-token",
        google_calendar_id="primary",
    )


@pytest.fixture
def google_client(google_settings):
    with TestClient(create_app(google_settings)) as client:
        yield client


def seed(client):
    professional = client.post(
        "/professionals",
        json={"name": "Dra. Ana", "timezone": "America/Sao_Paulo"},
    ).json()
    service = client.post(
        "/services", json={"name": "Consulta", "duration_minutes": 60}
    ).json()
    return professional, service


def payload(professional, service, day, hour=9):
    return {
        "professional_id": professional["id"],
        "service_id": service["id"],
        "starts_at": f"{day.isoformat()}T{hour:02d}:00:00-03:00",
        "customer_name": "Carlos Souza",
        "customer_email": "carlos@example.com",
    }


@pytest.fixture
def token_response():
    return httpx.Response(
        200, json={"access_token": "ya29.fake", "expires_in": 3600}
    )


def test_sync_cria_evento(google_client, next_weekday):
    professional, service = seed(google_client)
    event = httpx.Response(200, json={"id": "evt-1", "status": "confirmed"})
    with respx.mock:
        token_route = respx.post(TOKEN_URL).mock(
            return_value=httpx.Response(200, json={"access_token": "ya29.fake", "expires_in": 3600})
        )
        create = respx.post(EVENTS_URL).mock(return_value=event)
        response = google_client.post(
            "/appointments", json=payload(professional, service, next_weekday)
        )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["google_sync_status"] == "synced"
    assert body["google_event_id"] == "evt-1"

    token_request = token_route.calls[0].request
    form = dict(httpx.QueryParams(token_request.content.decode()))
    assert form["grant_type"] == "refresh_token"
    assert form["client_id"] == "client-id.apps.googleusercontent.com"

    event_request = create.calls[0].request
    assert event_request.headers["Authorization"] == "Bearer ya29.fake"
    event_body = json.loads(event_request.content)
    assert event_body["start"]["dateTime"] == f"{next_weekday.isoformat()}T09:00:00-03:00"
    assert event_body["start"]["timeZone"] == "America/Sao_Paulo"
    assert event_body["extendedProperties"]["private"]["booking_id"] == body["id"]


def test_token_e_reaproveitado(google_client, next_weekday):
    professional, service = seed(google_client)
    with respx.mock:
        token_route = respx.post(TOKEN_URL).mock(
            return_value=httpx.Response(200, json={"access_token": "ya29.fake", "expires_in": 3600})
        )
        create = respx.post(EVENTS_URL).mock(
            side_effect=[
                httpx.Response(200, json={"id": "evt-1"}),
                httpx.Response(200, json={"id": "evt-2"}),
            ]
        )
        google_client.post("/appointments", json=payload(professional, service, next_weekday, 9))
        google_client.post("/appointments", json=payload(professional, service, next_weekday, 10))

    assert token_route.call_count == 1
    assert create.call_count == 2


def test_falha_no_google_nao_perde_o_agendamento(google_client, next_weekday):
    professional, service = seed(google_client)
    with respx.mock:
        respx.post(TOKEN_URL).mock(
            return_value=httpx.Response(200, json={"access_token": "ya29.fake", "expires_in": 3600})
        )
        respx.post(EVENTS_URL).mock(return_value=httpx.Response(503, text="backend error"))
        response = google_client.post(
            "/appointments", json=payload(professional, service, next_weekday)
        )

    assert response.status_code == 201
    assert response.json()["google_sync_status"] == "failed"
    assert response.json()["google_event_id"] is None
    assert google_client.get(f"/appointments/{response.json()['id']}").status_code == 200


def test_refresh_recusado_marca_failed(google_client, next_weekday):
    professional, service = seed(google_client)
    with respx.mock:
        respx.post(TOKEN_URL).mock(
            return_value=httpx.Response(
                400, json={"error": "invalid_grant", "error_description": "Token expired"}
            )
        )
        response = google_client.post(
            "/appointments", json=payload(professional, service, next_weekday)
        )
    assert response.status_code == 201
    assert response.json()["google_sync_status"] == "failed"


def test_cancelar_remove_evento(google_client, next_weekday):
    professional, service = seed(google_client)
    with respx.mock:
        respx.post(TOKEN_URL).mock(
            return_value=httpx.Response(200, json={"access_token": "ya29.fake", "expires_in": 3600})
        )
        respx.post(EVENTS_URL).mock(return_value=httpx.Response(200, json={"id": "evt-9"}))
        delete = respx.delete(f"{EVENTS_URL}/evt-9").mock(
            return_value=httpx.Response(204)
        )
        booked = google_client.post(
            "/appointments", json=payload(professional, service, next_weekday)
        ).json()
        cancelled = google_client.post(f"/appointments/{booked['id']}/cancel")

    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["google_sync_status"] == "deleted"
    assert delete.call_count == 1


def test_falha_ao_remover_evento_nao_desfaz_cancelamento(google_client, next_weekday):
    professional, service = seed(google_client)
    with respx.mock:
        respx.post(TOKEN_URL).mock(
            return_value=httpx.Response(200, json={"access_token": "ya29.fake", "expires_in": 3600})
        )
        respx.post(EVENTS_URL).mock(return_value=httpx.Response(200, json={"id": "evt-9"}))
        respx.delete(f"{EVENTS_URL}/evt-9").mock(return_value=httpx.Response(500, text="boom"))
        booked = google_client.post(
            "/appointments", json=payload(professional, service, next_weekday)
        ).json()
        cancelled = google_client.post(f"/appointments/{booked['id']}/cancel").json()

    assert cancelled["status"] == "cancelled"
    assert cancelled["google_sync_status"] == "failed"


def test_sync_desligado_nao_chama_google(settings, next_weekday):
    disabled = replace(
        settings,
        google_client_id="id",
        google_client_secret="secret",
        google_refresh_token="refresh",
        google_sync=False,
    )
    with TestClient(create_app(disabled)) as client:
        professional, service = seed(client)
        with respx.mock(assert_all_called=False) as router:
            token = router.post(TOKEN_URL)
            body = client.post(
                "/appointments", json=payload(professional, service, next_weekday)
            ).json()
    assert body["google_sync_status"] == "skipped"
    assert token.call_count == 0


def test_sem_credencial_nao_instancia_cliente(settings):
    with pytest.raises(GoogleCalendarError):
        GoogleCalendar(settings)


def test_access_token_falha_sem_json(settings):
    configured = replace(
        settings,
        google_client_id="id",
        google_client_secret="secret",
        google_refresh_token="refresh",
    )
    with respx.mock:
        respx.post(TOKEN_URL).mock(return_value=httpx.Response(502, text="bad gateway"))
        client = GoogleCalendar(configured, http=httpx.Client())
        with pytest.raises(GoogleCalendarError):
            client.access_token()
