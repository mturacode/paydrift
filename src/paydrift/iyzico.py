"""Read-only Iyzico subscription-list client."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from collections.abc import Mapping
from urllib.parse import urlsplit

import httpx

from paydrift.domain import ProviderSubscription

SUBSCRIPTIONS_PATH = "/v2/subscription/subscriptions"
_PAGE_SIZE = 20
_MAX_PAGES = 10_000
_ALLOWED_BASE_URLS = {
    "https://sandbox-api.iyzipay.com",
    "https://api.iyzipay.com",
}


class ProviderError(RuntimeError):
    """A provider response could not be safely interpreted."""


def build_authorization(
    api_key: str,
    secret_key: str,
    random_key: str,
    request_path: str,
) -> str:
    """Build the IYZWSv2 Authorization value for an empty-body GET request."""
    if not api_key or not secret_key or not random_key:
        raise ValueError("Iyzico signing inputs must be non-empty.")
    path = urlsplit(request_path).path
    if not path.startswith("/"):
        raise ValueError("Iyzico request path must begin with '/'.")

    signature_input = f"{random_key}{path}".encode()
    signature = hmac.new(secret_key.encode("utf-8"), signature_input, hashlib.sha256).hexdigest()
    authorization_data = (f"apiKey:{api_key}&randomKey:{random_key}&signature:{signature}").encode()
    return "IYZWSv2 " + base64.b64encode(authorization_data).decode("ascii")


def _required_text(record: Mapping[str, object], key: str) -> str:
    value = record.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ProviderError(
            "Iyzico returned a subscription without a required identifier or status."
        )
    return value.strip()


def parse_subscription_response(payload: object) -> tuple[list[ProviderSubscription], int]:
    """Parse identifiers, state and plan; discard email, phone, and payment details."""
    if not isinstance(payload, Mapping) or payload.get("status") != "success":
        raise ProviderError("Iyzico response did not report success.")
    data = payload.get("data")
    if not isinstance(data, Mapping):
        raise ProviderError("Iyzico response is missing subscription data.")
    items = data.get("items")
    page_count = data.get("pageCount")
    if (
        not isinstance(items, list)
        or not isinstance(page_count, int)
        or isinstance(page_count, bool)
    ):
        raise ProviderError("Iyzico response has invalid pagination data.")
    if page_count < 0 or page_count > _MAX_PAGES:
        raise ProviderError("Iyzico pagination is outside the supported safety limit.")

    subscriptions: list[ProviderSubscription] = []
    for item in items:
        if not isinstance(item, Mapping):
            raise ProviderError("Iyzico response contains an invalid subscription record.")
        reference = _required_text(item, "referenceCode")
        status = _required_text(item, "subscriptionStatus")
        customer_reference = item.get("customerReferenceCode")
        if customer_reference is not None and not isinstance(customer_reference, str):
            raise ProviderError("Iyzico response contains an invalid customer reference.")
        plan_reference = item.get("pricingPlanReferenceCode")
        if plan_reference is not None and not isinstance(plan_reference, str):
            raise ProviderError("Iyzico response contains an invalid pricing plan reference.")
        subscriptions.append(
            ProviderSubscription(
                reference=reference,
                status=status,
                customer_reference=(customer_reference.strip() if customer_reference else None),
                plan_reference=(plan_reference.strip() or None) if plan_reference else None,
            )
        )
    return subscriptions, page_count


class IyzicoClient:
    """List subscriptions from an official Iyzico environment using GET only."""

    def __init__(
        self,
        *,
        api_key: str,
        secret_key: str,
        base_url: str,
        client: httpx.Client | None = None,
    ) -> None:
        normalized_base_url = base_url.rstrip("/")
        if normalized_base_url not in _ALLOWED_BASE_URLS:
            raise ValueError("Iyzico base URL must be an official production or sandbox endpoint.")
        self.api_key = api_key
        self.secret_key = secret_key
        self.base_url = normalized_base_url
        self.client = client

    def _list_with(self, client: httpx.Client) -> list[ProviderSubscription]:
        subscriptions: list[ProviderSubscription] = []
        expected_page_count: int | None = None
        page = 1
        while expected_page_count is None or page <= expected_page_count:
            random_key = secrets.token_hex(16)
            headers = {
                "Authorization": build_authorization(
                    self.api_key,
                    self.secret_key,
                    random_key,
                    SUBSCRIPTIONS_PATH,
                ),
                "x-iyzi-rnd": random_key,
                "Content-Type": "application/json",
            }
            try:
                response = client.get(
                    f"{self.base_url}{SUBSCRIPTIONS_PATH}",
                    params={"page": page, "count": _PAGE_SIZE},
                    headers=headers,
                )
            except httpx.HTTPError:
                raise ProviderError(
                    "Iyzico request failed; network details were omitted."
                ) from None
            if response.status_code >= 400:
                raise ProviderError(f"Iyzico returned HTTP {response.status_code}.")
            try:
                payload = response.json()
            except ValueError:
                raise ProviderError("Iyzico returned a non-JSON response.") from None

            page_items, page_count = parse_subscription_response(payload)
            if expected_page_count is None:
                expected_page_count = page_count
                if expected_page_count == 0:
                    if page_items:
                        raise ProviderError("Iyzico returned records with zero pages.")
                    return []
            elif page_count != expected_page_count:
                raise ProviderError(
                    "Iyzico pagination changed during the audit; retry after review."
                )
            subscriptions.extend(page_items)
            page += 1
        return subscriptions

    def list_subscriptions(self) -> list[ProviderSubscription]:
        if self.client is not None:
            return self._list_with(self.client)
        with httpx.Client(timeout=20.0, follow_redirects=False) as client:
            return self._list_with(client)
