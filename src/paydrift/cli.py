"""Command-line interface for PayDrift audits."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from paydrift import stripe
from paydrift.config import AppConfig, ConfigurationError, StripeProviderConfig, load_config
from paydrift.domain import AuditResult, LocalSubscription, ProviderSubscription
from paydrift.iyzico import IyzicoClient, ProviderError, parse_subscription_response
from paydrift.postgres import DatabaseError, fetch_local_subscriptions
from paydrift.reconcile import reconcile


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
        if not isinstance(reference, str) or not reference.strip():
            raise InputError("Local fixture row is missing a reference.")
        if not isinstance(status, str) or not status.strip():
            raise InputError("Local fixture row is missing a status.")
        if customer_reference is not None and not isinstance(customer_reference, str):
            raise InputError("Local fixture row has an invalid customer reference.")
        subscriptions.append(
            LocalSubscription(
                reference=reference.strip(),
                status=status.strip(),
                customer_reference=(customer_reference.strip() if customer_reference else None),
            )
        )
    return subscriptions


def _live_stripe_subscriptions(provider: StripeProviderConfig) -> list[ProviderSubscription]:
    api_key = os.environ.get(provider.api_key_env)
    if not api_key:
        raise stripe.ProviderError(
            f"Required environment variable {provider.api_key_env} is not set."
        )
    return stripe.StripeClient(api_key=api_key, mode=provider.mode).list_subscriptions()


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


def _format_text(result: AuditResult) -> str:
    lines = [
        "PayDrift audit",
        f"Provider subscriptions: {result.provider_count}",
        f"Local subscriptions:    {result.local_count}",
        f"Findings:               {len(result.findings)}",
    ]
    if result.clean:
        lines.extend(["", "No drift found."])
        return "\n".join(lines)

    lines.extend(["", "Review items (no data was changed):"])
    for finding in result.findings:
        provider_status = finding.provider_status or "—"
        local_status = finding.local_status or "—"
        lines.extend(
            [
                f"- {finding.code}: {finding.reference}",
                f"  Provider: {provider_status} | Local: {local_status}",
                f"  Recommendation: {finding.recommendation}",
            ]
        )
    return "\n".join(lines)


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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run a read-only audit and return a process exit status."""
    args = _parser().parse_args(argv)
    if bool(args.provider_json) != bool(args.local_json):
        print(
            "paydrift: --provider-json and --local-json must be provided together.",
            file=sys.stderr,
        )
        return 2

    try:
        config = load_config(args.config)
        if args.provider_json:
            provider = _load_provider_fixture(args.provider_json, config)
            local = _load_local_fixture(args.local_json)
        else:
            provider, local = _live_sources(config)
        result = reconcile(
            provider,
            local,
            config.status_map,
            compare_customer_reference=config.database.customer_reference_column is not None,
        )
    except (
        ConfigurationError,
        InputError,
        ProviderError,
        stripe.ProviderError,
        DatabaseError,
        ValueError,
    ) as error:
        print(f"paydrift: {error}", file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    else:
        print(_format_text(result))
    return 0 if result.clean else 1
