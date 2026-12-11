from __future__ import annotations

from paydrift.html_report import render_html
from paydrift.metrics import render_metrics, write_metrics

REPORT = {
    "schema_version": 1,
    "tool": {"name": "paydrift", "version": "0.1.0"},
    "generated_at": "2026-12-11T12:00:00Z",
    "source": "fixture",
    "provider": {"type": "stripe", "mode": "test"},
    "provider_count": 7,
    "local_count": 6,
    "finding_count": 2,
    "clean": False,
    "counts_by_code": {"canceled_but_billing": 1, "plan_mismatch": 1},
    "counts_by_severity": {"high": 1, "medium": 1, "low": 0},
    "monthly_money_at_risk": [
        {"amount_minor": 123456789, "currency": "USD", "display": "USD 1,234,567.89"},
        {"amount_minor": 500, "currency": "JPY", "display": "JPY 500"},
    ],
    "findings": [
        {
            "code": "canceled_but_billing",
            "reference": 'sub_<script>alert("x")</script>',
            "severity": "high",
            "provider_status": "active",
            "local_status": "canceled",
            "explanation": "Stripe is still charging, but the app shows no access.",
            "suggested_fix": "Decide which side is right.",
            "money_at_risk": {"amount_minor": 1900, "currency": "USD", "display": "USD 19.00"},
            "details": {},
        },
        {
            "code": "plan_mismatch",
            "reference": "sub_plan",
            "severity": "medium",
            "provider_status": "active",
            "local_status": "active",
            "explanation": "The provider plan and the app's plan disagree.",
            "suggested_fix": "Check which plan the customer chose.",
            "money_at_risk": None,
            "details": {"provider_plan": "price_team", "local_plan": "pro"},
        },
    ],
}


def test_metrics_have_run_status_counts_and_exact_money():
    text = render_metrics(REPORT, success=True, now=1765454400)
    lines = text.splitlines()
    assert "paydrift_last_run_timestamp_seconds 1765454400" in lines
    assert "paydrift_last_run_success 1" in lines
    assert 'paydrift_subscriptions{provider="stripe",side="local"} 6' in lines
    assert (
        'paydrift_findings{provider="stripe",code="canceled_but_billing",severity="high"} 1'
        in lines
    )
    assert (
        'paydrift_findings{provider="stripe",code="refunded_but_active",severity="high"} 0' in lines
    )
    assert 'paydrift_monthly_money_at_risk{provider="stripe",currency="USD"} 1234567.89' in lines
    assert 'paydrift_monthly_money_at_risk{provider="stripe",currency="JPY"} 500' in lines
    assert text.endswith("\n")


def test_failed_run_metrics_only_report_failure():
    text = render_metrics(None, success=False, now=1)
    assert "paydrift_last_run_success 0" in text
    assert "paydrift_findings" not in text


def test_metrics_file_is_replaced_atomically(tmp_path):
    path = tmp_path / "paydrift.prom"
    write_metrics(path, "a 1\n")
    write_metrics(path, "a 2\n")
    assert path.read_text() == "a 2\n"
    assert [p.name for p in tmp_path.iterdir()] == ["paydrift.prom"]


def test_html_report_escapes_values_and_loads_nothing_external():
    page = render_html(REPORT)
    assert page.startswith("<!DOCTYPE html>")
    assert "<script>" not in page
    assert "sub_&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in page
    assert "default-src 'none'" in page
    assert "http://" not in page and "https://" not in page
    assert "USD 1,234,567.89, JPY 500" in page
    assert "local_plan: pro, provider_plan: price_team" in page
    assert "Suggested fix: Decide which side is right." in page


def test_html_report_for_a_clean_run():
    clean = dict(REPORT, clean=True, findings=[], finding_count=0, monthly_money_at_risk=[])
    clean["counts_by_severity"] = {"high": 0, "medium": 0, "low": 0}
    page = render_html(clean)
    assert "No drift found." in page
    assert "<table>" not in page
