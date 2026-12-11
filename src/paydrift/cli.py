"""Command-line interface for PayDrift audits."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from paydrift import alerts, metrics, records, stripe
from paydrift.config import AppConfig, ConfigurationError, StripeProviderConfig, load_config
from paydrift.domain import AuditResult, LocalSubscription, ProviderSubscription
from paydrift.html_report import render_html
from paydrift.iyzico import IyzicoClient, ProviderError, parse_subscription_response
from paydrift.postgres import DatabaseError, fetch_local_subscriptions
from paydrift.reconcile import DriftPolicy, reconcile
from paydrift.report import build_report, format_text

EXIT_CLEAN = 0
EXIT_DRIFT = 1
EXIT_ERROR = 2
EXIT_ALERT_FAILED = 3
_SEVERITY_ORDER = ("low", "medium", "high")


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
    audit.add_argument(
        "--local-json",
        help="offline local-row fixture; without it, --provider-json is compared with PostgreSQL",
    )
    audit.add_argument("--format", choices=("text", "json"), default="text")
    audit.add_argument("--json-out", help="also write the JSON report to this file")
    audit.add_argument(
        "--record-file", help="append a signed, hash-chained run record to this JSON Lines file"
    )
    audit.add_argument("--signing-key", help="Ed25519 private key (PEM) used for --record-file")
    audit.add_argument("--html-out", help="also write a self-contained HTML report to this file")
    audit.add_argument(
        "--metrics-out", help="write Prometheus textfile-collector metrics to this file"
    )
    audit.add_argument(
        "--fail-on",
        choices=_SEVERITY_ORDER,
        default="low",
        help="exit 1 only for findings at or above this severity (default: low, any finding)",
    )
    alert_mode = audit.add_mutually_exclusive_group()
    alert_mode.add_argument(
        "--send-alerts", action="store_true", help="send the alerts configured under alerts:"
    )
    alert_mode.add_argument(
        "--dry-run-alerts",
        action="store_true",
        help="show which alerts would be sent, without sending anything",
    )

    keygen = commands.add_parser("keygen", help="create an Ed25519 key pair for run records")
    keygen.add_argument("--private-key", required=True, help="where to write the private key")
    keygen.add_argument("--public-key", required=True, help="where to write the public key")

    verify = commands.add_parser("verify", help="verify a run-record file")
    verify.add_argument("--record-file", required=True)
    verify.add_argument("--public-key", required=True)
    verify.add_argument("--report", help="also check that a record vouches for this JSON report")
    return parser


def _audit(args: argparse.Namespace) -> int:
    if args.local_json and not args.provider_json:
        print(
            "paydrift: --local-json needs --provider-json; a live provider read with offline "
            "local rows is not supported.",
            file=sys.stderr,
        )
        return 2
    if bool(args.record_file) != bool(args.signing_key):
        print(
            "paydrift: --record-file and --signing-key must be provided together.", file=sys.stderr
        )
        return 2

    report = None
    try:
        signing_key = records.load_private_key(Path(args.signing_key)) if args.signing_key else None
        config = load_config(args.config)
        if (args.send_alerts or args.dry_run_alerts) and not config.alerts.channels:
            raise InputError("--send-alerts needs an alerts: section with channels in the config.")
        if args.provider_json and args.local_json:
            provider = _load_provider_fixture(args.provider_json, config)
            local = _load_local_fixture(args.local_json)
            source = "fixture"
        elif args.provider_json:
            # A provider export compared with the live database: useful for demos and for
            # teams that cannot give PayDrift a provider key.
            provider = _load_provider_fixture(args.provider_json, config)
            local = fetch_local_subscriptions(config.database)
            source = "mixed"
        else:
            provider, local = _live_sources(config)
            source = "live"
        result = run_audit(config, provider, local)
        report = build_report(result, config, source=source)
        report_json = json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False)
        if args.json_out:
            _write_text(args.json_out, report_json + "\n")
        if args.html_out:
            _write_text(args.html_out, render_html(report))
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
        _write_metrics(args.metrics_out, None)
        return EXIT_ERROR

    print(report_json if args.format == "json" else format_text(report))
    if not _write_metrics(args.metrics_out, report):
        return EXIT_ERROR

    exit_code = EXIT_DRIFT if _has_findings_at(report, args.fail_on) else EXIT_CLEAN
    if args.send_alerts or args.dry_run_alerts:
        outcomes = alerts.send_alerts(report, config.alerts, dry_run=args.dry_run_alerts)
        if not outcomes:
            print(
                f"paydrift: no findings at or above {config.alerts.min_severity}; "
                "no alerts needed.",
                file=sys.stderr,
            )
        for outcome in outcomes:
            print(f"paydrift: alert via {outcome.channel}: {outcome.detail}", file=sys.stderr)
        if args.send_alerts and any(not outcome.delivered for outcome in outcomes):
            return EXIT_ALERT_FAILED
    return exit_code


def _has_findings_at(report: dict, threshold: str) -> bool:
    floor = _SEVERITY_ORDER.index(threshold)
    return any(
        _SEVERITY_ORDER.index(finding["severity"]) >= floor for finding in report["findings"]
    )


def _write_metrics(path: str | None, report: dict | None) -> bool:
    if not path:
        return True
    try:
        metrics.write_metrics(
            Path(path), metrics.render_metrics(report, success=report is not None)
        )
    except OSError as error:
        print(f"paydrift: could not write metrics to {path}: {error.strerror}", file=sys.stderr)
        return False
    return True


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
