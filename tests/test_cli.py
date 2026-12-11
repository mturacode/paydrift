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
        "status_mismatch",
        "missing_in_local",
        "missing_in_provider",
        "customer_reference_mismatch",
    }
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


def test_offline_cli_audits_stripe_fixture_and_drops_extra_fields(capsys):
    exit_code = main(
        [
            "audit",
            "--config",
            str(ROOT / "examples" / "paydrift.stripe.example.yaml"),
            "--provider-json",
            str(ROOT / "examples" / "stripe-subscriptions.json"),
            "--local-json",
            str(ROOT / "examples" / "local-stripe-subscriptions.json"),
            "--format",
            "json",
        ]
    )

    captured = capsys.readouterr()
    report = json.loads(captured.out)

    assert exit_code == 1
    assert report["provider_count"] == 4
    assert report["local_count"] == 4
    assert {(item["code"], item["reference"]) for item in report["findings"]} == {
        ("status_mismatch", "sub_canceled_but_billing"),
        ("missing_in_local", "sub_provider_only"),
        ("missing_in_provider", "sub_local_only"),
        ("customer_reference_mismatch", "sub_customer_drift"),
    }
    assert "private@example.invalid" not in captured.out
    assert "unit_amount" not in captured.out
    assert captured.err == ""


def test_live_stripe_audit_refuses_secret_key_with_exit_code_2(monkeypatch, capsys):
    monkeypatch.setenv("STRIPE_RESTRICTED_KEY", "sk_test_" + "x" * 24)
    monkeypatch.setenv("PAYDRIFT_DATABASE_URL", "postgresql://never-used")

    exit_code = main(["audit", "--config", str(ROOT / "examples" / "paydrift.stripe.example.yaml")])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "secret key" in captured.err
    assert "sk_test_" not in captured.err
    assert captured.out == ""
