from __future__ import annotations

import json
import os
import stat

import pytest

from paydrift import records


def report(findings: int = 1) -> dict:
    return {
        "schema_version": 1,
        "generated_at": "2026-12-11T12:00:00Z",
        "source": "fixture",
        "provider": {"type": "stripe", "mode": "test"},
        "provider_count": 3,
        "local_count": 3,
        "finding_count": findings,
        "counts_by_code": {"unpaid_but_active": findings},
        "monthly_money_at_risk": [
            {"amount_minor": 1900, "currency": "USD", "display": "USD 19.00", "period": "month"}
        ],
        "findings": [],
    }


@pytest.fixture
def keys(tmp_path):
    private_path = tmp_path / "paydrift.key"
    public_path = tmp_path / "paydrift.pub"
    fingerprint = records.generate_keypair(private_path, public_path)
    return (
        records.load_private_key(private_path),
        records.load_public_key(public_path),
        fingerprint,
        private_path,
    )


def test_keygen_writes_a_private_key_only_the_owner_can_read_and_never_overwrites(keys, tmp_path):
    _, public_key, fingerprint, private_path = keys
    assert stat.S_IMODE(os.stat(private_path).st_mode) == 0o600
    assert fingerprint == records.fingerprint(public_key)
    with pytest.raises(records.RecordError, match="overwrite"):
        records.generate_keypair(private_path, tmp_path / "other.pub")


def test_appended_records_chain_and_verify(keys, tmp_path):
    private_key, public_key, fingerprint, _ = keys
    path = tmp_path / "runs.jsonl"
    first = records.append_record(path, report(1), private_key)
    second = records.append_record(path, report(2), private_key)

    assert first["seq"] == 1
    assert first["prev_hash"] == records.GENESIS_HASH
    assert second["seq"] == 2
    assert second["prev_hash"] == first["hash"]
    assert second["public_key_sha256"] == fingerprint
    assert second["summary"]["monthly_money_at_risk"] == [{"amount_minor": 1900, "currency": "USD"}]

    outcome = records.verify_records(path, public_key, report=report(2))
    assert outcome.ok
    assert outcome.record_count == 2
    assert outcome.last_hash == second["hash"]


def _rewrite(path, index, change):
    lines = path.read_text(encoding="utf-8").splitlines()
    record = json.loads(lines[index])
    change(record)
    lines[index] = json.dumps(record, sort_keys=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_verify_finds_an_edited_summary(keys, tmp_path):
    private_key, public_key, _, _ = keys
    path = tmp_path / "runs.jsonl"
    records.append_record(path, report(3), private_key)
    records.append_record(path, report(1), private_key)
    _rewrite(path, 0, lambda record: record["summary"].update(finding_count=0))

    outcome = records.verify_records(path, public_key)
    assert not outcome.ok
    assert any("line 1: contents do not match" in problem for problem in outcome.problems)
    assert any("line 2: does not link" in problem for problem in outcome.problems)


def test_verify_finds_a_resigned_record_from_another_key(keys, tmp_path):
    private_key, public_key, _, _ = keys
    other_private = tmp_path / "other.key"
    records.generate_keypair(other_private, tmp_path / "other.pub")
    path = tmp_path / "runs.jsonl"
    records.append_record(path, report(), private_key)
    records.append_record(path, report(), records.load_private_key(other_private))

    problems = records.verify_records(path, public_key).problems
    assert "line 2: signed by a different key" in problems
    assert "line 2: signature is not valid" in problems


def test_verify_finds_a_removed_middle_record_and_an_unknown_report(keys, tmp_path):
    private_key, public_key, _, _ = keys
    path = tmp_path / "runs.jsonl"
    for count in (1, 2, 3):
        records.append_record(path, report(count), private_key)
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text(lines[0] + "\n" + lines[2] + "\n", encoding="utf-8")

    problems = records.verify_records(path, public_key, report=report(9)).problems
    assert "line 2: sequence is 3, expected 2" in problems
    assert "line 2: does not link to the previous record" in problems
    assert "the report does not match any record in the file" in problems


def test_append_refuses_to_extend_an_altered_file(keys, tmp_path):
    private_key, _, _, _ = keys
    path = tmp_path / "runs.jsonl"
    records.append_record(path, report(), private_key)
    _rewrite(path, 0, lambda record: record.update(created_at="2020-01-01T00:00:00Z"))

    with pytest.raises(records.RecordError, match="altered"):
        records.append_record(path, report(), private_key)


def test_verify_requires_an_existing_file_and_an_ed25519_key(keys, tmp_path):
    _, public_key, _, _ = keys
    with pytest.raises(records.RecordError, match="not found"):
        records.verify_records(tmp_path / "missing.jsonl", public_key)
    (tmp_path / "bad.pub").write_text("not a key", encoding="utf-8")
    with pytest.raises(records.RecordError, match="PEM"):
        records.load_public_key(tmp_path / "bad.pub")
