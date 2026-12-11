from __future__ import annotations

from paydrift.config import AppConfig, DatabaseConfig, StripeProviderConfig
from paydrift.domain import AuditResult
from paydrift.reconcile import DRIFT_CHECKS
from paydrift.report import SCHEMA_VERSION, build_report, format_text

CONFIG = AppConfig(
    provider=StripeProviderConfig(mode="test", api_key_env="STRIPE_RESTRICTED_KEY"),
    database=DatabaseConfig(
        dsn_env="PAYDRIFT_DATABASE_URL",
        schema="public",
        table="subscriptions",
        reference_column="id",
        status_column="status",
        customer_reference_column=None,
    ),
    status_map={"active": "active"},
)


def test_clean_report_has_versioned_fields_and_a_short_text_summary():
    report = build_report(
        AuditResult(provider_count=2, local_count=2, findings=()),
        CONFIG,
        source="fixture",
        generated_at="2026-12-11T12:00:00Z",
    )

    assert report["schema_version"] == SCHEMA_VERSION
    assert report["tool"]["name"] == "paydrift"
    assert report["generated_at"] == "2026-12-11T12:00:00Z"
    assert report["provider"] == {"type": "stripe", "mode": "test"}
    assert report["drift_checks"] == list(DRIFT_CHECKS)
    assert report["clean"] is True
    assert report["monthly_money_at_risk"] == []
    assert report["counts_by_severity"] == {"high": 0, "medium": 0, "low": 0}

    text = format_text(report)
    assert text.startswith("PayDrift audit (stripe, test, fixture)")
    assert text.endswith("No drift found.")
    assert "money at risk" not in text
