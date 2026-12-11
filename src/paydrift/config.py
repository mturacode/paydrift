"""Configuration contracts for explicit YAML schema mapping."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


class ConfigurationError(ValueError):
    """The PayDrift configuration is missing or invalid."""


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    environment: str
    api_key_env: str
    secret_key_env: str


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
    provider: ProviderConfig
    database: DatabaseConfig
    status_map: Mapping[str, str]


def load_config(path: str | Path) -> AppConfig:
    """Load and validate a PayDrift YAML configuration."""
    raise NotImplementedError
