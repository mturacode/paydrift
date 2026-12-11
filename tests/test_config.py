from __future__ import annotations

import textwrap

import pytest

from paydrift.config import ConfigurationError, StripeProviderConfig, load_config

VALID_CONFIG = textwrap.dedent(
    """\
    provider:
      environment: sandbox
      api_key_env: IYZICO_API_KEY
      secret_key_env: IYZICO_SECRET_KEY
    database:
      dsn_env: PAYDRIFT_DATABASE_URL
      schema: billing
      table: subscriptions
      columns:
        reference: iyzico_reference
        status: state
        customer_reference: iyzico_customer_reference
    status_map:
      ACTIVE: active
      UNPAID: past_due
      CANCELED: canceled
    """
)


def test_load_config_returns_explicit_provider_and_database_mapping(tmp_path):
    config_path = tmp_path / "paydrift.yaml"
    config_path.write_text(VALID_CONFIG, encoding="utf-8")

    config = load_config(config_path)

    assert config.provider.environment == "sandbox"
    assert config.provider.api_key_env == "IYZICO_API_KEY"
    assert config.database.schema == "billing"
    assert config.database.table == "subscriptions"
    assert config.database.reference_column == "iyzico_reference"
    assert config.database.status_column == "state"
    assert config.database.customer_reference_column == "iyzico_customer_reference"
    assert config.status_map == {
        "ACTIVE": "active",
        "UNPAID": "past_due",
        "CANCELED": "canceled",
    }


def test_load_config_rejects_unsafe_table_identifier(tmp_path):
    unsafe = VALID_CONFIG.replace("table: subscriptions", "table: subscriptions; DROP TABLE users")
    config_path = tmp_path / "unsafe.yaml"
    config_path.write_text(unsafe, encoding="utf-8")

    with pytest.raises(ConfigurationError, match="table"):
        load_config(config_path)


def test_load_config_rejects_unknown_provider_environment(tmp_path):
    invalid = VALID_CONFIG.replace("environment: sandbox", "environment: staging")
    config_path = tmp_path / "invalid.yaml"
    config_path.write_text(invalid, encoding="utf-8")

    with pytest.raises(ConfigurationError, match="environment"):
        load_config(config_path)


STRIPE_CONFIG = VALID_CONFIG.replace(
    """provider:
  environment: sandbox
  api_key_env: IYZICO_API_KEY
  secret_key_env: IYZICO_SECRET_KEY
""",
    """provider:
  type: stripe
  mode: test
  api_key_env: STRIPE_RESTRICTED_KEY
""",
)


def test_load_config_defaults_provider_type_to_iyzico(tmp_path):
    config_path = tmp_path / "paydrift.yaml"
    config_path.write_text(VALID_CONFIG, encoding="utf-8")

    assert load_config(config_path).provider.type == "iyzico"


def test_load_config_accepts_stripe_provider_with_explicit_mode(tmp_path):
    config_path = tmp_path / "stripe.yaml"
    config_path.write_text(STRIPE_CONFIG, encoding="utf-8")

    config = load_config(config_path)

    assert isinstance(config.provider, StripeProviderConfig)
    assert config.provider.mode == "test"
    assert config.provider.api_key_env == "STRIPE_RESTRICTED_KEY"


def test_load_config_requires_stripe_mode(tmp_path):
    config_path = tmp_path / "stripe.yaml"
    config_path.write_text(STRIPE_CONFIG.replace("  mode: test\n", ""), encoding="utf-8")

    with pytest.raises(ConfigurationError, match="mode"):
        load_config(config_path)


def test_load_config_rejects_iyzico_keys_under_stripe(tmp_path):
    config_path = tmp_path / "stripe.yaml"
    config_path.write_text(
        STRIPE_CONFIG.replace("  mode: test\n", "  mode: test\n  secret_key_env: OTHER\n"),
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match="secret_key_env"):
        load_config(config_path)


def test_load_config_rejects_unknown_provider_type(tmp_path):
    config_path = tmp_path / "paypal.yaml"
    config_path.write_text(STRIPE_CONFIG.replace("type: stripe", "type: paypal"), encoding="utf-8")

    with pytest.raises(ConfigurationError, match="provider.type"):
        load_config(config_path)
