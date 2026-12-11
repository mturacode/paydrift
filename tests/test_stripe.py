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


def priced(
    sub_id: str, *items: dict, latest_invoice: object = None, status: str = "active"
) -> dict:
    payload = subscription(sub_id, status)
    payload["items"] = {"object": "list", "data": list(items)}
    if latest_invoice is not None:
        payload["latest_invoice"] = latest_invoice
    return payload


def item(price_id: str, amount: int, interval: str, count: int = 1, quantity: int = 1) -> dict:
    return {
        "quantity": quantity,
        "price": {
            "id": price_id,
            "unit_amount": amount,
            "currency": "usd",
            "recurring": {"interval": interval, "interval_count": count},
        },
    }


def test_parse_reads_plan_and_normalizes_every_item_to_a_monthly_amount():
    subscriptions, _ = parse_subscription_list(
        page(
            [
                priced("sub_month", item("price_pro", 1900, "month")),
                priced("sub_year", item("price_team", 49000, "year")),
                priced("sub_quarter", item("price_q", 3000, "month", count=3)),
                priced("sub_seats", item("price_seat", 500, "month", quantity=4)),
                priced("sub_two", item("price_b", 900, "month"), item("price_a", 100, "month")),
            ],
            has_more=False,
        )
    )

    by_ref = {sub.reference: sub for sub in subscriptions}
    assert by_ref["sub_month"].plan_reference == "price_pro"
    assert by_ref["sub_month"].monthly_amount.amount_minor == 1900
    assert by_ref["sub_year"].monthly_amount.amount_minor == 4083
    assert by_ref["sub_quarter"].monthly_amount.amount_minor == 1000
    assert by_ref["sub_seats"].monthly_amount.amount_minor == 2000
    assert by_ref["sub_two"].plan_reference == "price_a+price_b"
    assert by_ref["sub_two"].monthly_amount.amount_minor == 1000
    assert by_ref["sub_two"].monthly_amount.currency == "USD"


def test_parse_leaves_amount_unknown_for_metered_or_mixed_currency_prices():
    metered = {"price": {"id": "price_metered", "unit_amount": None, "currency": "usd"}}
    euro = item("price_eur", 1000, "month")
    euro["price"]["currency"] = "eur"
    subscriptions, _ = parse_subscription_list(
        page(
            [
                priced("sub_metered", metered),
                priced("sub_mixed", item("price_usd", 1000, "month"), euro),
            ],
            has_more=False,
        )
    )

    assert [sub.monthly_amount for sub in subscriptions] == [None, None]
    assert subscriptions[0].plan_reference == "price_metered"


def test_parse_reads_refund_flag_only_when_the_charge_is_expanded():
    subscriptions, _ = parse_subscription_list(
        page(
            [
                priced("sub_refunded", latest_invoice={"charge": {"refunded": True}}),
                priced("sub_paid", latest_invoice={"charge": {"refunded": False}}),
                priced("sub_unexpanded", latest_invoice="in_123"),
                priced("sub_none"),
            ],
            has_more=False,
        )
    )

    assert [sub.refunded for sub in subscriptions] == [True, False, None, None]


def test_list_pins_api_version_and_expands_charge_only_when_refunds_are_on():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=page([], has_more=False))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        StripeClient(api_key=TEST_KEY, mode="test", client=client).list_subscriptions()
        StripeClient(
            api_key=TEST_KEY, mode="test", include_refunds=True, client=client
        ).list_subscriptions()

    assert all(request.headers["Stripe-Version"] == "2024-06-20" for request in requests)
    assert "expand[]" not in requests[0].url.params
    assert requests[1].url.params.get_list("expand[]") == ["data.latest_invoice.charge"]
    assert all(request.method == "GET" for request in requests)


def test_permission_error_names_invoices_and_charges_when_refunds_are_on():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"message": "permission"}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ProviderError, match="Charges"):
            StripeClient(
                api_key=TEST_KEY, mode="test", include_refunds=True, client=client
            ).list_subscriptions()
