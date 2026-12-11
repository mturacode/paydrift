"""Read-only Iyzico subscription-list client."""

from __future__ import annotations

from collections.abc import Mapping

import httpx

from paydrift.domain import ProviderSubscription


class ProviderError(RuntimeError):
    """A provider response could not be safely interpreted."""


def build_authorization(
    api_key: str,
    secret_key: str,
    random_key: str,
    request_path: str,
) -> str:
    """Build the IYZWSv2 Authorization value for an empty-body GET request."""
    raise NotImplementedError


class IyzicoClient:
    """List subscriptions from the configured Iyzico environment."""

    def __init__(
        self,
        *,
        api_key: str,
        secret_key: str,
        base_url: str,
        client: httpx.Client | None = None,
    ) -> None:
        self.api_key = api_key
        self.secret_key = secret_key
        self.base_url = base_url
        self.client = client

    def list_subscriptions(self) -> list[ProviderSubscription]:
        raise NotImplementedError
