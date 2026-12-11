"""Send a short drift summary to Slack, Discord, ntfy, Telegram or email.

Alerts carry finding codes, subscription references, severities and amounts,
never customer details. Secrets come from environment variables named in the
YAML file. Nothing is sent unless the audit runs with ``--send-alerts``, and
error messages never repeat a webhook URL or token.
"""

from __future__ import annotations

import os
import smtplib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any
from urllib.parse import urlsplit

import httpx

from paydrift.config import SEVERITY_LEVELS, AlertChannel, AlertsConfig
from paydrift.money import Money, totals

TELEGRAM_API = "https://api.telegram.org"
MAX_LISTED = 10
_LIMITS = {"discord": 2000, "telegram": 4096}


class AlertError(RuntimeError):
    """An alert could not be delivered. The message never contains a secret."""


@dataclass(frozen=True, slots=True)
class AlertOutcome:
    channel: str
    delivered: bool
    detail: str


def alerting_findings(report: Mapping[str, Any], min_severity: str) -> list[Mapping[str, Any]]:
    """Return the findings at or above ``min_severity``, in report order."""
    floor = SEVERITY_LEVELS.index(min_severity)
    return [
        finding
        for finding in report["findings"]
        if SEVERITY_LEVELS.index(finding["severity"]) >= floor
    ]


def build_message(report: Mapping[str, Any], findings: list[Mapping[str, Any]]) -> tuple[str, str]:
    """Return a one-line title and a plain-text body for the alert."""
    count = len(findings)
    noun = "finding" if count == 1 else "findings"
    provider = report["provider"]
    where = provider.get("mode") or provider.get("environment")
    title = f"PayDrift: {count} subscription {noun} need review ({provider['type']}, {where})"
    lines = [title]
    risk = _money_summary(findings)
    if risk:
        lines.append(f"Money at risk: {risk} per month")
    lines.append("")
    for finding in findings[:MAX_LISTED]:
        line = f"- [{finding['severity']}] {finding['code']}: {finding['reference']}"
        if finding.get("money_at_risk"):
            line += f" ({finding['money_at_risk']['display']}/month)"
        lines.append(line)
    if count > MAX_LISTED:
        lines.append(f"...and {count - MAX_LISTED} more.")
    lines.extend(["", "Nothing was changed. Run `paydrift audit` for explanations and fixes."])
    return title, "\n".join(lines)


def _money_summary(findings: list[Mapping[str, Any]]) -> str:
    amounts = [
        Money(finding["money_at_risk"]["amount_minor"], finding["money_at_risk"]["currency"])
        for finding in findings
        if finding.get("money_at_risk")
    ]
    return ", ".join(amount.display() for amount in totals(amounts))


def _secret(channel: AlertChannel, role: str, environ: Mapping[str, str]) -> str:
    name = channel.env[role]
    value = environ.get(name, "").strip()
    if not value:
        raise AlertError(f"environment variable {name} is not set")
    return value


def _https_url(value: str, what: str) -> str:
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname:
        raise AlertError(f"{what} must be an https:// URL")
    return value


def _post(client: Callable[[], httpx.Client], url: str, **kwargs: Any) -> None:
    try:
        response = client().post(url, **kwargs)
    except httpx.HTTPError:
        raise AlertError("request failed; network details were omitted") from None
    if response.status_code >= 400:
        raise AlertError(f"the service answered HTTP {response.status_code}")


def _clip(text: str, channel_type: str) -> str:
    limit = _LIMITS.get(channel_type)
    if limit is None or len(text) <= limit:
        return text
    return text[: limit - 2] + "\n…"


