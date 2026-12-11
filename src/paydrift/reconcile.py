"""Deterministic, read-only comparison of provider and local state."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence

from paydrift.domain import AuditResult, Finding, LocalSubscription, ProviderSubscription


def _normalized(value: str) -> str:
    return value.strip().casefold()


def reconcile(
    provider_subscriptions: Sequence[ProviderSubscription],
    local_subscriptions: Sequence[LocalSubscription],
    status_map: Mapping[str, str],
    *,
    compare_customer_reference: bool = True,
) -> AuditResult:
    """Compare identities, mapped status, and customer references.

    Duplicate identities are reported and excluded from pairwise comparison so
    an ambiguous row is never presented as a reliable match.
    """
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
    duplicate_provider = {
        reference for reference, records in provider_by_ref.items() if len(records) > 1
    }
    duplicate_local = {reference for reference, records in local_by_ref.items() if len(records) > 1}

    for reference in sorted(duplicate_provider):
        findings.append(
            Finding(
                code="duplicate_provider_reference",
                reference=reference,
                provider_status=None,
                local_status=None,
                recommendation="Review duplicate provider records manually; no data is written.",
            )
        )
    for reference in sorted(duplicate_local):
        findings.append(
            Finding(
                code="duplicate_local_reference",
                reference=reference,
                provider_status=None,
                local_status=None,
                recommendation="Review duplicate local rows and their mapping; no data is written.",
            )
        )

    ambiguous = duplicate_provider | duplicate_local
    provider_refs = set(provider_by_ref)
    local_refs = set(local_by_ref)

    for reference in sorted(provider_refs - local_refs - ambiguous):
        provider = provider_by_ref[reference][0]
        findings.append(
            Finding(
                code="missing_in_local",
                reference=reference,
                provider_status=provider.status,
                local_status=None,
                recommendation="Review mapping and lifecycle; no data is written.",
            )
        )

    for reference in sorted(local_refs - provider_refs - ambiguous):
        local = local_by_ref[reference][0]
        findings.append(
            Finding(
                code="missing_in_provider",
                reference=reference,
                provider_status=None,
                local_status=local.status,
                recommendation="Check pagination and archived records; no data is written.",
            )
        )

    for reference in sorted((provider_refs & local_refs) - ambiguous):
        provider = provider_by_ref[reference][0]
        local = local_by_ref[reference][0]
        provider_status = provider.status.strip().upper()
        mapped_status = mapping.get(provider_status)
        if mapped_status is None:
            findings.append(
                Finding(
                    code="unmapped_provider_status",
                    reference=reference,
                    provider_status=provider.status,
                    local_status=local.status,
                    recommendation="Add and review an explicit status mapping; no data is written.",
                )
            )
        elif _normalized(local.status) != mapped_status:
            findings.append(
                Finding(
                    code="status_mismatch",
                    reference=reference,
                    provider_status=provider.status,
                    local_status=local.status,
                    recommendation="Review lifecycle policy and source data; no data is written.",
                )
            )

        if compare_customer_reference and provider.customer_reference != local.customer_reference:
            findings.append(
                Finding(
                    code="customer_reference_mismatch",
                    reference=reference,
                    provider_status=provider.status,
                    local_status=local.status,
                    recommendation="Verify customer-reference mapping; no data is written.",
                )
            )

    findings.sort(key=lambda finding: (finding.reference, finding.code))
    return AuditResult(
        provider_count=len(provider_subscriptions),
        local_count=len(local_subscriptions),
        findings=tuple(findings),
    )
