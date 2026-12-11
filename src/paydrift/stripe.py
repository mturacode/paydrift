"""Read-only Stripe subscription-list client.

The client talks to the Stripe REST API directly with ``GET`` requests so the
project needs no extra SDK. It keeps the subscription id, status, customer id,
price ids and the monthly list price; emails and payment details are discarded.
Requests pin a Stripe API version so the fields read here keep their meaning.
"""

from __future__ import annotations

from collections.abc import Mapping

import httpx

from paydrift.domain import ProviderSubscription
from paydrift.money import Money, MoneyError, monthly_minor

STRIPE_BASE_URL = "https://api.stripe.com"
SUBSCRIPTIONS_PATH = "/v1/subscriptions"
# Pinned so ``latest_invoice.charge`` and price fields keep this shape.
STRIPE_API_VERSION = "2024-06-20"
_PAGE_SIZE = 100
_MAX_PAGES = 10_000


class ProviderError(RuntimeError):
    """A Stripe response could not be safely interpreted."""


class KeyPrivilegeError(ProviderError):
    """The Stripe key could write, or does not match the configured mode."""


def check_key_is_read_only(api_key: str, mode: str) -> None:
    """Refuse any key that is not a restricted key for the configured mode.

    Stripe secret keys (``sk_``) carry full write access, so PayDrift only runs
    with a restricted key (``rk_``). Stripe has no endpoint that lists a
    restricted key's permissions, so the operator still has to grant it read
    access to Subscriptions only; the README says how.
    """
    if mode not in {"test", "live"}:
        raise ValueError("Stripe mode must be 'test' or 'live'.")
    key = api_key.strip()
    if key.startswith("sk_"):
        raise KeyPrivilegeError(
            "Refusing to run with a Stripe secret key (sk_...): it can write. "
            "Create a restricted key (rk_...) with read access to Subscriptions only."
        )
    if key.startswith("pk_"):
        raise KeyPrivilegeError(
            "A Stripe publishable key (pk_...) cannot list subscriptions. "
            "Use a restricted key (rk_...) with read access to Subscriptions only."
        )
    if not key.startswith("rk_"):
        raise KeyPrivilegeError("Stripe key is not a restricted key (rk_...); refusing to run.")
    expected_prefix = f"rk_{mode}_"
    if not key.startswith(expected_prefix):
        raise KeyPrivilegeError(
            f"Stripe key does not match provider.mode '{mode}'; refusing to run."
        )


def _customer_id(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, Mapping):
        nested = value.get("id")
        if isinstance(nested, str) and nested.strip():
            return nested.strip()
    raise ProviderError("Stripe returned a subscription with an invalid customer reference.")


def parse_subscription_list(payload: object) -> tuple[list[ProviderSubscription], bool]:
    """Parse one Stripe list page into identifiers and state only.

    Returns the subscriptions and Stripe's ``has_more`` flag.
    """
    if not isinstance(payload, Mapping) or payload.get("object") != "list":
        raise ProviderError("Stripe response is not a subscription list.")
    items = payload.get("data")
    has_more = payload.get("has_more")
    if not isinstance(items, list) or not isinstance(has_more, bool):
        raise ProviderError("Stripe response has invalid pagination data.")

    subscriptions: list[ProviderSubscription] = []
    for item in items:
        if not isinstance(item, Mapping) or item.get("object") != "subscription":
            raise ProviderError("Stripe response contains an invalid subscription record.")
        reference = item.get("id")
        status = item.get("status")
        if not isinstance(reference, str) or not reference.strip():
            raise ProviderError("Stripe returned a subscription without an id.")
        if not isinstance(status, str) or not status.strip():
            raise ProviderError("Stripe returned a subscription without a status.")
        plan_reference, monthly_amount = _plan_and_monthly_amount(item.get("items"))
        subscriptions.append(
            ProviderSubscription(
                reference=reference.strip(),
                status=status.strip(),
                customer_reference=_customer_id(item.get("customer")),
                plan_reference=plan_reference,
                monthly_amount=monthly_amount,
                refunded=_latest_payment_refunded(item.get("latest_invoice")),
            )
        )
    return subscriptions, has_more


