from __future__ import annotations


def get_availability(client, professional, day, **params):
    query = {"date": day}
    query.update(params)
    return client.get(
        f"/professionals/{professional['id']}/availability", params=query
    )


def test_grade_de_17_slots(client, professional, service, next_weekday):
    response = get_availability(
        client, professional, next_weekday.isoformat(), service_id=service["id"]
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["timezone"] == "America/Sao_Paulo"
    assert body["service_id"] == service["id"]
    slots = body["slots"]
    assert len(slots) == 17
    assert slots[0]["start_local"] == f"{next_weekday.isoformat()}T09:00:00-03:00"
    assert slots[-1]["start_local"] == f"{next_weekday.isoformat()}T17:00:00-03:00"
    assert all(slot["available"] for slot in slots)


def test_slot_ocupado_fica_indisponivel(client, professional, service, booked, next_weekday):
    body = get_availability(
        client, professional, next_weekday.isoformat(), service_id=service["id"]
    ).json()
    by_hour = {slot["start_local"][11:16]: slot["available"] for slot in body["slots"]}
    assert by_hour["09:00"] is False
    assert by_hour["09:30"] is False  # cai dentro da consulta de 60 min
    assert by_hour["10:00"] is True


def test_servico_de_45_min_nao_passa_do_fechamento(client, professional, next_weekday):
    service = client.post(
        "/services", json={"name": "Retorno", "duration_minutes": 45}
    ).json()
    body = get_availability(
        client, professional, next_weekday.isoformat(), service_id=service["id"]
    ).json()
    starts = [slot["start_local"][11:16] for slot in body["slots"]]
    assert starts[-1] == "17:00"
    assert "17:30" not in starts


def test_fim_de_semana_sem_slots(client, professional, service):
    from datetime import date, timedelta

    day = date.today() + timedelta(days=14)
    while day.weekday() != 5:  # sábado
        day += timedelta(days=1)
    body = get_availability(
        client, professional, day.isoformat(), service_id=service["id"]
    ).json()
    assert body["slots"] == []


def test_disponibilidade_em_utc(client, professional, service, next_weekday):
    body = get_availability(
        client,
        professional,
        next_weekday.isoformat(),
        service_id=service["id"],
        timezone="UTC",
    ).json()
    first = body["slots"][0]
    assert first["start_local"] == f"{next_weekday.isoformat()}T12:00:00+00:00"
    assert first["start_utc"].endswith("12:00:00Z") or first["start_utc"].endswith("12:00:00+00:00")


def test_data_invalida(client, professional):
    response = get_availability(client, professional, "31-12-2026")
    assert response.status_code == 422
    assert "YYYY-MM-DD" in response.json()["detail"]


def test_profissional_inexistente(client, next_weekday):
    response = client.get(
        f"/professionals/999/availability", params={"date": next_weekday.isoformat()}
    )
    assert response.status_code == 404


def test_servico_inexistente(client, professional, next_weekday):
    response = get_availability(
        client, professional, next_weekday.isoformat(), service_id=999
    )
    assert response.status_code == 404


def test_fuso_invalido_na_consulta(client, professional, next_weekday):
    response = get_availability(
        client, professional, next_weekday.isoformat(), timezone="Marte/Base"
    )
    assert response.status_code == 400
