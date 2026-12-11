from __future__ import annotations

import json
from dataclasses import dataclass, field

import pytest

from paydrift.alerts import alerting_findings, build_message, send_alerts
from paydrift.config import AlertChannel, AlertsConfig

SECRET_URL = "https://hooks.example.invalid/services/T000/B000/s3cr3t"


def finding(code: str, reference: str, severity: str, amount: int | None = None) -> dict:
    money = (
        {"amount_minor": amount, "currency": "USD", "display": f"USD {amount / 100:.2f}"}
        if amount is not None
        else None
    )
    return {
        "code": code,
        "reference": reference,
        "severity": severity,
        "provider_status": "active",
        "local_status": "canceled",
        "explanation": "x",
        "suggested_fix": "y",
        "money_at_risk": money,
        "details": {},
    }


REPORT = {
    "provider": {"type": "stripe", "mode": "live"},
    "findings": [
        finding("canceled_but_billing", "sub_1", "high", 1900),
        finding("unpaid_but_active", "sub_2", "high", 900),
        finding("plan_mismatch", "sub_3", "medium"),
        finding("missing_in_provider", "sub_4", "low"),
    ],
}


@dataclass
class FakeResponse:
    status_code: int


@dataclass
class FakeClient:
    status_code: int = 200
    calls: list[tuple[str, dict]] = field(default_factory=list)

    def post(self, url: str, **kwargs) -> FakeResponse:
        self.calls.append((url, kwargs))
        return FakeResponse(self.status_code)


class FakeSMTP:
    instances: list[FakeSMTP] = []

    def __init__(self, host: str, port: int, timeout: int) -> None:
        self.host, self.port, self.timeout = host, port, timeout
        self.started_tls = False
        self.logged_in: tuple[str, str] | None = None
        self.sent: list = []
        FakeSMTP.instances.append(self)

    def __enter__(self) -> FakeSMTP:
        return self

    def __exit__(self, *_args) -> None:
        return None

    def starttls(self) -> None:
        self.started_tls = True

    def login(self, username: str, password: str) -> None:
        self.logged_in = (username, password)

    def send_message(self, message) -> None:
        self.sent.append(message)


def channel(kind: str, env: dict[str, str], **options) -> AlertChannel:
    return AlertChannel(type=kind, env=env, options=options)


def test_threshold_picks_findings_at_or_above_the_severity():
    assert [f["reference"] for f in alerting_findings(REPORT, "high")] == ["sub_1", "sub_2"]
    assert len(alerting_findings(REPORT, "medium")) == 3
    assert len(alerting_findings(REPORT, "low")) == 4


def test_message_lists_findings_and_money_without_customer_details():
    title, body = build_message(REPORT, alerting_findings(REPORT, "high"))
    assert title == "PayDrift: 2 subscription findings need review (stripe, live)"
    assert "Money at risk: USD 28.00 per month" in body
    assert "- [high] canceled_but_billing: sub_1 (USD 19.00/month)" in body
    assert "Nothing was changed" in body


def test_message_caps_the_list_and_says_how_many_more():
    many = {"provider": REPORT["provider"], "findings": [
        finding("unpaid_but_active", f"sub_{i}", "high") for i in range(13)
    ]}  # fmt: skip
    _, body = build_message(many, many["findings"])
    assert "...and 3 more." in body


def test_each_webhook_channel_gets_its_own_payload():
    client = FakeClient()
    config = AlertsConfig(
        min_severity="high",
        channels=(
            channel("slack", {"webhook_url": "SLACK_URL"}),
            channel("discord", {"webhook_url": "DISCORD_URL"}),
            channel("ntfy", {"topic_url": "NTFY_URL", "token": "NTFY_TOKEN"}),
            channel("telegram", {"bot_token": "TG_TOKEN", "chat_id": "TG_CHAT"}),
        ),
    )
    environ = {
        "SLACK_URL": SECRET_URL,
        "DISCORD_URL": "https://discord.example.invalid/api/webhooks/1/abc",
        "NTFY_URL": "https://ntfy.example.invalid/paydrift",
        "NTFY_TOKEN": "tk_abc",
        "TG_TOKEN": "123:ABC",
        "TG_CHAT": "-1001",
    }

    outcomes = send_alerts(REPORT, config, environ=environ, client=client)

    assert [(o.channel, o.delivered) for o in outcomes] == [
        ("slack", True),
        ("discord", True),
        ("ntfy", True),
        ("telegram", True),
    ]
    slack, discord, ntfy, telegram = client.calls
    assert slack[0] == SECRET_URL
    assert "sub_1" in slack[1]["json"]["text"]
    assert discord[1]["json"]["allowed_mentions"] == {"parse": []}
    assert ntfy[1]["headers"]["Priority"] == "high"
    assert ntfy[1]["headers"]["Authorization"] == "Bearer tk_abc"
    assert telegram[0] == "https://api.telegram.org/bot123:ABC/sendMessage"
    assert telegram[1]["json"]["chat_id"] == "-1001"


