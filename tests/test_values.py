from datetime import date, datetime

import pytest

from app.values import norm, norm_header, to_date, to_integer, to_number, to_text


@pytest.mark.parametrize("value, expected", [
    (4001.0, "4001"), ("0012 ", "0012"), (12.5, "12.5"), ("  ", None), ("", None), (None, None), (True, "TRUE"),
    (date(2026, 11, 3), "2026-11-03"),
])
def test_text(value, expected):
    assert to_text(value) == expected


@pytest.mark.parametrize("value, expected", [
    ("1,234.50", 1234.5), ("(1,234.50)", -1234.5), ("99.10-", -99.1), (0, 0), ("", None), ("-3", -3),
])
def test_number(value, expected):
    assert to_number(value) == expected


@pytest.mark.parametrize("value", ["abc", "nan", "inf", "1.2.3", "12-11-2026"])
def test_not_a_number(value):
    with pytest.raises(ValueError):
        to_number(value)


def test_whole_number():
    assert to_integer("700,001") == 700001
    with pytest.raises(ValueError):
        to_integer(1.5)


@pytest.mark.parametrize("value, expected", [
    (date(2026, 11, 3), "2026-11-03"), (datetime(2026, 11, 3, 9, 30), "2026-11-03 09:30:00"),
    ("03/11/2026", "2026-11-03"), ("03-NOV-26", "2026-11-03"), ("2026-11-03 00:00:00", "2026-11-03"),
    (46329, "2026-11-03"), ("", None),
])
def test_date(value, expected):
    assert to_date(value) == expected


@pytest.mark.parametrize("value", ["N/A", "31/02/2026", 5])
def test_not_a_date(value):
    with pytest.raises(ValueError):
        to_date(value)


def test_comparing():
    assert norm("  Fuel   SURCHARGE ") == norm("fuel surcharge")
    assert norm(4001.0) == norm("4001")
    assert norm_header("GL_Date") == norm_header("Gl Date")
