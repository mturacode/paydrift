from __future__ import annotations

from paydrift.domain import LocalSubscription, ProviderSubscription
from paydrift.reconcile import reconcile

STATUS_MAP = {
    "ACTIVE": "active",
    "UNPAID": "past_due",
    "CANCELED": "canceled",
}


def test_reconcile_reports_drift_without_guessing_or_repairing():
    provider = [
        ProviderSubscription("sub-1", "ACTIVE", "customer-1"),
        ProviderSubscription("sub-2", "ACTIVE", "customer-2"),
        ProviderSubscription("sub-3", "CANCELED", "customer-3"),
        ProviderSubscription("sub-4", "NEW_PROVIDER_STATE", "customer-4"),
        ProviderSubscription("sub-duplicate", "ACTIVE"),
        ProviderSubscription("sub-duplicate", "ACTIVE"),
    ]
    local = [
        LocalSubscription("sub-1", "ACTIVE", "customer-1"),
        LocalSubscription("sub-2", "past_due", "customer-2"),
        LocalSubscription("sub-4", "active", "customer-4"),
        LocalSubscription("local-only", "canceled"),
        LocalSubscription("sub-duplicate", "active"),
    ]

    result = reconcile(provider, local, STATUS_MAP)

    assert result.provider_count == 6
    assert result.local_count == 5
    assert {finding.code for finding in result.findings} == {
        "status_mismatch",
        "missing_in_local",
        "missing_in_provider",
        "unmapped_provider_status",
        "duplicate_provider_reference",
    }
    assert {finding.reference for finding in result.findings} == {
        "sub-2",
        "sub-3",
        "local-only",
        "sub-4",
        "sub-duplicate",
    }
    assert all(finding.recommendation for finding in result.findings)
    assert all(
        "no data is written" in finding.recommendation.lower() for finding in result.findings
    )


def test_reconcile_normalizes_local_status_and_detects_customer_reference_mismatch():
    result = reconcile(
        [ProviderSubscription("sub-1", "ACTIVE", "provider-customer")],
        [LocalSubscription("sub-1", " Active ", "different-customer")],
        STATUS_MAP,
    )

    assert [finding.code for finding in result.findings] == ["customer_reference_mismatch"]
    assert result.findings[0].reference == "sub-1"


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
    assert result.findings == ()
