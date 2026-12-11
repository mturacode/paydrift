"""Configuration contracts for explicit YAML schema mapping."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml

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


@dataclass(frozen=True, slots=True)
class DatabaseConfig:
    dsn_env: str
    schema: str
    table: str
    reference_column: str
    status_column: str
    customer_reference_column: str | None


@dataclass(frozen=True, slots=True)
class AppConfig:
    provider: ProviderConfig | StripeProviderConfig
    database: DatabaseConfig
    status_map: Mapping[str, str]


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
        _only_keys(provider_raw, {"type", "mode", "api_key_env"}, "provider")
        mode = _required_string(provider_raw, "mode", "provider").lower()
        if mode not in {"test", "live"}:
            raise ConfigurationError("provider.mode must be 'test' or 'live' for Stripe.")
        return StripeProviderConfig(
            mode=mode,
            api_key_env=_environment_name(
                _required_string(provider_raw, "api_key_env", "provider"),
                "provider.api_key_env",
            ),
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
    _only_keys(root, {"provider", "database", "status_map"}, "configuration")

    provider = _load_provider(_mapping(root.get("provider"), "provider"))

    database_raw = _mapping(root.get("database"), "database")
    _only_keys(database_raw, {"dsn_env", "schema", "table", "columns"}, "database")
    columns_raw = _mapping(database_raw.get("columns"), "database.columns")
    _only_keys(columns_raw, {"reference", "status", "customer_reference"}, "database.columns")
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

    return AppConfig(provider=provider, database=database, status_map=status_map)
