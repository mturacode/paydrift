from __future__ import annotations

import base64
import json
from types import SimpleNamespace

import httpx
import pytest

import paydrift.iyzico as iyzico
from paydrift.iyzico import IyzicoClient, ProviderError, build_authorization


EXPECTED_AUTHORIZATION = (
    "IYZWSv2 "
    "YXBpS2V5OnRlc3QtYXBpLWtleSZyYW5kb21LZXk6MTIzNDU2Nzg5JnNpZ25hdHVyZTowN2I2MDAy"
    "ZGU2OTgwODRlNjJlMjllZDA4NmQzOGM2N2UxNjljNmFhZTliZTE1MzJkOTc3MmQ4NDBjMTljMTg3"
)


def test_build_authorization_matches_fixed_empty_body_get_vector():
    assert (
        build_authorization(
            api_key="test-api-key",
            secret_key="test-secret",
            random_key="123456789",
            request_path="/v2/subscription/subscriptions",
        )
        == EXPECTED_AUTHORIZATION
    )


def test_list_subscriptions_signs_path_and_discards_contact_fields(monkeypatch):
    monkeypatch.setattr(
        iyzico,
        "secrets",
        SimpleNamespace(token_hex=lambda _size: "fixed-random"),
        raising=False,
    )
    calls: list[httpx.Request] = []
    pages = {
        1: {
            "status": "success",
            "data": {
                "pageCount": 2,
                "items": [
                    {
                        "referenceCode": "sub-1",
                        "subscriptionStatus": "ACTIVE",
                        "customerReferenceCode": "customer-1",
                        "customerEmail": "private@example.invalid",
                        "customerGsmNumber": "+905550000001",
                    }
                ],
            },
        },
        2: {
            "status": "success",
            "data": {
                "pageCount": 2,
                "items": [
                    {
                        "referenceCode": "sub-2",
                        "subscriptionStatus": "UNPAID",
                        "customerReferenceCode": "customer-2",
                    }
                ],
            },
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        page = int(request.url.params["page"])
        return httpx.Response(200, json=pages[page], request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    subscriptions = IyzicoClient(
        api_key="test-api-key",
        secret_key="test-secret",
        base_url="https://sandbox-api.iyzipay.com",
        client=client,
    ).list_subscriptions()

    assert [item.reference for item in subscriptions] == ["sub-1", "sub-2"]
    assert subscriptions[0].customer_reference == "customer-1"
    assert len(calls) == 2
    for request in calls:
        assert request.method == "GET"
        assert request.url.path == "/v2/subscription/subscriptions"
        assert request.headers["x-iyzi-rnd"] == "fixed-random"
        assert request.headers["Authorization"].startswith("IYZWSv2 ")
        assert "customerEmail" not in repr(subscriptions[0])
        decoded = base64.b64decode(request.headers["Authorization"].split(" ", 1)[1]).decode()
        assert "apiKey:test-api-key" in decoded
        assert "fixed-random/v2/subscription/subscriptions" in decoded


def test_provider_error_does_not_expose_response_body_or_customer_data():
    private_value = "private@example.invalid"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            text=json.dumps({"customerEmail": private_value, "error": "secret details"}),
            request=request,
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    api = IyzicoClient(
        api_key="test-api-key",
        secret_key="test-secret",
        base_url="https://sandbox-api.iyzipay.com",
        client=client,
    )

    with pytest.raises(ProviderError) as error:
        api.list_subscriptions()

    assert private_value not in str(error.value)
    assert "secret details" not in str(error.value)
