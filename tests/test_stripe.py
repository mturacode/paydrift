from __future__ import annotations

import httpx
import pytest

from paydrift.domain import ProviderSubscription
from paydrift.stripe import (
    KeyPrivilegeError,
    ProviderError,
    StripeClient,
    check_key_is_read_only,
    parse_subscription_list,
)

# Synthetic, clearly fake keys. They only exercise the prefix check.
TEST_KEY = "rk_test_" + "x" * 24
LIVE_KEY = "rk_live_" + "x" * 24


def subscription(sub_id: str, status: str = "active", customer: object = "cus_1") -> dict:
    return {
        "id": sub_id,
        "object": "subscription",
        "status": status,
        "customer": customer,
        "items": {"object": "list", "data": [{"price": {"unit_amount": 1900}}]},
        "default_payment_method": "pm_secret_should_be_dropped",
    }


def page(items: list[dict], has_more: bool) -> dict:
    return {"object": "list", "url": "/v1/subscriptions", "has_more": has_more, "data": items}


@pytest.mark.parametrize(
    ("key", "mode", "message"),
    [
        ("sk_test_" + "x" * 24, "test", "secret key"),
        ("sk_live_" + "x" * 24, "live", "secret key"),
        ("pk_test_" + "x" * 24, "test", "publishable key"),
        ("whsec_" + "x" * 24, "test", "not a restricted key"),
        (LIVE_KEY, "test", "does not match"),
        (TEST_KEY, "live", "does not match"),
    ],
)
def test_key_check_refuses_keys_that_can_write_or_do_not_match_mode(key, mode, message):
    with pytest.raises(KeyPrivilegeError, match=message):
        check_key_is_read_only(key, mode)


def test_key_check_error_never_echoes_the_key():
    secret = "sk_live_" + "s3cr3t" * 4
    with pytest.raises(KeyPrivilegeError) as error:
        check_key_is_read_only(secret, "live")
    assert secret not in str(error.value)


def test_key_check_accepts_restricted_key_for_matching_mode():
    check_key_is_read_only(TEST_KEY, "test")
    check_key_is_read_only(LIVE_KEY, "live")


def test_client_refuses_secret_key_before_any_request():
    def handler(_request: httpx.Request) -> httpx.Response:
        pytest.fail("No request may be sent with a key that can write.")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(KeyPrivilegeError):
            StripeClient(api_key="sk_test_" + "x" * 24, mode="test", client=client)


def test_parse_keeps_only_id_status_and_customer_id():
    subscriptions, has_more = parse_subscription_list(
        page(
            [
                subscription("sub_1", "active", "cus_1"),
                subscription("sub_2", "past_due", {"id": "cus_2", "email": "a@example.invalid"}),
                subscription("sub_3", "canceled", None),
            ],
            has_more=False,
        )
    )

    assert has_more is False
    assert subscriptions == [
        ProviderSubscription("sub_1", "active", "cus_1"),
        ProviderSubscription("sub_2", "past_due", "cus_2"),
        ProviderSubscription("sub_3", "canceled", None),
    ]


@pytest.mark.parametrize(
    "payload",
    [
        {"object": "error"},
        {"object": "list", "data": "nope", "has_more": False},
        {"object": "list", "data": [], "has_more": "no"},
        page([{"object": "invoice", "id": "in_1", "status": "paid"}], has_more=False),
        page([{"object": "subscription", "id": "", "status": "active"}], has_more=False),
        page([{"object": "subscription", "id": "sub_1", "status": None}], has_more=False),
        page([subscription("sub_1", customer=123)], has_more=False),
    ],
)
def test_parse_rejects_malformed_pages(payload):
    with pytest.raises(ProviderError):
        parse_subscription_list(payload)


def test_list_paginates_with_get_only_and_status_all():
    requests: list[httpx.Request] = []
    pages = [
        page([subscription("sub_1"), subscription("sub_2")], has_more=True),
        page([subscription("sub_3", "canceled")], has_more=False),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=pages[len(requests) - 1])

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = StripeClient(api_key=TEST_KEY, mode="test", client=client).list_subscriptions()

    assert [item.reference for item in result] == ["sub_1", "sub_2", "sub_3"]
    assert all(request.method == "GET" for request in requests)
    assert all(request.url.host == "api.stripe.com" for request in requests)
    assert all(request.url.path == "/v1/subscriptions" for request in requests)
    assert all(request.url.params["status"] == "all" for request in requests)
    assert "starting_after" not in requests[0].url.params
    assert requests[1].url.params["starting_after"] == "sub_2"
    assert requests[0].headers["Authorization"] == f"Bearer {TEST_KEY}"


def test_list_reports_permission_errors_without_echoing_the_key():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"message": "permission"}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ProviderError, match="read access to Subscriptions") as error:
            StripeClient(api_key=TEST_KEY, mode="test", client=client).list_subscriptions()
    assert TEST_KEY not in str(error.value)


def test_list_rejects_a_subscription_repeated_across_pages():
    pages = [
        page([subscription("sub_1")], has_more=True),
        page([subscription("sub_1")], has_more=False),
    ]
    calls = iter(pages)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=next(calls))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ProviderError, match="twice"):
            StripeClient(api_key=TEST_KEY, mode="test", client=client).list_subscriptions()


def test_list_rejects_empty_page_that_claims_more():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=page([], has_more=True))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ProviderError, match="empty page"):
            StripeClient(api_key=TEST_KEY, mode="test", client=client).list_subscriptions()
