from __future__ import annotations

import json
from pathlib import Path

from paydrift.cli import main

ROOT = Path(__file__).resolve().parents[1]


def test_offline_cli_audits_fixture_files_and_emits_pii_minimal_json(capsys):
    exit_code = main(
        [
            "audit",
            "--config",
            str(ROOT / "examples" / "paydrift.example.yaml"),
            "--provider-json",
            str(ROOT / "examples" / "iyzico-subscriptions.json"),
            "--local-json",
            str(ROOT / "examples" / "local-subscriptions.json"),
            "--format",
            "json",
        ]
    )

    captured = capsys.readouterr()
    report = json.loads(captured.out)

    assert exit_code == 1
    assert report["provider_count"] == 4
    assert report["local_count"] == 4
    assert report["finding_count"] == 4
    assert report["clean"] is False
    assert {item["code"] for item in report["findings"]} == {
        "canceled_but_billing",
        "missing_in_local",
        "missing_in_provider",
        "customer_reference_mismatch",
    }
    assert report["schema_version"] == 1
    assert report["source"] == "fixture"
    assert report["provider"] == {"type": "iyzico", "environment": "sandbox"}
    assert report["monthly_money_at_risk"] == [
        {"amount_minor": 19990, "currency": "TRY", "display": "TRY 199.90", "period": "month"}
    ]
    assert all(item["suggested_fix"] for item in report["findings"])
    assert "customerEmail" not in captured.out
    assert "customerGsmNumber" not in captured.out
    assert "private@example.invalid" not in captured.out
    assert "+905550000001" not in captured.out
    assert captured.err == ""


def test_cli_skips_customer_reference_comparison_when_column_is_not_mapped(tmp_path, capsys):
    example_config = ROOT / "examples" / "paydrift.example.yaml"
    config_text = example_config.read_text(encoding="utf-8").replace(
        "    customer_reference: iyzico_customer_reference\n", ""
    )
    config_path = tmp_path / "without-customer-reference.yaml"
    config_path.write_text(config_text, encoding="utf-8")

    exit_code = main(
        [
            "audit",
            "--config",
            str(config_path),
            "--provider-json",
            str(ROOT / "examples" / "iyzico-subscriptions.json"),
            "--local-json",
            str(ROOT / "examples" / "local-subscriptions.json"),
            "--format",
            "json",
        ]
    )

    captured = capsys.readouterr()
    report = json.loads(captured.out)

    assert exit_code == 1
    assert report["finding_count"] == 3
    assert "customer_reference_mismatch" not in {item["code"] for item in report["findings"]}


def test_cli_requires_fixture_sources_as_a_pair(capsys):
    exit_code = main(
        [
            "audit",
            "--config",
            str(ROOT / "examples" / "paydrift.example.yaml"),
            "--provider-json",
            str(ROOT / "examples" / "iyzico-subscriptions.json"),
        ]
    )

    captured = capsys.readouterr()

    assert exit_code == 2
    assert "must be provided together" in captured.err
    assert "Traceback" not in captured.err


def stripe_audit_args(*extra: str) -> list[str]:
    return [
        "audit",
        "--config",
        str(ROOT / "examples" / "paydrift.stripe.example.yaml"),
        "--provider-json",
        str(ROOT / "examples" / "stripe-subscriptions.json"),
        "--local-json",
        str(ROOT / "examples" / "local-stripe-subscriptions.json"),
        *extra,
    ]


def test_offline_cli_finds_all_seven_drift_checks_in_the_stripe_example(capsys):
    exit_code = main(stripe_audit_args("--format", "json"))

    captured = capsys.readouterr()
    report = json.loads(captured.out)

    assert exit_code == 1
    assert report["provider_count"] == 7
    assert report["local_count"] == 7
    assert {(item["code"], item["reference"]) for item in report["findings"]} == {
        ("canceled_but_billing", "sub_canceled_but_billing"),
        ("refunded_but_active", "sub_refunded_but_active"),
        ("unpaid_but_active", "sub_unpaid_but_active"),
        ("plan_mismatch", "sub_plan_mismatch"),
        ("missing_in_local", "sub_provider_only"),
        ("missing_in_provider", "sub_missing_in_provider"),
        ("customer_reference_mismatch", "sub_customer_drift"),
    }
    assert set(report["drift_checks"]) == {item["code"] for item in report["findings"]}
    assert report["counts_by_severity"] == {"high": 4, "medium": 3, "low": 0}
    assert report["monthly_money_at_risk"][0]["amount_minor"] == 5600
    assert [item["severity"] for item in report["findings"]][:4] == ["high"] * 4
    assert "private@example.invalid" not in captured.out
    assert "billing_details" not in captured.out
    assert captured.err == ""


def test_text_output_shows_money_details_and_says_nothing_was_changed(capsys):
    exit_code = main(stripe_audit_args())

    out = capsys.readouterr().out
    assert exit_code == 1
    assert "Monthly money at risk:  USD 56.00" in out
    assert "nothing was changed" in out
    assert "[high] canceled_but_billing: sub_canceled_but_billing (USD 19.00/month)" in out
    assert "expected_local_plan=team" in out
    assert "Suggested fix:" in out


def test_audit_writes_json_report_and_a_record_that_verify_accepts(tmp_path, capsys):
    private_key = tmp_path / "paydrift.key"
    public_key = tmp_path / "paydrift.pub"
    record_file = tmp_path / "runs.jsonl"
    report_file = tmp_path / "report.json"

    assert main(["keygen", "--private-key", str(private_key), "--public-key", str(public_key)]) == 0
    assert "fingerprint" in capsys.readouterr().out

    args = stripe_audit_args(
        "--json-out",
        str(report_file),
        "--record-file",
        str(record_file),
        "--signing-key",
        str(private_key),
    )
    assert main(args) == 1
    capsys.readouterr()

    report = json.loads(report_file.read_text(encoding="utf-8"))
    assert report["finding_count"] == 7
    verify = [
        "verify",
        "--record-file",
        str(record_file),
        "--public-key",
        str(public_key),
        "--report",
        str(report_file),
    ]
    assert main(verify) == 0
    assert "OK: 1 record(s)" in capsys.readouterr().out

    report["finding_count"] = 0
    report_file.write_text(json.dumps(report), encoding="utf-8")
    assert main(verify) == 1
    assert "does not match any record" in capsys.readouterr().out


def test_audit_requires_record_file_and_signing_key_together(capsys):
    exit_code = main(stripe_audit_args("--record-file", "runs.jsonl"))

    assert exit_code == 2
    assert "--signing-key" in capsys.readouterr().err


def test_verify_reports_a_missing_record_file_as_an_error(tmp_path, capsys):
    main(["keygen", "--private-key", str(tmp_path / "k"), "--public-key", str(tmp_path / "k.pub")])
    capsys.readouterr()

    exit_code = main(
        [
            "verify",
            "--record-file",
            str(tmp_path / "missing.jsonl"),
            "--public-key",
            str(tmp_path / "k.pub"),
        ]
    )

    assert exit_code == 2
    assert "not found" in capsys.readouterr().err


def test_live_stripe_audit_refuses_secret_key_with_exit_code_2(monkeypatch, capsys):
    monkeypatch.setenv("STRIPE_RESTRICTED_KEY", "sk_test_" + "x" * 24)
    monkeypatch.setenv("PAYDRIFT_DATABASE_URL", "postgresql://never-used")

    exit_code = main(["audit", "--config", str(ROOT / "examples" / "paydrift.stripe.example.yaml")])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "secret key" in captured.err
    assert "sk_test_" not in captured.err
    assert captured.out == ""
