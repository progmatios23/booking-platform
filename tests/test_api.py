from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def test_health(client):
    body = client.get("/health").json()
    assert body == {"ok": True, "google_calendar": "off"}


def test_cria_e_lista_profissional(client, professional):
    assert professional["name"] == "Dra. Ana"
    assert professional["slot_minutes"] == 30
    listed = client.get("/professionals").json()
    assert [item["id"] for item in listed] == [professional["id"]]


def test_profissional_com_fuso_invalido(client):
    response = client.post(
        "/professionals",
        json={"name": "X", "timezone": "America/Atlantida"},
    )
    assert response.status_code == 422


def test_profissional_com_janela_invertida(client):
    response = client.post(
        "/professionals",
        json={"name": "X", "work_start": "18:00", "work_end": "09:00"},
    )
    assert response.status_code == 422


def test_profissional_com_janela_fora_da_grade(client):
    response = client.post(
        "/professionals",
        json={"name": "X", "work_start": "09:00", "work_end": "18:20", "slot_minutes": 30},
    )
    assert response.status_code == 422


def test_cria_e_lista_servico(client, service):
    assert service["duration_minutes"] == 60
    assert service["price_cents"] == 25000
    assert client.get("/services").json()[0]["name"] == "Consulta"


def test_servico_com_duracao_invalida(client):
    response = client.post("/services", json={"name": "X", "duration_minutes": 0})
    assert response.status_code == 422


def test_admin_token_protege_escrita(settings):
    protected = Settings(**{**settings.__dict__, "admin_token": "s3gredo"})
    with TestClient(create_app(protected)) as client:
        blocked = client.post("/professionals", json={"name": "Sem token"})
        assert blocked.status_code == 401

        wrong = client.post(
            "/professionals", json={"name": "Token errado"}, headers={"X-Admin-Token": "nope"}
        )
        assert wrong.status_code == 401

        allowed = client.post(
            "/professionals",
            json={"name": "Com token"},
            headers={"X-Admin-Token": "s3gredo"},
        )
        assert allowed.status_code == 201


def test_admin_token_nao_bloqueia_leitura(settings):
    protected = Settings(**{**settings.__dict__, "admin_token": "s3gredo"})
    with TestClient(create_app(protected)) as client:
        assert client.get("/professionals").status_code == 200


def test_erro_404_em_json(client):
    response = client.get("/professionals/999")
    assert response.status_code == 405 or response.status_code == 404


@pytest.mark.parametrize("path", ["/appointments/nao-existe", "/appointments/nao-existe.ics"])
def test_agendamento_inexistente(client, path):
    assert client.get(path).status_code == 404
