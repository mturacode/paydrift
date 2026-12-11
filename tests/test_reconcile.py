from __future__ import annotations

import pytest

from paydrift.domain import Finding, LocalSubscription, ProviderSubscription
from paydrift.money import Money
from paydrift.reconcile import DRIFT_CHECKS, DriftPolicy, reconcile

STATUS_MAP = {
    "ACTIVE": "active",
    "UNPAID": "past_due",
    "CANCELED": "canceled",
}

STRIPE_MAP = {
    "active": "active",
    "trialing": "trialing",
    "past_due": "past_due",
    "unpaid": "unpaid",
    "canceled": "canceled",
}

USD19 = Money(1900, "USD")


def stripe_policy(**overrides) -> DriftPolicy:
    return DriftPolicy.defaults("stripe", STRIPE_MAP, **overrides)


def codes(findings: tuple[Finding, ...]) -> list[tuple[str, str]]:
    return [(finding.code, finding.reference) for finding in findings]


def test_seven_drift_checks_are_named():
    assert DRIFT_CHECKS == (
        "canceled_but_billing",
        "refunded_but_active",
        "unpaid_but_active",
        "plan_mismatch",
        "missing_in_local",
        "missing_in_provider",
        "customer_reference_mismatch",
    )


def test_reconcile_finds_every_drift_check_with_money_and_severity():
    provider = [
        ProviderSubscription("sub_ok", "active", "cus_ok", "price_pro", USD19),
        ProviderSubscription("sub_cancel", "active", "cus_c", "price_pro", USD19),
        ProviderSubscription("sub_refund", "active", "cus_r", "price_pro", USD19, refunded=True),
        ProviderSubscription("sub_unpaid", "unpaid", "cus_u", "price_pro", USD19),
        ProviderSubscription("sub_plan", "active", "cus_p", "price_team", Money(4900, "USD")),
        ProviderSubscription("sub_provider_only", "past_due", "cus_x", "price_pro", USD19),
        ProviderSubscription("sub_customer", "trialing", "cus_provider", "price_pro", USD19),
    ]
    local = [
        LocalSubscription("sub_ok", "active", "cus_ok", "pro"),
        LocalSubscription("sub_cancel", "canceled", "cus_c", "pro"),
        LocalSubscription("sub_refund", "active", "cus_r", "pro"),
        LocalSubscription("sub_unpaid", "active", "cus_u", "pro"),
        LocalSubscription("sub_plan", "active", "cus_p", "pro"),
        LocalSubscription("sub_customer", "trialing", "cus_local", "pro"),
        LocalSubscription("sub_local_only", "active", "cus_l", "pro"),
    ]
    policy = stripe_policy(plan_map={"price_pro": "pro", "price_team": "team"})

    result = reconcile(provider, local, STRIPE_MAP, compare_plan=True, policy=policy)

    assert {finding.code for finding in result.findings} == set(DRIFT_CHECKS)
    by_code = {finding.code: finding for finding in result.findings}
    for code in ("canceled_but_billing", "refunded_but_active", "unpaid_but_active"):
        assert by_code[code].severity == "high"
        assert by_code[code].money_at_risk == USD19
    assert by_code["missing_in_local"].severity == "high"
    assert by_code["missing_in_provider"].severity == "medium"
    assert by_code["plan_mismatch"].details == {
        "expected_local_plan": "team",
        "local_plan": "pro",
        "provider_plan": "price_team",
    }
    assert result.money_at_risk == [Money(7600, "USD")]
    assert result.counts_by_severity() == {"high": 4, "medium": 3, "low": 0}
    assert all(finding.suggested_fix for finding in result.findings)
    # Highest severity first, then the biggest amount.
    assert result.findings[0].severity == "high"
    assert result.findings[-1].severity == "medium"


def test_refund_wins_over_other_money_checks_and_status_mismatch_is_not_repeated():
    result = reconcile(
        [ProviderSubscription("sub_1", "active", refunded=True, monthly_amount=USD19)],
        [LocalSubscription("sub_1", "trialing")],
        STRIPE_MAP,
        policy=stripe_policy(),
    )
    assert codes(result.findings) == [("refunded_but_active", "sub_1")]


def test_status_mismatch_is_reported_when_no_money_check_applies():
    result = reconcile(
        [ProviderSubscription("sub_1", "trialing")],
        [LocalSubscription("sub_1", "past_due")],
        STRIPE_MAP,
        policy=stripe_policy(),
    )
    assert codes(result.findings) == [("status_mismatch", "sub_1")]
    assert result.findings[0].severity == "low"