def _deliver(
    channel: AlertChannel,
    title: str,
    body: str,
    severity: str,
    environ: Mapping[str, str],
    client: Callable[[], httpx.Client],
    smtp_factory: Callable[..., smtplib.SMTP],
) -> None:
    text = _clip(body, channel.type)
    if channel.type == "slack":
        url = _https_url(_secret(channel, "webhook_url", environ), "the Slack webhook")
        _post(client, url, json={"text": text})
    elif channel.type == "discord":
        url = _https_url(_secret(channel, "webhook_url", environ), "the Discord webhook")
        _post(client, url, json={"content": text, "allowed_mentions": {"parse": []}})
    elif channel.type == "ntfy":
        url = _https_url(_secret(channel, "topic_url", environ), "the ntfy topic URL")
        headers = {
            "Title": title.encode("ascii", "replace").decode(),
            "Priority": "high" if severity == "high" else "default",
            "Tags": "warning",
        }
        if "token" in channel.env:
            headers["Authorization"] = f"Bearer {_secret(channel, 'token', environ)}"
        _post(client, url, content=text.encode(), headers=headers)
    elif channel.type == "telegram":
        token = _secret(channel, "bot_token", environ)
        chat_id = _secret(channel, "chat_id", environ)
        _post(
            client,
            f"{TELEGRAM_API}/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
        )
    elif channel.type == "email":
        _send_email(channel, title, text, environ, smtp_factory)
    else:  # pragma: no cover - the config loader rejects other types
        raise AlertError(f"unknown channel type {channel.type}")


def _send_email(
    channel: AlertChannel,
    title: str,
    text: str,
    environ: Mapping[str, str],
    smtp_factory: Callable[..., smtplib.SMTP],
) -> None:
    message = EmailMessage()
    message["Subject"] = title
    message["From"] = str(channel.options["from"])
    message["To"] = ", ".join(channel.options["to"])  # type: ignore[arg-type]
    message.set_content(text)
    username = _secret(channel, "username", environ) if "username" in channel.env else None
    password = _secret(channel, "password", environ) if "password" in channel.env else None
    try:
        with smtp_factory(
            str(channel.options["smtp_host"]), int(channel.options["smtp_port"]), timeout=20
        ) as smtp:
            if channel.options["starttls"]:
                smtp.starttls()
            if username is not None and password is not None:
                smtp.login(username, password)
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException):
        raise AlertError("the SMTP server refused or could not be reached") from None


def _highest(findings: list[Mapping[str, Any]]) -> str:
    return max((finding["severity"] for finding in findings), key=SEVERITY_LEVELS.index)


def send_alerts(
    report: Mapping[str, Any],
    config: AlertsConfig,
    *,
    environ: Mapping[str, str] | None = None,
    client: httpx.Client | None = None,
    smtp_factory: Callable[..., smtplib.SMTP] = smtplib.SMTP,
    dry_run: bool = False,
) -> list[AlertOutcome]:
    """Send one alert per configured channel when findings reach the threshold.

    Returns one outcome per channel; an empty list means nothing reached the
    threshold. With ``dry_run`` nothing is sent and each outcome says whether
    the channel's environment variables are set.
    """
    findings = alerting_findings(report, config.min_severity)
    if not findings or not config.channels:
        return []
    environ = os.environ if environ is None else environ
    title, body = build_message(report, findings)
    severity = _highest(findings)
    outcomes: list[AlertOutcome] = []

    if dry_run:
        for channel in config.channels:
            missing = sorted(name for name in channel.env.values() if not environ.get(name))
            detail = "would send" if not missing else "would fail: not set: " + ", ".join(missing)
            outcomes.append(AlertOutcome(channel.type, False, detail))
        return outcomes

    opened: list[httpx.Client] = []

    def http() -> httpx.Client:
        # Opened on first use, so a run that only fails on missing variables sends nothing.
        if client is not None:
            return client
        if not opened:
            opened.append(httpx.Client(timeout=20.0, follow_redirects=False))
        return opened[0]

    try:
        for channel in config.channels:
            try:
                _deliver(channel, title, body, severity, environ, http, smtp_factory)
            except AlertError as error:
                outcomes.append(AlertOutcome(channel.type, False, str(error)))
            else:
                outcomes.append(AlertOutcome(channel.type, True, "sent"))
    finally:
        for owned in opened:
            owned.close()
    return outcomes
