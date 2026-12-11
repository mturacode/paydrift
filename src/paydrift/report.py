"""Audit reports: a versioned JSON document and a plain-text summary."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from paydrift import __version__
from paydrift.config import AppConfig, StripeProviderConfig
from paydrift.domain import AuditResult
from paydrift.reconcile import DRIFT_CHECKS

SCHEMA_VERSION = 1


def utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def provider_summary(config: AppConfig) -> dict[str, str]:
    if isinstance(config.provider, StripeProviderConfig):
        return {"type": "stripe", "mode": config.provider.mode}
    return {"type": "iyzico", "environment": config.provider.environment}


def build_report(
    result: AuditResult,
    config: AppConfig,
    *,
    source: str,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Build the JSON report. Its shape is documented in docs/report-schema.md."""
    if source not in {"live", "fixture", "mixed"}:
        raise ValueError("source must be 'live', 'fixture' or 'mixed'.")
    return {
        "schema_version": SCHEMA_VERSION,
        "tool": {"name": "paydrift", "version": __version__},
        "generated_at": generated_at or utc_now(),
        "source": source,
        "provider": provider_summary(config),
        "drift_checks": list(DRIFT_CHECKS),
        **result.to_dict(),
    }


def format_text(report: dict[str, Any]) -> str:
    provider = report["provider"]
    where = provider.get("mode") or provider.get("environment")
    lines = [
        f"PayDrift audit ({provider['type']}, {where}, {report['source']})",
        f"Provider subscriptions: {report['provider_count']}",
        f"Local subscriptions:    {report['local_count']}",
        f"Findings:               {report['finding_count']}",
    ]
    risk = report["monthly_money_at_risk"]
    if risk:
        lines.append("Monthly money at risk:  " + ", ".join(amount["display"] for amount in risk))
    if report["clean"]:
        lines.extend(["", "No drift found."])
        return "\n".join(lines)

    lines.extend(["", "Review items (nothing was changed; fixes are suggestions only):"])
    for finding in report["findings"]:
        provider_status = finding["provider_status"] or "—"
        local_status = finding["local_status"] or "—"
        money = finding["money_at_risk"]
        header = f"- [{finding['severity']}] {finding['code']}: {finding['reference']}"
        if money:
            header += f" ({money['display']}/month)"
        lines.extend(
            [
                header,
                f"  Provider: {provider_status} | Local: {local_status}",
                f"  {finding['explanation']}",
            ]
        )
        details = finding.get("details") or {}
        if details:
            lines.append(
                "  Details: "
                + ", ".join(f"{key}={value}" for key, value in sorted(details.items()))
            )
        lines.append(f"  Suggested fix: {finding['suggested_fix']}")
    return "\n".join(lines)
