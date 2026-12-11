"""Small domain types shared by the reconciliation adapters."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class ProviderSubscription:
    reference: str
    status: str
    customer_reference: str | None = None


@dataclass(frozen=True, slots=True)
class LocalSubscription:
    reference: str
    status: str
    customer_reference: str | None = None


@dataclass(frozen=True, slots=True)
class Finding:
    code: str
    reference: str
    provider_status: str | None
    local_status: str | None
    recommendation: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class AuditResult:
    provider_count: int
    local_count: int
    findings: tuple[Finding, ...]

    @property
    def clean(self) -> bool:
        return not self.findings

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_count": self.provider_count,
            "local_count": self.local_count,
            "finding_count": len(self.findings),
            "clean": self.clean,
            "findings": [finding.to_dict() for finding in self.findings],
        }