def test_failures_are_reported_per_channel_without_leaking_secrets():
    client = FakeClient(status_code=404)
    config = AlertsConfig(
        channels=(
            channel("slack", {"webhook_url": "SLACK_URL"}),
            channel("discord", {"webhook_url": "MISSING"}),
            channel("slack", {"webhook_url": "PLAIN_HTTP"}),
        )
    )
    environ = {"SLACK_URL": SECRET_URL, "PLAIN_HTTP": "http://hooks.example.invalid/x"}

    outcomes = send_alerts(REPORT, config, environ=environ, client=client)

    assert [o.delivered for o in outcomes] == [False, False, False]
    assert outcomes[0].detail == "the service answered HTTP 404"
    assert outcomes[1].detail == "environment variable MISSING is not set"
    assert "https://" in outcomes[2].detail
    assert all("s3cr3t" not in o.detail for o in outcomes)
    assert len(client.calls) == 1  # plain http is refused before any request


def test_email_uses_starttls_and_login_from_the_environment():
    FakeSMTP.instances.clear()
    config = AlertsConfig(
        channels=(
            channel(
                "email",
                {"username": "SMTP_USER", "password": "SMTP_PASS"},
                smtp_host="smtp.example.invalid",
                smtp_port=587,
                starttls=True,
                to=("ops@example.invalid",),
                **{"from": "paydrift@example.invalid"},
            ),
        )
    )

    outcomes = send_alerts(
        REPORT,
        config,
        environ={"SMTP_USER": "u", "SMTP_PASS": "p"},
        client=FakeClient(),
        smtp_factory=FakeSMTP,
    )

    assert outcomes[0].delivered
    smtp = FakeSMTP.instances[0]
    assert (smtp.host, smtp.port, smtp.started_tls, smtp.logged_in) == (
        "smtp.example.invalid",
        587,
        True,
        ("u", "p"),
    )
    message = smtp.sent[0]
    assert message["To"] == "ops@example.invalid"
    assert message["Subject"].startswith("PayDrift: 2 subscription findings")


def test_nothing_is_sent_below_the_threshold_or_in_a_dry_run():
    client = FakeClient()
    quiet = {"provider": REPORT["provider"], "findings": [finding("plan_mismatch", "s", "medium")]}
    config = AlertsConfig(channels=(channel("slack", {"webhook_url": "SLACK_URL"}),))
    assert send_alerts(quiet, config, environ={}, client=client) == []

    outcomes = send_alerts(REPORT, config, environ={}, client=client, dry_run=True)
    assert outcomes[0].detail == "would fail: not set: SLACK_URL"
    outcomes = send_alerts(
        REPORT, config, environ={"SLACK_URL": SECRET_URL}, client=client, dry_run=True
    )
    assert outcomes[0].detail == "would send"
    assert client.calls == []


def test_discord_text_is_clipped_to_its_limit():
    client = FakeClient()
    long_report = {"provider": REPORT["provider"], "findings": [
        finding("unpaid_but_active", "sub_" + "x" * 300, "high") for _ in range(10)
    ]}  # fmt: skip
    config = AlertsConfig(channels=(channel("discord", {"webhook_url": "D"}),))
    send_alerts(long_report, config, environ={"D": "https://d.example.invalid/x"}, client=client)
    assert len(client.calls[0][1]["json"]["content"]) <= 2000
    json.dumps(client.calls[0][1]["json"])  # still valid JSON


@pytest.mark.parametrize("kind", ["slack", "discord", "ntfy", "telegram", "email"])
def test_every_channel_type_is_known_to_the_sender(kind):
    from paydrift.config import _CHANNEL_SPECS

    assert kind in _CHANNEL_SPECS
