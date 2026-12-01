from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.timeutil import (
    InvalidTimezone,
    format_local,
    local_date_bounds,
    load_timezone,
    to_naive_utc,
    to_utc,
)


def test_to_utc_converte_offset():
    value = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)
    assert to_utc(value).hour == 9


def test_to_utc_assume_utc_quando_naive():
    value = datetime(2026, 12, 10, 9, 0)
    assert to_utc(value) == datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)


def test_naive_utc_ida_e_volta():
    value = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    naive = to_naive_utc(value)
    assert naive.tzinfo is None
    assert naive == datetime(2026, 12, 10, 12, 0)


def test_local_date_bounds_sao_paulo():
    start, end = local_date_bounds("2026-12-10", load_timezone("America/Sao_Paulo"))
    assert start == datetime(2026, 12, 10, 3, 0, tzinfo=timezone.utc)
    assert end == datetime(2026, 12, 11, 3, 0, tzinfo=timezone.utc)


def test_local_date_bounds_respeita_dst():
    """8 de marco de 2026: Nova York pula de 00h para 01h, dia tem 23 horas."""
    start, end = local_date_bounds("2026-03-08", load_timezone("America/New_York"))
    assert (end - start).total_seconds() == 23 * 3600


def test_format_local_aplica_fuso():
    naive = datetime(2026, 12, 10, 12, 0)
    text = format_local(naive, load_timezone("America/Sao_Paulo"))
    assert text == "2026-12-10T09:00:00-03:00"


def test_fuso_invalido():
    with pytest.raises(InvalidTimezone):
        load_timezone("America/Atlantida")


def test_data_invalida():
    with pytest.raises(ValueError):
        local_date_bounds("10/12/2026", load_timezone("UTC"))
