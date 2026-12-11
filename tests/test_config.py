from __future__ import annotations

import textwrap

import pytest

from paydrift.config import ConfigurationError, StripeProviderConfig, load_config
from paydrift.money import Money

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


def _write(tmp_path, text: str):
    path = tmp_path / "config.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_load_config_reads_plan_column_drift_overrides_and_plans(tmp_path):
    text = STRIPE_CONFIG.replace(
        "  mode: test\n", "  mode: test\n  include_refunds: true\n"
    ) + textwrap.dedent(
        """\
            drift:
              billing_statuses: [active]
              local_active_statuses: [active, grace]
            plans:
              price_pro:
                local: pro
                monthly_price: "19.90"
                currency: usd
              price_jpy:
                monthly_price: 500
                currency: JPY
            """
    )
    text = text.replace("    status: state\n", "    status: state\n    plan: plan_name\n", 1)

    config = load_config(_write(tmp_path, text))

    assert config.provider.include_refunds is True
    assert config.database.plan_column == "plan_name"
    assert config.drift.billing_statuses == ("active",)
    assert config.drift.entitled_statuses is None
    assert config.drift.local_active_statuses == ("active", "grace")
    assert config.plan_map == {"price_pro": "pro"}
    assert config.plan_prices == {
        "price_pro": Money(1990, "USD"),
        "price_jpy": Money(500, "JPY"),
    }


def test_load_config_keeps_defaults_without_drift_or_plans(tmp_path):
    config = load_config(_write(tmp_path, STRIPE_CONFIG))
    assert config.provider.include_refunds is False
    assert config.database.plan_column is None
    assert config.drift.billing_statuses is None
    assert config.plan_map is None
    assert config.plan_prices is None


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ("plans:\n  price_pro:\n    monthly_price: '19.90'\n", "currency"),
        ("plans:\n  price_pro:\n    currency: USD\n", "monthly_price"),
        ("plans:\n  price_pro:\n    monthly_price: '19.999'\n    currency: USD\n", "decimal"),
        ("plans:\n  price_pro:\n    monthly_price: '1'\n    currency: DOLLARS\n", "currency"),
        ("drift:\n  billing_statuses: active\n", "billing_statuses"),
        ("drift:\n  surprise: [x]\n", "surprise"),
    ],
)
def test_load_config_rejects_bad_drift_and_plan_sections(tmp_path, extra, message):
    with pytest.raises(ConfigurationError, match=message):
        load_config(_write(tmp_path, STRIPE_CONFIG + extra))


def test_load_config_requires_include_refunds_to_be_a_boolean(tmp_path):
    text = STRIPE_CONFIG.replace("  mode: test\n", "  mode: test\n  include_refunds: yes please\n")
    with pytest.raises(ConfigurationError, match="include_refunds"):
        load_config(_write(tmp_path, text))


ALERTS = textwrap.dedent(
    """\
    alerts:
      min_severity: medium
      channels:
        - type: slack
          webhook_url_env: PAYDRIFT_SLACK_WEBHOOK
        - type: ntfy
          topic_url_env: PAYDRIFT_NTFY_URL
        - type: telegram
          bot_token_env: PAYDRIFT_TELEGRAM_TOKEN
          chat_id_env: PAYDRIFT_TELEGRAM_CHAT
        - type: email
          smtp_host: smtp.example.invalid
          from: paydrift@example.invalid
          to: ops@example.invalid
          username_env: PAYDRIFT_SMTP_USER
          password_env: PAYDRIFT_SMTP_PASSWORD
    """
)


def test_load_config_reads_alert_channels_with_env_names_only(tmp_path):
    config = load_config(_write(tmp_path, STRIPE_CONFIG + ALERTS))

    assert config.alerts.min_severity == "medium"
    slack, ntfy, telegram, email = config.alerts.channels
    assert slack.env == {"webhook_url": "PAYDRIFT_SLACK_WEBHOOK"}
    assert ntfy.env == {"topic_url": "PAYDRIFT_NTFY_URL"}
    assert telegram.env == {
        "bot_token": "PAYDRIFT_TELEGRAM_TOKEN",
        "chat_id": "PAYDRIFT_TELEGRAM_CHAT",
    }
    assert email.options["to"] == ("ops@example.invalid",)
    assert email.options["smtp_port"] == 587
    assert email.options["starttls"] is True
    assert email.env == {"username": "PAYDRIFT_SMTP_USER", "password": "PAYDRIFT_SMTP_PASSWORD"}


@pytest.mark.parametrize(
    ("alerts", "message"),
    [
        ("alerts:\n  channels: []\n", "non-empty list"),
        ("alerts:\n  min_severity: urgent\n  channels: [{type: slack, webhook_url_env: X}]\n",
         "min_severity"),
        ("alerts:\n  channels: [{type: pager, webhook_url_env: X}]\n", "type must be one of"),
        ("alerts:\n  channels: [{type: slack}]\n", "webhook_url_env"),
        ("alerts:\n  channels: [{type: slack, webhook_url_env: 'https://hooks.slack.com/x'}]\n",
         "environment-variable name"),
        ("alerts:\n  channels: [{type: slack, webhook_url: 'https://hooks.slack.com/x'}]\n",
         "webhook_url"),
        ("alerts:\n  channels: [{type: email, smtp_host: h, from: a@b.c, to: 'x y'}]\n",
         "email address"),
        ("alerts:\n  channels: [{type: email, smtp_host: h, from: a@b.c, to: c@d.e, "
         "username_env: U}]\n", "both username_env and password_env"),
    ],
)  # fmt: skip
def test_load_config_rejects_bad_alert_sections(tmp_path, alerts, message):
    with pytest.raises(ConfigurationError, match=message):
        load_config(_write(tmp_path, STRIPE_CONFIG + alerts))
