"""Signed, hash-chained run records.

Every audit can append one line to a JSON Lines file. Each record holds the
SHA-256 of the canonical JSON report, a summary, the hash of the previous
record and an Ed25519 signature over its own hash. Editing, removing or
reordering any earlier line breaks the chain, and :func:`verify_records`
says where. Lines cut from the end of the file cannot be detected from the
file alone, so keep the last hash that ``paydrift verify`` prints somewhere
else (a ticket, a commit, a log) if that matters.
"""

from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

RECORD_VERSION = 1
GENESIS_HASH = "0" * 64


class RecordError(RuntimeError):
    """A key or record file could not be read, written or trusted."""


def canonical_json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def generate_keypair(private_path: Path, public_path: Path) -> str:
    """Write a new Ed25519 key pair and return the public-key fingerprint.

    The private key is written with mode 0600 and never overwrites a file.
    """
    for path in (private_path, public_path):
        if path.exists():
            raise RecordError(f"Refusing to overwrite existing file: {path}")
    key = Ed25519PrivateKey.generate()
    private_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    try:
        descriptor = os.open(private_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(private_pem)
        public_path.write_bytes(public_pem)
    except OSError as error:
        raise RecordError(f"Could not write key files: {error.strerror}") from None
    return fingerprint(key.public_key())


def fingerprint(public_key: Ed25519PublicKey) -> str:
    raw = public_key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return sha256_hex(raw)


def load_private_key(path: Path) -> Ed25519PrivateKey:
    try:
        key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    except OSError:
        raise RecordError(f"Could not read signing key: {path}") from None
    except (ValueError, TypeError):
        raise RecordError("Signing key is not an unencrypted PEM private key.") from None
    if not isinstance(key, Ed25519PrivateKey):
        raise RecordError("Signing key must be an Ed25519 key (see `paydrift keygen`).")
    return key


def load_public_key(path: Path) -> Ed25519PublicKey:
    try:
        key = serialization.load_pem_public_key(path.read_bytes())
    except OSError:
        raise RecordError(f"Could not read public key: {path}") from None
    except ValueError:
        raise RecordError("Public key is not a PEM public key.") from None
    if not isinstance(key, Ed25519PublicKey):
        raise RecordError("Public key must be an Ed25519 key.")
    return key


def _record_hash(record: dict[str, Any]) -> str:
    body = {key: value for key, value in record.items() if key not in {"hash", "signature"}}
    return sha256_hex(canonical_json(body))


def _summary(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "provider": report.get("provider"),
        "source": report.get("source"),
        "provider_count": report.get("provider_count"),
        "local_count": report.get("local_count"),
        "finding_count": report.get("finding_count"),
        "counts_by_code": report.get("counts_by_code"),
        "monthly_money_at_risk": [
            {"amount_minor": item["amount_minor"], "currency": item["currency"]}
            for item in report.get("monthly_money_at_risk", [])
        ],
    }


def _read_lines(path: Path) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except OSError:
        raise RecordError(f"Could not read record file: {path}") from None
    return [line for line in text.splitlines() if line.strip()]


def append_record(path: Path, report: dict[str, Any], key: Ed25519PrivateKey) -> dict[str, Any]:
    """Append a signed record for ``report`` and return it.

    The file is locked while the last record is read and the new one written,
    so two runs cannot both claim the same sequence number.
    """
    try:
        handle = open(path, "a+", encoding="utf-8")  # noqa: SIM115 - held for the lock
    except OSError:
        raise RecordError(f"Could not open record file: {path}") from None
    with handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        handle.seek(0)
        lines = [line for line in handle.read().splitlines() if line.strip()]
        if lines:
            try:
                previous = json.loads(lines[-1])
                seq = int(previous["seq"]) + 1
                prev_hash = str(previous["hash"])
            except (ValueError, KeyError, TypeError):
                raise RecordError(
                    "The last line of the record file is not a valid record; run "
                    "`paydrift verify` before appending."
                ) from None
            if prev_hash != _record_hash(previous):
                raise RecordError(
                    "The last record in the file has been altered; run `paydrift verify`."
                )
        else:
            seq, prev_hash = 1, GENESIS_HASH
        record: dict[str, Any] = {
            "version": RECORD_VERSION,
            "seq": seq,
            "created_at": report.get("generated_at"),
            "prev_hash": prev_hash,
            "report_sha256": sha256_hex(canonical_json(report)),
            "summary": _summary(report),
            "public_key_sha256": fingerprint(key.public_key()),
        }
        record["hash"] = _record_hash(record)
        record["signature"] = base64.b64encode(key.sign(record["hash"].encode())).decode()
        handle.seek(0, os.SEEK_END)
        handle.write(json.dumps(record, sort_keys=True, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return record


@dataclass(frozen=True, slots=True)
class VerifyResult:
    record_count: int
    problems: tuple[str, ...]
    last_hash: str

    @property
    def ok(self) -> bool:
        return not self.problems


def verify_records(
    path: Path,
    public_key: Ed25519PublicKey,
    *,
    report: dict[str, Any] | None = None,
) -> VerifyResult:
    """Check every record's hash, signature, sequence and link to the previous one.

    With ``report``, also check that some record vouches for exactly that report.
    """
    if not path.exists():
        raise RecordError(f"Record file not found: {path}")
    lines = _read_lines(path)
    expected_fingerprint = fingerprint(public_key)
    problems: list[str] = []
    prev_hash = GENESIS_HASH
    report_hashes: set[str] = set()
    for index, line in enumerate(lines, start=1):
        try:
            record = json.loads(line)
            if not isinstance(record, dict):
                raise ValueError
        except ValueError:
            problems.append(f"line {index}: not a JSON object")
            break
        if record.get("seq") != index:
            problems.append(f"line {index}: sequence is {record.get('seq')!r}, expected {index}")
        if record.get("prev_hash") != prev_hash:
            problems.append(f"line {index}: does not link to the previous record")
        computed = _record_hash(record)
        if record.get("hash") != computed:
            problems.append(f"line {index}: contents do not match its hash")
        if record.get("public_key_sha256") != expected_fingerprint:
            problems.append(f"line {index}: signed by a different key")
        try:
            signature = base64.b64decode(str(record.get("signature", "")), validate=True)
            public_key.verify(signature, computed.encode())
        except (ValueError, InvalidSignature):
            problems.append(f"line {index}: signature is not valid")
        report_hashes.add(str(record.get("report_sha256")))
        prev_hash = computed
    if report is not None and sha256_hex(canonical_json(report)) not in report_hashes:
        problems.append("the report does not match any record in the file")
    return VerifyResult(record_count=len(lines), problems=tuple(problems), last_hash=prev_hash)
