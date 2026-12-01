from __future__ import annotations

from datetime import date, timedelta


def test_cria_agendamento(client, booking_payload, next_weekday):
    response = client.post("/appointments", json=booking_payload())
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "confirmed"
    assert body["starts_at_local"] == f"{next_weekday.isoformat()}T09:00:00-03:00"
    assert body["timezone"] == "America/Sao_Paulo"
    assert body["google_sync_status"] == "skipped"
    assert body["ends_at_local"] == f"{next_weekday.isoformat()}T10:00:00-03:00"


def test_conflito_no_mesmo_horario(client, booking_payload):
    assert client.post("/appointments", json=booking_payload()).status_code == 201
    conflict = client.post("/appointments", json=booking_payload())
    assert conflict.status_code == 409
    assert "ocupado" in conflict.json()["detail"]


def test_conflito_com_sobreposicao_parcial(client, booking_payload):
    assert client.post("/appointments", json=booking_payload(hour=10)).status_code == 201
    overlap = client.post("/appointments", json=booking_payload(hour=10, minute=30))
    assert overlap.status_code == 409


def test_horario_adjacente_e_permitido(client, booking_payload):
    assert client.post("/appointments", json=booking_payload(hour=9)).status_code == 201
    adjacent = client.post("/appointments", json=booking_payload(hour=10))
    assert adjacent.status_code == 201


def test_outro_profissional_no_mesmo_horario(client, booking_payload, service):
    other = client.post(
        "/professionals",
        json={"name": "Dr. Bruno", "timezone": "America/Sao_Paulo"},
    ).json()
    assert client.post("/appointments", json=booking_payload()).status_code == 201
    second = client.post(
        "/appointments",
        json=booking_payload(professional_id=other["id"], service_id=service["id"]),
    )
    assert second.status_code == 201
    assert second.json()["professional_id"] == other["id"]


def test_cancelar_libera_o_horario(client, booking_payload, booked):
    cancel = client.post(f"/appointments/{booked['id']}/cancel")
    assert cancel.status_code == 200
    assert cancel.json()["status"] == "cancelled"

    again = client.post("/appointments", json=booking_payload())
    assert again.status_code == 201


def test_cancelar_e_idempotente(client, booked):
    first = client.post(f"/appointments/{booked['id']}/cancel").json()
    second = client.post(f"/appointments/{booked['id']}/cancel").json()
    assert first["status"] == second["status"] == "cancelled"


def test_cancelar_inexistente(client):
    assert client.post("/appointments/nao-existe/cancel").status_code == 404


def test_busca_por_id(client, booked):
    response = client.get(f"/appointments/{booked['id']}")
    assert response.status_code == 200
    assert response.json()["customer_name"] == "Carlos Souza"


def test_busca_com_fuso_utc(client, booked, next_weekday):
    body = client.get(f"/appointments/{booked['id']}", params={"timezone": "UTC"}).json()
    assert body["starts_at_local"] == f"{next_weekday.isoformat()}T12:00:00+00:00"


def test_profissional_inexistente(client, booking_payload):
    response = client.post("/appointments", json=booking_payload(professional_id=999))
    assert response.status_code == 404


def test_servico_inexistente(client, booking_payload):
    response = client.post("/appointments", json=booking_payload(service_id=999))
    assert response.status_code == 404


def test_fora_do_horario_comercial(client, booking_payload):
    response = client.post("/appointments", json=booking_payload(hour=18))
    assert response.status_code == 422
    assert "horario de atendimento" in response.json()["detail"]


def test_termina_depois_do_fechamento(client, booking_payload):
    response = client.post("/appointments", json=booking_payload(hour=17, minute=30))
    assert response.status_code == 422


def test_fora_da_grade_de_slots(client, booking_payload):
    response = client.post("/appointments", json=booking_payload(hour=9, minute=15))
    assert response.status_code == 422
    assert "grade" in response.json()["detail"]


def test_fim_de_semana(client, booking_payload):
    day = date.today() + timedelta(days=14)
    while day.weekday() != 5:
        day += timedelta(days=1)
    response = client.post(
        "/appointments",
        json=booking_payload(starts_at=f"{day.isoformat()}T09:00:00-03:00"),
    )
    assert response.status_code == 422
    assert "segunda a sexta" in response.json()["detail"]


def test_nao_agenda_no_passado(client, booking_payload):
    response = client.post(
        "/appointments",
        json=booking_payload(starts_at="2020-01-07T09:00:00-03:00"),
    )
    assert response.status_code == 422
    assert "passado" in response.json()["detail"]


def test_horario_sem_fuso_e_aceito_como_utc(client, booking_payload, next_weekday):
    response = client.post(
        "/appointments",
        json=booking_payload(starts_at=f"{next_weekday.isoformat()}T12:00:00Z"),
    )
    assert response.status_code == 201
    assert response.json()["starts_at_local"].endswith("09:00:00-03:00")


def test_email_invalido(client, booking_payload):
    response = client.post(
        "/appointments", json=booking_payload(customer_email="sem-arroba")
    )
    assert response.status_code == 422


def test_fuso_invalido_no_corpo(client, booking_payload):
    response = client.post(
        "/appointments", json=booking_payload(timezone="America/Atlantida")
    )
    assert response.status_code == 422


def test_lista_de_servicos_nao_muda_apos_agendar(client, service, booked):
    assert [item["id"] for item in client.get("/services").json()] == [service["id"]]
