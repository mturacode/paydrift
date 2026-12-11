"""Small domain types shared by the reconciliation adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from paydrift.money import Money, totals

SEVERITIES = ("high", "medium", "low")


@dataclass(frozen=True, slots=True)
class ProviderSubscription:
    reference: str
    status: str
    customer_reference: str | None = None
    plan_reference: str | None = None
    # Average monthly list price, when the provider reports one.
    monthly_amount: Money | None = None
    # True when the latest payment was fully refunded; None when unknown.
    refunded: bool | None = None


@dataclass(frozen=True, slots=True)
class LocalSubscription:
    reference: str
    status: str
    customer_reference: str | None = None
    plan_reference: str | None = None


@dataclass(frozen=True, slots=True)
class Finding:
    """One piece of drift, with what it may cost and a fix PayDrift never runs."""

    code: str
    reference: str
    severity: str
    provider_status: str | None
    local_status: str | None
    explanation: str
    suggested_fix: str
    money_at_risk: Money | None = None
    details: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.severity not in SEVERITIES:
            raise ValueError(f"Unknown severity: {self.severity}.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "reference": self.reference,
            "severity": self.severity,
            "provider_status": self.provider_status,
            "local_status": self.local_status,
            "explanation": self.explanation,
            "suggested_fix": self.suggested_fix,
            "money_at_risk": self.money_at_risk.to_dict() if self.money_at_risk else None,
            "details": dict(sorted(self.details.items())),
        }


def _sort_key(finding: Finding) -> tuple[int, int, str, str]:
    amount = finding.money_at_risk.amount_minor if finding.money_at_risk else 0
    return (SEVERITIES.index(finding.severity), -amount, finding.reference, finding.code)


@dataclass(frozen=True, slots=True)
class AuditResult:
    provider_count: int
    local_count: int
    findings: tuple[Finding, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "findings", tuple(sorted(self.findings, key=_sort_key)))

    @property
    def clean(self) -> bool:
        return not self.findings

    @property
    def money_at_risk(self) -> list[Money]:
        return totals([f.money_at_risk for f in self.findings if f.money_at_risk is not None])

    def counts_by_code(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for finding in self.findings:
            counts[finding.code] = counts.get(finding.code, 0) + 1
        return dict(sorted(counts.items()))

    def counts_by_severity(self) -> dict[str, int]:
        counts = {severity: 0 for severity in SEVERITIES}
        for finding in self.findings:
            counts[finding.severity] += 1
        return counts

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_count": self.provider_count,
            "local_count": self.local_count,
            "finding_count": len(self.findings),
            "clean": self.clean,
            "counts_by_code": self.counts_by_code(),
            "counts_by_severity": self.counts_by_severity(),
            "monthly_money_at_risk": [amount.to_dict() for amount in self.money_at_risk],
            "findings": [finding.to_dict() for finding in self.findings],
        }