def test_money_comes_from_configured_plan_prices_or_is_marked_unknown():
    provider = [
        ProviderSubscription("sub_priced", "ACTIVE", plan_reference="plan-pro"),
        ProviderSubscription("sub_unpriced", "ACTIVE", plan_reference="plan-new"),
    ]
    local = [
        LocalSubscription("sub_priced", "canceled"),
        LocalSubscription("sub_unpriced", "canceled"),
    ]
    policy = DriftPolicy.defaults(
        "iyzico", STATUS_MAP, plan_prices={"plan-pro": Money(19990, "TRY")}
    )

    result = reconcile(provider, local, STATUS_MAP, policy=policy)

    by_ref = {finding.reference: finding for finding in result.findings}
    assert by_ref["sub_priced"].money_at_risk == Money(19990, "TRY")
    assert by_ref["sub_unpriced"].money_at_risk is None
    assert by_ref["sub_unpriced"].details == {"money_at_risk": "unknown: no price for this plan"}


def test_plan_comparison_is_case_insensitive_and_off_by_default():
    provider = [ProviderSubscription("sub_1", "active", plan_reference="PRO")]
    local = [LocalSubscription("sub_1", "active", plan_reference="pro")]
    assert reconcile(provider, local, STRIPE_MAP, compare_plan=True, policy=stripe_policy()).clean

    mismatched = [LocalSubscription("sub_1", "active", plan_reference="basic")]
    assert reconcile(provider, mismatched, STRIPE_MAP, policy=stripe_policy()).clean
    result = reconcile(provider, mismatched, STRIPE_MAP, compare_plan=True, policy=stripe_policy())
    assert codes(result.findings) == [("plan_mismatch", "sub_1")]


def test_inactive_one_sided_rows_are_low_severity():
    result = reconcile(
        [ProviderSubscription("sub_old", "canceled")],
        [LocalSubscription("local_old", "canceled")],
        STRIPE_MAP,
        policy=stripe_policy(),
    )
    assert {(f.code, f.severity) for f in result.findings} == {
        ("missing_in_local", "low"),
        ("missing_in_provider", "low"),
    }
    assert result.money_at_risk == []


def test_policy_overrides_change_what_counts_as_billing():
    provider = [ProviderSubscription("sub_1", "past_due", monthly_amount=USD19)]
    local = [LocalSubscription("sub_1", "canceled")]
    assert codes(reconcile(provider, local, STRIPE_MAP, policy=stripe_policy()).findings) == [
        ("canceled_but_billing", "sub_1")
    ]
    narrow = stripe_policy(billing_statuses=["active"])
    assert codes(reconcile(provider, local, STRIPE_MAP, policy=narrow).findings) == [
        ("status_mismatch", "sub_1")
    ]


def test_reconcile_reports_integrity_problems_without_guessing():
    provider = [
        ProviderSubscription("sub-4", "NEW_PROVIDER_STATE", "customer-4"),
        ProviderSubscription("sub-duplicate", "ACTIVE"),
        ProviderSubscription("sub-duplicate", "ACTIVE"),
    ]
    local = [
        LocalSubscription("sub-4", "active", "customer-4"),
        LocalSubscription("sub-duplicate", "active"),
        LocalSubscription("sub-duplicate", "active"),
    ]

    result = reconcile(provider, local, STATUS_MAP)

    assert set(codes(result.findings)) == {
        ("unmapped_provider_status", "sub-4"),
        ("unpaid_but_active", "sub-4"),
        ("duplicate_provider_reference", "sub-duplicate"),
        ("duplicate_local_reference", "sub-duplicate"),
    }


def test_reconcile_normalizes_local_status_and_detects_customer_reference_mismatch():
    result = reconcile(
        [ProviderSubscription("sub-1", "ACTIVE", "provider-customer")],
        [LocalSubscription("sub-1", " Active ", "different-customer")],
        STATUS_MAP,
    )

    assert codes(result.findings) == [("customer_reference_mismatch", "sub-1")]


def test_reconcile_clean_pair_has_no_findings():
    result = reconcile(
        [ProviderSubscription("sub-1", "ACTIVE", "customer-1")],
        [LocalSubscription("sub-1", "active", "customer-1")],
        STATUS_MAP,
    )

    assert result.clean is True
    assert result.findings == ()


def test_reconcile_does_not_compare_unmapped_optional_customer_reference():
    result = reconcile(
        [ProviderSubscription("sub-1", "ACTIVE", "provider-customer")],
        [LocalSubscription("sub-1", "active")],
        STATUS_MAP,
        compare_customer_reference=False,
    )

    assert result.clean is True


def test_finding_rejects_unknown_severity():
    with pytest.raises(ValueError):
        Finding("x", "sub", "urgent", None, None, "explanation", "fix")
