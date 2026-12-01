from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def settings(tmp_path, monkeypatch):
    for name in (
        "GOOGLE_CLIENT_ID",
        "GOOGLE_CLIENT_SECRET",
        "GOOGLE_REFRESH_TOKEN",
        "BOOKING_ADMIN_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'booking.db'}",
        public_base_url="https://agenda.example.com",
        default_timezone="America/Sao_Paulo",
    )


@pytest.fixture
def app(settings):
    return create_app(settings)


@pytest.fixture
def client(app):
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture
def professional(client):
    response = client.post(
        "/professionals",
        json={
            "name": "Dra. Ana",
            "timezone": "America/Sao_Paulo",
            "work_start": "09:00",
            "work_end": "18:00",
            "slot_minutes": 30,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def service(client):
    response = client.post(
        "/services",
        json={"name": "Consulta", "duration_minutes": 60, "price_cents": 25000},
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def next_weekday():
    """Proxima terça-feira futura, longe de fuso e de 'agora'."""
    today = date.today()
    ahead = today + timedelta(days=14)
    while ahead.weekday() != 1:  # terça
        ahead += timedelta(days=1)
    return ahead


@pytest.fixture
def booking_payload(professional, service, next_weekday):
    def build(hour: int = 9, minute: int = 0, tz: str = "-03:00", **overrides):
        payload = {
            "professional_id": professional["id"],
            "service_id": service["id"],
            "starts_at": f"{next_weekday.isoformat()}T{hour:02d}:{minute:02d}:00{tz}",
            "customer_name": "Carlos Souza",
            "customer_email": "carlos@example.com",
            "customer_phone": "+5511999990000",
            "notes": "primeira consulta",
        }
        payload.update(overrides)
        return payload

    return build


@pytest.fixture
def booked(client, booking_payload):
    response = client.post("/appointments", json=booking_payload())
    assert response.status_code == 201, response.text
    return response.json()
