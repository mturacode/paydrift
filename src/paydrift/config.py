"""Configuration contracts for explicit YAML schema mapping."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml

from paydrift.money import Money, MoneyError, parse_major_amount

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ENVIRONMENT_VARIABLE = re.compile(r"^[A-Z_][A-Z0-9_]*$")


class ConfigurationError(ValueError):
    """The PayDrift configuration is missing or invalid."""


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    """Iyzico provider settings (``provider.type: iyzico``, the default)."""

    environment: str
    api_key_env: str
    secret_key_env: str
    type: str = "iyzico"


@dataclass(frozen=True, slots=True)
class StripeProviderConfig:
    """Stripe provider settings (``provider.type: stripe``).

    ``mode`` must be named explicitly and must match the key prefix, so a live
    key is never used by accident.
    """

    mode: str
    api_key_env: str
    type: str = "stripe"
    # Opt-in: also read whether the latest invoice's charge was refunded.
    # Needs Read access to Invoices and Charges on the restricted key.
    include_refunds: bool = False


@dataclass(frozen=True, slots=True)
class DatabaseConfig:
    dsn_env: str
    schema: str
    table: str
    reference_column: str
    status_column: str
    customer_reference_column: str | None
    plan_column: str | None = None


@dataclass(frozen=True, slots=True)
class DriftConfig:
    """Optional overrides for what statuses mean; ``None`` keeps the defaults."""

    billing_statuses: tuple[str, ...] | None = None
    entitled_statuses: tuple[str, ...] | None = None
    local_active_statuses: tuple[str, ...] | None = None


SEVERITY_LEVELS = ("low", "medium", "high")


@dataclass(frozen=True, slots=True)
class AlertChannel:
    """One alert destination. Secrets are environment-variable names only."""

    type: str
    # Environment-variable names, by role (for example ``webhook_url``).
    env: Mapping[str, str]
    # Non-secret settings (for example the SMTP host or the email recipients).
    options: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class AlertsConfig:
    min_severity: str = "high"
    channels: tuple[AlertChannel, ...] = ()


@dataclass(frozen=True, slots=True)
class AppConfig:
    provider: ProviderConfig | StripeProviderConfig
    database: DatabaseConfig
    status_map: Mapping[str, str]
    drift: DriftConfig = DriftConfig()
    plan_map: Mapping[str, str] | None = None
    plan_prices: Mapping[str, Money] | None = None
    alerts: AlertsConfig = AlertsConfig()


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ConfigurationError(f"{label} must be a YAML mapping.")
    return value


def _required_string(mapping: Mapping[str, object], key: str, label: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError(f"{label}.{key} must be a non-empty string.")
    return value.strip()


def _environment_name(value: str, label: str) -> str:
    if not _ENVIRONMENT_VARIABLE.fullmatch(value):
        raise ConfigurationError(f"{label} must be an uppercase environment-variable name.")
    return value


def _identifier(value: str, label: str) -> str:
    if not _IDENTIFIER.fullmatch(value):
        raise ConfigurationError(f"{label} must be a simple SQL identifier.")
    return value


def _only_keys(mapping: Mapping[str, object], allowed: set[str], label: str) -> None:
    unexpected = set(mapping) - allowed
    if unexpected:
        names = ", ".join(sorted(unexpected))
        raise ConfigurationError(f"Unexpected key(s) in {label}: {names}.")


def _load_provider(provider_raw: Mapping[str, object]) -> ProviderConfig | StripeProviderConfig:
    provider_type = provider_raw.get("type", "iyzico")
    if not isinstance(provider_type, str) or provider_type.strip().lower() not in {
        "iyzico",
        "stripe",
    }:
        raise ConfigurationError("provider.type must be 'iyzico' or 'stripe'.")
    provider_type = provider_type.strip().lower()

    if provider_type == "stripe":
        _only_keys(provider_raw, {"type", "mode", "api_key_env", "include_refunds"}, "provider")
        mode = _required_string(provider_raw, "mode", "provider").lower()
        if mode not in {"test", "live"}:
            raise ConfigurationError("provider.mode must be 'test' or 'live' for Stripe.")
        include_refunds = provider_raw.get("include_refunds", False)
        if not isinstance(include_refunds, bool):
            raise ConfigurationError("provider.include_refunds must be true or false.")
        return StripeProviderConfig(
            mode=mode,
            api_key_env=_environment_name(
                _required_string(provider_raw, "api_key_env", "provider"),
                "provider.api_key_env",
            ),
            include_refunds=include_refunds,
        )

    _only_keys(provider_raw, {"type", "environment", "api_key_env", "secret_key_env"}, "provider")
    environment = _required_string(provider_raw, "environment", "provider").lower()
    if environment not in {"sandbox", "production"}:
        raise ConfigurationError("provider.environment must be 'sandbox' or 'production'.")
    return ProviderConfig(
        environment=environment,
        api_key_env=_environment_name(
            _required_string(provider_raw, "api_key_env", "provider"),
            "provider.api_key_env",
        ),
        secret_key_env=_environment_name(
            _required_string(provider_raw, "secret_key_env", "provider"),
            "provider.secret_key_env",
        ),
    )


def load_config(path: str | Path) -> AppConfig:
    """Load and validate a PayDrift YAML configuration.

    Credential values are never read from the YAML file. It contains only the
    environment-variable names from which the live adapters may retrieve them.
    """
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except OSError:
        raise ConfigurationError(f"Could not read configuration file: {path}") from None
    except yaml.YAMLError:
        raise ConfigurationError("Configuration file is not valid YAML.") from None

    root = _mapping(raw, "Configuration")
    _only_keys(
        root,
        {"provider", "database", "status_map", "drift", "plans", "alerts"},
        "configuration",
    )

    provider = _load_provider(_mapping(root.get("provider"), "provider"))

    database_raw = _mapping(root.get("database"), "database")
    _only_keys(database_raw, {"dsn_env", "schema", "table", "columns"}, "database")
    columns_raw = _mapping(database_raw.get("columns"), "database.columns")
    _only_keys(
        columns_raw, {"reference", "status", "customer_reference", "plan"}, "database.columns"
    )
    database = DatabaseConfig(
        dsn_env=_environment_name(
            _required_string(database_raw, "dsn_env", "database"),
            "database.dsn_env",
        ),
        schema=_identifier(_required_string(database_raw, "schema", "database"), "database.schema"),
        table=_identifier(_required_string(database_raw, "table", "database"), "database.table"),
        reference_column=_identifier(
            _required_string(columns_raw, "reference", "database.columns"),
            "database.columns.reference",
        ),
        status_column=_identifier(
            _required_string(columns_raw, "status", "database.columns"),
            "database.columns.status",
        ),
        customer_reference_column=(
            _identifier(columns_raw["customer_reference"], "database.columns.customer_reference")
            if "customer_reference" in columns_raw
            and isinstance(columns_raw["customer_reference"], str)
            and columns_raw["customer_reference"].strip()
            else None
        ),
    )
    if "customer_reference" in columns_raw and database.customer_reference_column is None:
        raise ConfigurationError("database.columns.customer_reference must be a SQL identifier.")
    if "plan" in columns_raw:
        plan_column = columns_raw["plan"]
        if not isinstance(plan_column, str) or not plan_column.strip():
            raise ConfigurationError("database.columns.plan must be a SQL identifier.")
        database = DatabaseConfig(
            dsn_env=database.dsn_env,
            schema=database.schema,
            table=database.table,
            reference_column=database.reference_column,
            status_column=database.status_column,
            customer_reference_column=database.customer_reference_column,
            plan_column=_identifier(plan_column.strip(), "database.columns.plan"),
        )

    status_raw = _mapping(root.get("status_map"), "status_map")
    if not status_raw:
        raise ConfigurationError(
            "status_map must contain at least one provider-to-local status mapping."
        )
    status_map: dict[str, str] = {}
    for provider_status, local_status in status_raw.items():
        if not isinstance(local_status, str) or not local_status.strip():
            raise ConfigurationError("Every status_map value must be a non-empty string.")
        if not provider_status.strip():
            raise ConfigurationError("Every status_map key must be a non-empty provider status.")
        normalized_key = provider_status.strip().upper()
        if normalized_key in status_map:
            raise ConfigurationError(
                f"Duplicate normalized provider status in status_map: {normalized_key}."
            )
        status_map[normalized_key] = local_status.strip().casefold()

    drift = _load_drift(root.get("drift"))
    plan_map, plan_prices = _load_plans(root.get("plans"))
    return AppConfig(
        provider=provider,
        database=database,
        status_map=status_map,
        drift=drift,
        plan_map=plan_map,
        plan_prices=plan_prices,
        alerts=_load_alerts(root.get("alerts")),
    )


def _string_list(value: object, label: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ConfigurationError(f"{label} must be a non-empty list of statuses.")
    items: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ConfigurationError(f"{label} must contain only non-empty strings.")
        items.append(item.strip())
    return tuple(items)


def _load_drift(value: object) -> DriftConfig:
    if value is None:
        return DriftConfig()
    raw = _mapping(value, "drift")
    keys = {"billing_statuses", "entitled_statuses", "local_active_statuses"}
    _only_keys(raw, keys, "drift")
    return DriftConfig(
        **{key: _string_list(raw[key], f"drift.{key}") for key in sorted(keys) if key in raw}
    )


def _load_plans(value: object) -> tuple[dict[str, str] | None, dict[str, Money] | None]:
    if value is None:
        return None, None
    raw = _mapping(value, "plans")
    plan_map: dict[str, str] = {}
    plan_prices: dict[str, Money] = {}
    for plan_id, entry_raw in raw.items():
        if not plan_id.strip():
            raise ConfigurationError("Every plans key must be a non-empty provider plan id.")
        label = f"plans.{plan_id}"
        entry = _mapping(entry_raw, label)
        _only_keys(entry, {"local", "monthly_price", "currency"}, label)
        if "local" in entry:
            plan_map[plan_id.strip()] = _required_string(entry, "local", label)
        if ("monthly_price" in entry) != ("currency" in entry):
            raise ConfigurationError(f"{label} needs both monthly_price and currency, or neither.")
        if "monthly_price" in entry:
            currency = _required_string(entry, "currency", label).upper()
            if len(currency) != 3 or not currency.isalpha():
                raise ConfigurationError(f"{label}.currency must be a three-letter ISO code.")
            try:
                minor = parse_major_amount(entry["monthly_price"], currency)
            except MoneyError as error:
                raise ConfigurationError(f"{label}.monthly_price: {error}") from None
            plan_prices[plan_id.strip()] = Money(minor, currency)
    return plan_map or None, plan_prices or None


# Per channel type: required env roles, optional env roles, required and optional options.
_CHANNEL_SPECS: dict[str, tuple[set[str], set[str], set[str], set[str]]] = {
    "slack": ({"webhook_url_env"}, set(), set(), set()),
    "discord": ({"webhook_url_env"}, set(), set(), set()),
    "ntfy": ({"topic_url_env"}, {"token_env"}, set(), set()),
    "telegram": ({"bot_token_env", "chat_id_env"}, set(), set(), set()),
    "email": (
        set(),
        {"username_env", "password_env"},
        {"smtp_host", "from", "to"},
        {"smtp_port", "starttls"},
    ),
}


def _load_alerts(value: object) -> AlertsConfig:
    if value is None:
        return AlertsConfig()
    raw = _mapping(value, "alerts")
    _only_keys(raw, {"min_severity", "channels"}, "alerts")
    min_severity = raw.get("min_severity", "high")
    if not isinstance(min_severity, str) or min_severity.strip().lower() not in SEVERITY_LEVELS:
        raise ConfigurationError("alerts.min_severity must be 'low', 'medium' or 'high'.")
    channels_raw = raw.get("channels")
    if not isinstance(channels_raw, list) or not channels_raw:
        raise ConfigurationError("alerts.channels must be a non-empty list.")
    channels = tuple(
        _load_channel(entry, f"alerts.channels[{index}]")
        for index, entry in enumerate(channels_raw)
    )
    return AlertsConfig(min_severity=min_severity.strip().lower(), channels=channels)


def _load_channel(value: object, label: str) -> AlertChannel:
    entry = _mapping(value, label)
    channel_type = entry.get("type")
    if not isinstance(channel_type, str) or channel_type.strip().lower() not in _CHANNEL_SPECS:
        names = ", ".join(sorted(_CHANNEL_SPECS))
        raise ConfigurationError(f"{label}.type must be one of: {names}.")
    channel_type = channel_type.strip().lower()
    required_env, optional_env, required_options, optional_options = _CHANNEL_SPECS[channel_type]
    _only_keys(
        entry,
        {"type"} | required_env | optional_env | required_options | optional_options,
        label,
    )
    env: dict[str, str] = {}
    for key in sorted(required_env | optional_env):
        if key in entry or key in required_env:
            env[key.removesuffix("_env")] = _environment_name(
                _required_string(entry, key, label), f"{label}.{key}"
            )
    options: dict[str, object] = {}
    if channel_type == "email":
        options["smtp_host"] = _required_string(entry, "smtp_host", label)
        options["from"] = _email_address(_required_string(entry, "from", label), f"{label}.from")
        recipients = entry.get("to")
        if isinstance(recipients, str):
            recipients = [recipients]
        if not isinstance(recipients, list) or not recipients:
            raise ConfigurationError(f"{label}.to must be an address or a list of addresses.")
        options["to"] = tuple(_email_address(item, f"{label}.to") for item in recipients)
        port = entry.get("smtp_port", 587)
        if not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536:
            raise ConfigurationError(f"{label}.smtp_port must be a port number.")
        options["smtp_port"] = port
        starttls = entry.get("starttls", True)
        if not isinstance(starttls, bool):
            raise ConfigurationError(f"{label}.starttls must be true or false.")
        options["starttls"] = starttls
        if ("username" in env) != ("password" in env):
            raise ConfigurationError(
                f"{label} needs both username_env and password_env, or neither."
            )
    return AlertChannel(type=channel_type, env=env, options=options)


def _email_address(value: object, label: str) -> str:
    if (
        not isinstance(value, str)
        or value.count("@") != 1
        or any(char.isspace() or char in "<>,;" for char in value)
        or value.startswith("@")
        or value.endswith("@")
    ):
        raise ConfigurationError(f"{label} must be a plain email address.")
    return value
