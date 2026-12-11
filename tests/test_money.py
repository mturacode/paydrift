from __future__ import annotations

import pytest

from paydrift.money import Money, MoneyError, monthly_minor, parse_major_amount, totals


@pytest.mark.parametrize(
    ("amount", "interval", "count", "expected"),
    [
        (1900, "month", 1, 1900),
        (49000, "year", 1, 4083),
        (3000, "month", 3, 1000),
        (500, "week", 1, 2167),
        (100, "day", 1, 3042),
        (1, "year", 1, 0),
        (6, "year", 1, 1),  # 0.5 rounds half up
    ],
)
def test_monthly_minor_normalizes_and_rounds_half_up(amount, interval, count, expected):
    assert monthly_minor(amount, interval, count) == expected


@pytest.mark.parametrize(
    ("args"),
    [(100, "fortnight", 1), (100, "month", 0), (-1, "month", 1)],
)
def test_monthly_minor_rejects_unknown_intervals_and_bad_numbers(args):
    with pytest.raises(MoneyError):
        monthly_minor(*args)


@pytest.mark.parametrize(
    ("value", "currency", "expected"),
    [
        ("19.90", "usd", 1990),
        ("19", "USD", 1900),
        (19, "USD", 1900),
        ("500", "JPY", 500),
        ("1.234", "KWD", 1234),
    ],
)
def test_parse_major_amount_respects_currency_exponent(value, currency, expected):
    assert parse_major_amount(value, currency) == expected


@pytest.mark.parametrize(
    ("value", "currency"),
    [("19.999", "USD"), ("1.5", "JPY"), ("-1", "USD"), ("abc", "USD"), (True, "USD")],
)
def test_parse_major_amount_rejects_bad_values(value, currency):
    with pytest.raises(MoneyError):
        parse_major_amount(value, currency)


def test_money_display_and_totals_per_currency():
    assert Money(1990, "usd").display() == "USD 19.90"
    assert Money(500, "JPY").display() == "JPY 500"
    assert totals([Money(100, "USD"), Money(50, "EUR"), Money(250, "USD")]) == [
        Money(50, "EUR"),
        Money(350, "USD"),
    ]
