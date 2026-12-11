"""Deterministic, read-only comparison of provider and local state.

Seven drift checks run on every audit:

1. ``canceled_but_billing``  the provider still charges, the app shows no access
2. ``refunded_but_active``   the latest payment was refunded, the app still grants access
3. ``unpaid_but_active``     the provider no longer charges, the app still grants access
4. ``plan_mismatch``         the provider plan and the app's plan disagree
5. ``missing_in_local``      the provider has a subscription the app does not know
6. ``missing_in_provider``   the app has a subscription the provider does not know
7. ``customer_reference_mismatch``  the two sides point at different customers

Integrity findings (``status_mismatch``, ``unmapped_provider_status`` and the
two duplicate checks) are reported alongside them. Every finding carries a
suggested fix as text; PayDrift never runs it.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from paydrift.domain import AuditResult, Finding, LocalSubscription, ProviderSubscription
from paydrift.money import Money

DRIFT_CHECKS = (
    "canceled_but_billing",
    "refunded_but_active",
    "unpaid_but_active",
    "plan_mismatch",
    "missing_in_local",
    "missing_in_provider",
    "customer_reference_mismatch",
)

_DEFAULT_BILLING = {
    "stripe": frozenset({"ACTIVE", "PAST_DUE"}),
    "iyzico": frozenset({"ACTIVE"}),
}
_DEFAULT_ENTITLED = {
    "stripe": frozenset({"ACTIVE", "TRIALING", "PAST_DUE"}),
    "iyzico": frozenset({"ACTIVE"}),
}
_PROVIDER_NAMES = {"stripe": "Stripe", "iyzico": "iyzico"}


@dataclass(frozen=True, slots=True)
class DriftPolicy:
    """What each status means for money and access.

    ``billing_statuses`` are provider statuses in which the customer is being
    charged. ``entitled_statuses`` are provider statuses that should grant
    access. ``local_active_statuses`` are local statuses that grant access.
    """

    provider_type: str = "iyzico"
    billing_statuses: frozenset[str] = frozenset()
    entitled_statuses: frozenset[str] = frozenset()
    local_active_statuses: frozenset[str] = frozenset()
    plan_map: Mapping[str, str] = field(default_factory=dict)
    plan_prices: Mapping[str, Money] = field(default_factory=dict)

    @classmethod
    def defaults(
        cls,
        provider_type: str,
        status_map: Mapping[str, str],
        *,
        billing_statuses: Iterable[str] | None = None,
        entitled_statuses: Iterable[str] | None = None,
        local_active_statuses: Iterable[str] | None = None,
        plan_map: Mapping[str, str] | None = None,
        plan_prices: Mapping[str, Money] | None = None,
    ) -> DriftPolicy:
        kind = provider_type.lower()
        billing = (
            frozenset(s.strip().upper() for s in billing_statuses)
            if billing_statuses is not None
            else _DEFAULT_BILLING.get(kind, frozenset({"ACTIVE"}))
        )
        entitled = (
            frozenset(s.strip().upper() for s in entitled_statuses)
            if entitled_statuses is not None
            else _DEFAULT_ENTITLED.get(kind, frozenset({"ACTIVE"}))
        )
        mapping = {
            key.strip().upper(): value.strip().casefold() for key, value in status_map.items()
        }
        local_active = (
            frozenset(s.strip().casefold() for s in local_active_statuses)
            if local_active_statuses is not None
            else frozenset(mapping[s] for s in entitled if s in mapping)
        )
        return cls(
            provider_type=kind,
            billing_statuses=billing,
            entitled_statuses=entitled,
            local_active_statuses=local_active,
            plan_map={k.strip(): v.strip() for k, v in (plan_map or {}).items()},
            plan_prices=dict(plan_prices or {}),
        )


def _normalized(value: str) -> str:
    return value.strip().casefold()


def _provider_name(policy: DriftPolicy) -> str:
    return _PROVIDER_NAMES.get(policy.provider_type, policy.provider_type)


def _cancel_hint(policy: DriftPolicy, reference: str) -> str:
    if policy.provider_type == "stripe":
        return f"the Stripe Dashboard, or `stripe subscriptions cancel {reference}`"
    if policy.provider_type == "iyzico":
        return "the iyzico merchant panel, or iyzico's subscription cancel endpoint"
    return _provider_name(policy)


def _monthly(provider: ProviderSubscription, policy: DriftPolicy) -> Money | None:
    if provider.monthly_amount is not None:
        return provider.monthly_amount
    if provider.plan_reference is not None:
        return policy.plan_prices.get(provider.plan_reference)
    return None


def _money_details(amount: Money | None) -> dict[str, str]:
    return {} if amount is not None else {"money_at_risk": "unknown: no price for this plan"}


def reconcile(
    provider_subscriptions: Sequence[ProviderSubscription],
    local_subscriptions: Sequence[LocalSubscription],
    status_map: Mapping[str, str],
    *,
    compare_customer_reference: bool = True,
    compare_plan: bool = False,
    policy: DriftPolicy | None = None,
) -> AuditResult:
    """Run the seven drift checks and the integrity checks.

    Duplicate identities are reported and excluded from pairwise comparison so
    an ambiguous row is never presented as a reliable match.
    """
    policy = policy or DriftPolicy.defaults("iyzico", status_map)
    provider_name = _provider_name(policy)

    provider_by_ref: dict[str, list[ProviderSubscription]] = defaultdict(list)
    local_by_ref: dict[str, list[LocalSubscription]] = defaultdict(list)
    for subscription in provider_subscriptions:
        reference = subscription.reference.strip()
        if not reference:
            raise ValueError("Provider subscription reference cannot be blank.")
        provider_by_ref[reference].append(subscription)
    for subscription in local_subscriptions:
        reference = subscription.reference.strip()
        if not reference:
            raise ValueError("Local subscription reference cannot be blank.")
        local_by_ref[reference].append(subscription)

    mapping = {key.strip().upper(): value.strip().casefold() for key, value in status_map.items()}
    findings: list[Finding] = []
    duplicate_provider = {ref for ref, records in provider_by_ref.items() if len(records) > 1}
    duplicate_local = {ref for ref, records in local_by_ref.items() if len(records) > 1}

    for reference in sorted(duplicate_provider):
        findings.append(
            Finding(
                code="duplicate_provider_reference",
                reference=reference,
                severity="medium",
                provider_status=None,
                local_status=None,
                explanation=f"{provider_name} returned this subscription more than once.",
                suggested_fix="Check the provider export and pagination before trusting a match.",
            )
        )
    for reference in sorted(duplicate_local):
        findings.append(
            Finding(
                code="duplicate_local_reference",
                reference=reference,
                severity="medium",
                provider_status=None,
                local_status=None,
                explanation="More than one local row uses this subscription reference.",
                suggested_fix="Merge or remove the duplicate rows, then add a unique constraint.",
            )
        )

    ambiguous = duplicate_provider | duplicate_local
    provider_refs = set(provider_by_ref)
    local_refs = set(local_by_ref)

    for reference in sorted(provider_refs - local_refs - ambiguous):
        provider = provider_by_ref[reference][0]
        billing = provider.status.strip().upper() in policy.billing_statuses
        amount = _monthly(provider, policy) if billing else None
        findings.append(
            Finding(
                code="missing_in_local",
                reference=reference,
                severity="high" if billing else "low",
                provider_status=provider.status,
                local_status=None,
                explanation=(
                    f"{provider_name} is charging for a subscription the app has no row for."
                    if billing
                    else f"{provider_name} has a subscription the app has no row for."
                ),
                suggested_fix=(
                    "Find the customer and either create the missing app row from the webhook "
                    f"history or cancel it in {_cancel_hint(policy, reference)}."
                    if billing
                    else "Check whether webhook delivery failed when this subscription was created."
                ),
                money_at_risk=amount,
                details=_money_details(amount) if billing else {},
            )
        )

    for reference in sorted(local_refs - provider_refs - ambiguous):
        local = local_by_ref[reference][0]
        active = _normalized(local.status) in policy.local_active_statuses
        findings.append(
            Finding(
                code="missing_in_provider",
                reference=reference,
                severity="medium" if active else "low",
                provider_status=None,
                local_status=local.status,
                explanation=(
                    f"The app grants access for a subscription {provider_name} does not have."
                    if active
                    else f"The app has a row for a subscription {provider_name} does not have."
                ),
                suggested_fix=(
                    "Check pagination and archived records first; if it is truly gone, end "
                    "access in the app."
                    if active
                    else "Check pagination and archived records; archive the row if it is stale."
                ),
            )
        )

    for reference in sorted((provider_refs & local_refs) - ambiguous):
        findings.extend(
            _compare_pair(
                reference,
                provider_by_ref[reference][0],
                local_by_ref[reference][0],
                mapping,
                policy,
                compare_customer_reference=compare_customer_reference,
                compare_plan=compare_plan,
            )
        )

    return AuditResult(
        provider_count=len(provider_subscriptions),
        local_count=len(local_subscriptions),
        findings=tuple(findings),
    )


def _compare_pair(
    reference: str,
    provider: ProviderSubscription,
    local: LocalSubscription,
    mapping: Mapping[str, str],
    policy: DriftPolicy,
    *,
    compare_customer_reference: bool,
    compare_plan: bool,
) -> list[Finding]:
    provider_name = _provider_name(policy)
    provider_status = provider.status.strip().upper()
    billing = provider_status in policy.billing_statuses
    entitled = provider_status in policy.entitled_statuses
    local_active = _normalized(local.status) in policy.local_active_statuses
    amount = _monthly(provider, policy)
    findings: list[Finding] = []

    def add(
        code: str,
        severity: str,
        explanation: str,
        fix: str,
        money: Money | None = None,
        details: dict[str, str] | None = None,
    ) -> None:
        findings.append(
            Finding(
                code=code,
                reference=reference,
                severity=severity,
                provider_status=provider.status,
                local_status=local.status,
                explanation=explanation,
                suggested_fix=fix,
                money_at_risk=money,
                details=details or {},
            )
        )

    money_check = True
    if provider.refunded and local_active:
        add(
            "refunded_but_active",
            "high",
            "The latest payment was refunded, but the app still grants access.",
            "If the refund ended the deal, end access in the app and cancel the subscription in "
            f"{_cancel_hint(policy, reference)}; if it was a goodwill refund, note it and move on.",
            money=amount,
            details=_money_details(amount),
        )
    elif billing and not local_active:
        add(
            "canceled_but_billing",
            "high",
            f"{provider_name} is still charging, but the app shows no access.",
            "Decide which side is right. If the customer cancelled, cancel in "
            f"{_cancel_hint(policy, reference)}, then consider a refund. Otherwise restore "
            "access in the app.",
            money=amount,
            details=_money_details(amount),
        )
    elif not entitled and local_active:
        add(
            "unpaid_but_active",
            "high",
            f"{provider_name} is no longer charging, but the app still grants access.",
            "End or downgrade access in the app, or ask the customer to restart payment.",
            money=amount,
            details=_money_details(amount),
        )
    else:
        money_check = False

    mapped_status = mapping.get(provider_status)
    if mapped_status is None:
        add(
            "unmapped_provider_status",
            "low",
            f"{provider_name} status {provider.status!r} has no entry in status_map.",
            "Add an explicit status_map entry for it and review what it should mean.",
        )
    elif not money_check and _normalized(local.status) != mapped_status:
        add(
            "status_mismatch",
            "low",
            f"status_map expects local status {mapped_status!r}.",
            f"Update the app row to {mapped_status!r}, or fix the webhook handler that sets it.",
        )

    if compare_plan:
        expected = provider.plan_reference
        if expected is not None and policy.plan_map:
            expected = policy.plan_map.get(expected)
        if (
            expected is not None
            and local.plan_reference is not None
            and _normalized(expected) != _normalized(local.plan_reference)
        ):
            add(
                "plan_mismatch",
                "medium",
                "The provider plan and the app's plan disagree.",
                "Check which plan the customer chose; update the app row or change the plan in "
                f"{provider_name}.",
                details={
                    "provider_plan": provider.plan_reference or "",
                    "expected_local_plan": expected,
                    "local_plan": local.plan_reference,
                },
            )

    if compare_customer_reference and provider.customer_reference != local.customer_reference:
        add(
            "customer_reference_mismatch",
            "medium",
            "The provider and the app point at different customers.",
            "Check which customer owns the subscription before changing either side.",
        )
    return findings
