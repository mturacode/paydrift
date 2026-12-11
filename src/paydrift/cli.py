"""Command-line interface for PayDrift audits."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from paydrift import records, stripe
from paydrift.config import AppConfig, ConfigurationError, StripeProviderConfig, load_config
from paydrift.domain import AuditResult, LocalSubscription, ProviderSubscription
from paydrift.iyzico import IyzicoClient, ProviderError, parse_subscription_response
from paydrift.postgres import DatabaseError, fetch_local_subscriptions
from paydrift.reconcile import DriftPolicy, reconcile
from paydrift.report import build_report, format_text


class InputError(ValueError):
    """An offline fixture could not be read or interpreted."""


def _read_json(path: str) -> object:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError:
        raise InputError(f"Could not read fixture file: {path}") from None
    except json.JSONDecodeError as error:
        raise InputError(
            f"Fixture file is not valid JSON (line {error.lineno}, column {error.colno})."
        ) from None


def _load_provider_fixture(path: str, config: AppConfig) -> list[ProviderSubscription]:
    payload = _read_json(path)
    if isinstance(config.provider, StripeProviderConfig):
        subscriptions, has_more = stripe.parse_subscription_list(payload)
        if has_more:
            raise InputError("An offline provider fixture must contain exactly one page.")
        return subscriptions
    subscriptions, page_count = parse_subscription_response(payload)
    if page_count not in {0, 1}:
        raise InputError("An offline provider fixture must contain exactly one page.")
    return subscriptions


def _load_local_fixture(path: str) -> list[LocalSubscription]:
    payload = _read_json(path)
    if not isinstance(payload, Mapping) or not isinstance(payload.get("items"), list):
        raise InputError("Local fixture must be a JSON object containing an 'items' array.")
    subscriptions: list[LocalSubscription] = []
    for item in payload["items"]:
        if not isinstance(item, Mapping):
            raise InputError("Local fixture contains an invalid subscription row.")
        reference = item.get("reference")
        status = item.get("status")
        customer_reference = item.get("customer_reference")
        plan = item.get("plan")
        if not isinstance(reference, str) or not reference.strip():
            raise InputError("Local fixture row is missing a reference.")
        if not isinstance(status, str) or not status.strip():
            raise InputError("Local fixture row is missing a status.")
        if customer_reference is not None and not isinstance(customer_reference, str):
            raise InputError("Local fixture row has an invalid customer reference.")
        if plan is not None and not isinstance(plan, str):
            raise InputError("Local fixture row has an invalid plan.")
        subscriptions.append(
            LocalSubscription(
                reference=reference.strip(),
                status=status.strip(),
                customer_reference=(customer_reference.strip() if customer_reference else None),
                plan_reference=(plan.strip() or None) if plan else None,
            )
        )
    return subscriptions


def _live_stripe_subscriptions(provider: StripeProviderConfig) -> list[ProviderSubscription]:
    api_key = os.environ.get(provider.api_key_env)
    if not api_key:
        raise stripe.ProviderError(
            f"Required environment variable {provider.api_key_env} is not set."
        )
    return stripe.StripeClient(
        api_key=api_key, mode=provider.mode, include_refunds=provider.include_refunds
    ).list_subscriptions()


def _live_sources(config: AppConfig) -> tuple[list[ProviderSubscription], list[LocalSubscription]]:
    if isinstance(config.provider, StripeProviderConfig):
        provider = _live_stripe_subscriptions(config.provider)
        local = fetch_local_subscriptions(config.database)
        return provider, local

    api_key = os.environ.get(config.provider.api_key_env)
    secret_key = os.environ.get(config.provider.secret_key_env)
    if not api_key:
        raise ProviderError(
            f"Required environment variable {config.provider.api_key_env} is not set."
        )
    if not secret_key:
        raise ProviderError(
            f"Required environment variable {config.provider.secret_key_env} is not set."
        )
    base_url = (
        "https://sandbox-api.iyzipay.com"
        if config.provider.environment == "sandbox"
        else "https://api.iyzipay.com"
    )
    provider = IyzicoClient(
        api_key=api_key,
        secret_key=secret_key,
        base_url=base_url,
    ).list_subscriptions()
    local = fetch_local_subscriptions(config.database)
    return provider, local


def policy_for(config: AppConfig) -> DriftPolicy:
    return DriftPolicy.defaults(
        config.provider.type,
        config.status_map,
        billing_statuses=config.drift.billing_statuses,
        entitled_statuses=config.drift.entitled_statuses,
        local_active_statuses=config.drift.local_active_statuses,
        plan_map=config.plan_map,
        plan_prices=config.plan_prices,
    )


def run_audit(
    config: AppConfig,
    provider: list[ProviderSubscription],
    local: list[LocalSubscription],
) -> AuditResult:
    return reconcile(
        provider,
        local,
        config.status_map,
        compare_customer_reference=config.database.customer_reference_column is not None,
        compare_plan=config.database.plan_column is not None,
        policy=policy_for(config),
    )


def _write_text(path: str, text: str) -> None:
    try:
        Path(path).write_text(text, encoding="utf-8")
    except OSError as error:
        raise InputError(f"Could not write {path}: {error.strerror}") from None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="paydrift",
        description="Read-only Stripe/iyzico and PostgreSQL subscription-state reconciliation.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    audit = commands.add_parser("audit", help="compare provider and local subscription state")
    audit.add_argument("--config", required=True, help="YAML configuration file")
    audit.add_argument(
        "--provider-json", help="offline provider response fixture (Stripe or iyzico list page)"
    )
    audit.add_argument("--local-json", help="offline local-row fixture")
    audit.add_argument("--format", choices=("text", "json"), default="text")
    audit.add_argument("--json-out", help="also write the JSON report to this file")
    audit.add_argument(
        "--record-file", help="append a signed, hash-chained run record to this JSON Lines file"
    )
    audit.add_argument("--signing-key", help="Ed25519 private key (PEM) used for --record-file")

    keygen = commands.add_parser("keygen", help="create an Ed25519 key pair for run records")
    keygen.add_argument("--private-key", required=True, help="where to write the private key")
    keygen.add_argument("--public-key", required=True, help="where to write the public key")

    verify = commands.add_parser("verify", help="verify a run-record file")
    verify.add_argument("--record-file", required=True)
    verify.add_argument("--public-key", required=True)
    verify.add_argument("--report", help="also check that a record vouches for this JSON report")
    return parser


def _audit(args: argparse.Namespace) -> int:
    if bool(args.provider_json) != bool(args.local_json):
        print(
            "paydrift: --provider-json and --local-json must be provided together.",
            file=sys.stderr,
        )
        return 2
    if bool(args.record_file) != bool(args.signing_key):
        print(
            "paydrift: --record-file and --signing-key must be provided together.", file=sys.stderr
        )
        return 2

    try:
        signing_key = records.load_private_key(Path(args.signing_key)) if args.signing_key else None
        config = load_config(args.config)
        if args.provider_json:
            provider = _load_provider_fixture(args.provider_json, config)
            local = _load_local_fixture(args.local_json)
            source = "fixture"
        else:
            provider, local = _live_sources(config)
            source = "live"
        result = run_audit(config, provider, local)
        report = build_report(result, config, source=source)
        report_json = json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False)
        if args.json_out:
            _write_text(args.json_out, report_json + "\n")
        if signing_key is not None:
            records.append_record(Path(args.record_file), report, signing_key)
    except (
        ConfigurationError,
        InputError,
        ProviderError,
        stripe.ProviderError,
        DatabaseError,
        records.RecordError,
        ValueError,
    ) as error:
        print(f"paydrift: {error}", file=sys.stderr)
        return 2

    print(report_json if args.format == "json" else format_text(report))
    return 0 if result.clean else 1


def _keygen(args: argparse.Namespace) -> int:
    try:
        key_fingerprint = records.generate_keypair(Path(args.private_key), Path(args.public_key))
    except records.RecordError as error:
        print(f"paydrift: {error}", file=sys.stderr)
        return 2
    print(f"Wrote {args.private_key} (keep it secret) and {args.public_key}.")
    print(f"Public key fingerprint (sha256): {key_fingerprint}")
    return 0


def _verify(args: argparse.Namespace) -> int:
    try:
        public_key = records.load_public_key(Path(args.public_key))
        report = _read_json(args.report) if args.report else None
        if report is not None and not isinstance(report, dict):
            raise InputError("The report must be a PayDrift JSON report.")
        outcome = records.verify_records(Path(args.record_file), public_key, report=report)
    except (records.RecordError, InputError) as error:
        print(f"paydrift: {error}", file=sys.stderr)
        return 2
    if outcome.ok:
        print(f"OK: {outcome.record_count} record(s), chain intact, every signature valid.")
        print(f"Last record hash: {outcome.last_hash}")
        print("Keep this hash somewhere else to detect records cut from the end later.")
        return 0
    print(f"FAILED: {len(outcome.problems)} problem(s) in {outcome.record_count} record(s).")
    for problem in outcome.problems:
        print(f"- {problem}")
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    """Run a PayDrift command and return a process exit status."""
    args = _parser().parse_args(argv)
    if args.command == "keygen":
        return _keygen(args)
    if args.command == "verify":
        return _verify(args)
    return _audit(args)
