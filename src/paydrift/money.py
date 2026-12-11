"""Money amounts in minor units, normalized to a monthly figure.

Amounts are kept as integers in the currency's minor unit (cents, kuruş) so
totals never pick up floating-point error. Monthly figures are list prices
before discounts, tax and proration; treat them as an estimate of exposure.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

# ISO 4217 currencies whose minor unit is not 1/100. Everything else uses 2.
_ZERO_DECIMAL = {
    "BIF", "CLP", "DJF", "GNF", "ISK", "JPY", "KMF", "KRW", "MGA",
    "PYG", "RWF", "UGX", "VND", "VUV", "XAF", "XOF", "XPF",
}  # fmt: skip
_THREE_DECIMAL = {"BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"}

# Average months per interval unit, as exact fractions.
_MONTHS_PER_UNIT = {
    "day": Decimal(12) / Decimal(365),
    "week": Decimal(12) / Decimal(52),
    "month": Decimal(1),
    "year": Decimal(12),
}


class MoneyError(ValueError):
    """An amount, currency or interval could not be interpreted."""


def exponent(currency: str) -> int:
    code = currency.upper()
    if code in _ZERO_DECIMAL:
        return 0
    if code in _THREE_DECIMAL:
        return 3
    return 2


@dataclass(frozen=True, slots=True)
class Money:
    """A monthly amount in the currency's minor unit."""

    amount_minor: int
    currency: str

    def __post_init__(self) -> None:
        if not isinstance(self.amount_minor, int) or isinstance(self.amount_minor, bool):
            raise MoneyError("Money amount must be an integer number of minor units.")
        if not isinstance(self.currency, str) or len(self.currency) != 3:
            raise MoneyError("Money currency must be a three-letter ISO 4217 code.")
        object.__setattr__(self, "currency", self.currency.upper())

    def display(self) -> str:
        places = exponent(self.currency)
        value = Decimal(self.amount_minor).scaleb(-places)
        return f"{self.currency} {value:,.{places}f}"

    def to_dict(self) -> dict[str, object]:
        return {
            "amount_minor": self.amount_minor,
            "currency": self.currency,
            "display": self.display(),
            "period": "month",
        }


def monthly_minor(amount_minor: int | Decimal, interval: str, interval_count: int = 1) -> int:
    """Convert a recurring amount to an average monthly amount in minor units."""
    unit = interval.lower()
    if unit not in _MONTHS_PER_UNIT:
        raise MoneyError(f"Unsupported billing interval: {interval}.")
    if not isinstance(interval_count, int) or isinstance(interval_count, bool):
        raise MoneyError("Billing interval count must be an integer.")
    if interval_count < 1:
        raise MoneyError("Billing interval count must be at least 1.")
    if amount_minor < 0:
        raise MoneyError("A recurring amount cannot be negative.")
    months = _MONTHS_PER_UNIT[unit] * interval_count
    monthly = Decimal(amount_minor) / months
    return int(monthly.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def parse_major_amount(value: object, currency: str) -> int:
    """Parse a decimal string such as ``"19.90"`` into minor units."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise MoneyError('Amounts must be written as a string such as "19.90" or an integer.')
    try:
        amount = Decimal(str(value).strip())
    except InvalidOperation:
        raise MoneyError(f"Not a valid amount: {value!r}.") from None
    if not amount.is_finite() or amount < 0:
        raise MoneyError(f"Not a valid amount: {value!r}.")
    minor = amount.scaleb(exponent(currency))
    if minor != minor.to_integral_value():
        raise MoneyError(f"Amount {value!r} has more decimal places than {currency.upper()} has.")
    return int(minor)


def totals(amounts: list[Money]) -> list[Money]:
    """Sum amounts per currency, sorted by currency code."""
    by_currency: dict[str, int] = {}
    for amount in amounts:
        by_currency[amount.currency] = by_currency.get(amount.currency, 0) + amount.amount_minor
    return [Money(value, currency) for currency, value in sorted(by_currency.items())]
