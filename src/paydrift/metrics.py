"""Write audit results as a Prometheus textfile-collector file.

Point node_exporter's ``--collector.textfile.directory`` at the folder and
alert on ``paydrift_findings`` or ``paydrift_monthly_money_at_risk``. The file
is written to a temporary name and renamed, so a scrape never sees half of it.
"""

from __future__ import annotations

import os
import tempfile
import time
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any

from paydrift.money import exponent
from paydrift.reconcile import DRIFT_CHECKS

_SEVERITIES = ("high", "medium", "low")


def _label(value: object) -> str:
    text = str(value)
    return text.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def render_metrics(
    report: Mapping[str, Any] | None,
    *,
    success: bool,
    now: float | None = None,
) -> str:
    """Render metrics for one run. ``report`` is ``None`` when the run failed."""
    timestamp = time.time() if now is None else now
    lines = [
        "# HELP paydrift_last_run_timestamp_seconds When the last PayDrift audit finished.",
        "# TYPE paydrift_last_run_timestamp_seconds gauge",
        f"paydrift_last_run_timestamp_seconds {timestamp:.0f}",
        "# HELP paydrift_last_run_success 1 if the last audit ran to the end, 0 if it failed.",
        "# TYPE paydrift_last_run_success gauge",
        f"paydrift_last_run_success {1 if success else 0}",
    ]
    if report is None:
        return "\n".join(lines) + "\n"

    provider = report["provider"]["type"]
    lines += [
        "# HELP paydrift_subscriptions Subscriptions read in the last audit, per side.",
        "# TYPE paydrift_subscriptions gauge",
        f'paydrift_subscriptions{{provider="{_label(provider)}",side="provider"}} '
        f"{report['provider_count']}",
        f'paydrift_subscriptions{{provider="{_label(provider)}",side="local"}} '
        f"{report['local_count']}",
        "# HELP paydrift_findings Findings in the last audit, per code and severity.",
        "# TYPE paydrift_findings gauge",
    ]
    counts: dict[tuple[str, str], int] = {}
    for finding in report["findings"]:
        key = (finding["code"], finding["severity"])
        counts[key] = counts.get(key, 0) + 1
    # Emit zeros for the seven drift checks so alert rules see a series even when clean.
    for code in DRIFT_CHECKS:
        for severity in _SEVERITIES:
            counts.setdefault((code, severity), 0)
    for (code, severity), count in sorted(counts.items()):
        lines.append(
            f'paydrift_findings{{provider="{_label(provider)}",code="{_label(code)}",'
            f'severity="{_label(severity)}"}} {count}'
        )
    lines += [
        "# HELP paydrift_monthly_money_at_risk Monthly list price at risk, in major units.",
        "# TYPE paydrift_monthly_money_at_risk gauge",
    ]
    for amount in report["monthly_money_at_risk"]:
        value = Decimal(amount["amount_minor"]).scaleb(-exponent(amount["currency"]))
        lines.append(
            f'paydrift_monthly_money_at_risk{{provider="{_label(provider)}",'
            f'currency="{_label(amount["currency"])}"}} {value}'
        )
    return "\n".join(lines) + "\n"


def write_metrics(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` atomically."""
    directory = path.parent if str(path.parent) else Path(".")
    descriptor, temporary = tempfile.mkstemp(prefix=".paydrift-", suffix=".prom", dir=directory)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
