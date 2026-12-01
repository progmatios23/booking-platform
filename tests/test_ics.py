from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.ics import PRODID, escape_text, fold


def unfold(content: str) -> list[str]:
    logical: list[str] = []
    for raw in content.split("\r\n"):
        if raw.startswith(" ") and logical:
            logical[-1] += raw[1:]
        elif raw:
            logical.append(raw)
    return logical


def test_escape_de_caracteres_rfc5545():
    assert escape_text("a,b;c\\d\ne") == "a\\,b\\;c\\\\d\\ne"


def test_fold_respeita_75_octetos_com_utf8():
    line = "DESCRIPTION:" + "çãõé" * 40
    folded = fold(line)
    physical = folded.split("\r\n")
    assert len(physical) > 1
    assert all(len(part.encode("utf-8")) <= 75 for part in physical)
    assert "".join(part[1:] if index else part for index, part in enumerate(physical)) == line


def test_ics_do_agendamento(client, booked, next_weekday):
    response = client.get(f"/appointments/{booked['id']}.ics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/calendar")
    assert "attachment" in response.headers["content-disposition"]

    raw = response.text
    assert raw.endswith("\r\n")
    lines = unfold(raw)
    assert lines[0] == "BEGIN:VCALENDAR"
    assert lines[-1] == "END:VCALENDAR"
    assert f"PRODID:{PRODID}" in lines
    assert f"UID:{booked['id']}@agenda.example.com" in lines
    assert f"DTSTART:{next_weekday.strftime('%Y%m%d')}T120000Z" in lines
    assert f"DTEND:{next_weekday.strftime('%Y%m%d')}T130000Z" in lines
    assert "SUMMARY:Consulta - Carlos Souza" in lines
    assert "STATUS:CONFIRMED" in lines
    assert "Cliente: Carlos Souza" in " ".join(lines)


def test_ics_cancelado_leva_status(client, booked):
    client.post(f"/appointments/{booked['id']}/cancel")
    lines = unfold(client.get(f"/appointments/{booked['id']}.ics").text)
    assert "STATUS:CANCELLED" in lines


def test_ics_escapa_virgula_no_resumo(client, booking_payload, next_weekday):
    body = client.post(
        "/appointments",
        json=booking_payload(customer_name="Souza, Carlos; Jr."),
    ).json()
    content = client.get(f"/appointments/{body['id']}.ics").text
    assert "SUMMARY:Consulta - Souza\\, Carlos\\; Jr." in unfold(content)


def test_ics_tem_linhas_fisicas_curtas(client, booking_payload):
    body = client.post(
        "/appointments",
        json=booking_payload(notes="Observacao longa " * 12),
    ).json()
    content = client.get(f"/appointments/{body['id']}.ics").text
    for physical in content.split("\r\n"):
        assert len(physical.encode("utf-8")) <= 75


def test_feed_lista_agendamentos_futuros(client, professional, booked, next_weekday):
    response = client.get(f"/calendar/{professional['id']}.ics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/calendar")
    lines = unfold(response.text)
    assert lines[0] == "BEGIN:VCALENDAR"
    assert sum(1 for line in lines if line == "BEGIN:VEVENT") == 1
    assert f"UID:{booked['id']}@agenda.example.com" in lines


def test_feed_omite_cancelado(client, professional, booked):
    client.post(f"/appointments/{booked['id']}/cancel")
    lines = unfold(client.get(f"/calendar/{professional['id']}.ics").text)
    assert "BEGIN:VEVENT" not in lines


def test_feed_de_profissional_inexistente(client):
    assert client.get("/calendar/999.ics").status_code == 404


@pytest.mark.parametrize("status", ["confirmed", "cancelled"])
def test_ics_e_deterministico_por_uid(client, booked, status):
    if status == "cancelled":
        client.post(f"/appointments/{booked['id']}/cancel")
    first = client.get(f"/appointments/{booked['id']}.ics").text
    second = client.get(f"/appointments/{booked['id']}.ics").text
    uid = f"UID:{booked['id']}@agenda.example.com"
    assert uid in first and uid in second


def test_stamp_usa_utc():
    from app.ics import _stamp

    naive = datetime(2026, 12, 10, 12, 0, 0)
    assert _stamp(naive) == "20261210T120000Z"