def _plan_and_monthly_amount(items: object) -> tuple[str | None, Money | None]:
    """Return the price id(s) and the summed monthly list price of a subscription.

    The amount is ``None`` when any item lacks a flat recurring price (tiered or
    metered pricing), because a partial sum would understate the exposure.
    """
    if not isinstance(items, Mapping) or not isinstance(items.get("data"), list):
        return None, None
    price_ids: list[str] = []
    total = 0
    currency: str | None = None
    known = True
    for entry in items["data"]:
        price = entry.get("price") if isinstance(entry, Mapping) else None
        if not isinstance(price, Mapping):
            known = False
            continue
        price_id = price.get("id")
        if isinstance(price_id, str) and price_id.strip():
            price_ids.append(price_id.strip())
        quantity = entry.get("quantity", 1)
        unit_amount = price.get("unit_amount")
        recurring = price.get("recurring")
        price_currency = price.get("currency")
        if (
            not isinstance(unit_amount, int)
            or isinstance(unit_amount, bool)
            or not isinstance(quantity, int)
            or isinstance(quantity, bool)
            or not isinstance(recurring, Mapping)
            or not isinstance(price_currency, str)
            or (currency is not None and price_currency.upper() != currency)
        ):
            known = False
            continue
        currency = price_currency.upper()
        try:
            total += monthly_minor(
                unit_amount * quantity,
                str(recurring.get("interval", "")),
                recurring.get("interval_count", 1),
            )
        except MoneyError:
            known = False
    plan_reference = "+".join(sorted(price_ids)) if price_ids else None
    if not known or currency is None or len(currency) != 3:
        return plan_reference, None
    return plan_reference, Money(total, currency)


def _latest_payment_refunded(latest_invoice: object) -> bool | None:
    """Read ``latest_invoice.charge.refunded`` when both are expanded."""
    if not isinstance(latest_invoice, Mapping):
        return None
    charge = latest_invoice.get("charge")
    if not isinstance(charge, Mapping):
        return None
    refunded = charge.get("refunded")
    return refunded if isinstance(refunded, bool) else None


class StripeClient:
    """List every subscription (any status) from Stripe using GET only."""

    def __init__(
        self,
        *,
        api_key: str,
        mode: str,
        include_refunds: bool = False,
        client: httpx.Client | None = None,
    ) -> None:
        check_key_is_read_only(api_key, mode)
        self.api_key = api_key.strip()
        self.mode = mode
        self.include_refunds = include_refunds
        self.client = client

    def _list_with(self, client: httpx.Client) -> list[ProviderSubscription]:
        subscriptions: list[ProviderSubscription] = []
        seen: set[str] = set()
        starting_after: str | None = None
        for _ in range(_MAX_PAGES):
            params: list[tuple[str, str | int]] = [("status", "all"), ("limit", _PAGE_SIZE)]
            if self.include_refunds:
                params.append(("expand[]", "data.latest_invoice.charge"))
            if starting_after is not None:
                params.append(("starting_after", starting_after))
            try:
                response = client.get(
                    f"{STRIPE_BASE_URL}{SUBSCRIPTIONS_PATH}",
                    params=params,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Stripe-Version": STRIPE_API_VERSION,
                    },
                )
            except httpx.HTTPError:
                raise ProviderError(
                    "Stripe request failed; network details were omitted."
                ) from None
            if response.status_code in {401, 403}:
                raise ProviderError(
                    f"Stripe returned HTTP {response.status_code}; check that the restricted "
                    "key has read access to Subscriptions"
                    + (", Invoices and Charges." if self.include_refunds else ".")
                )
            if response.status_code >= 400:
                raise ProviderError(f"Stripe returned HTTP {response.status_code}.")
            try:
                payload = response.json()
            except ValueError:
                raise ProviderError("Stripe returned a non-JSON response.") from None

            page_items, has_more = parse_subscription_list(payload)
            for item in page_items:
                if item.reference in seen:
                    raise ProviderError(
                        "Stripe pagination returned a subscription twice; retry after review."
                    )
                seen.add(item.reference)
            subscriptions.extend(page_items)
            if not has_more:
                return subscriptions
            if not page_items:
                raise ProviderError("Stripe reported more pages but returned an empty page.")
            starting_after = page_items[-1].reference
        raise ProviderError("Stripe pagination is outside the supported safety limit.")

    def list_subscriptions(self) -> list[ProviderSubscription]:
        if self.client is not None:
            return self._list_with(self.client)
        with httpx.Client(timeout=20.0, follow_redirects=False) as client:
            return self._list_with(client)
