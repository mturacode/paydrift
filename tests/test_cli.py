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
