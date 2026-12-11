"""Render the JSON report as one self-contained HTML page.

The page has no scripts and loads nothing from the network: its
Content-Security-Policy allows inline styles only. Every value from the
report is HTML-escaped, so a subscription reference cannot inject markup.
"""

from __future__ import annotations

from collections.abc import Mapping
from html import escape
from typing import Any

_STYLE = """
:root { color-scheme: light dark; --bg: #fbfbfa; --fg: #1d1d1b; --muted: #6b6b66;
  --line: #e4e3df; --card: #ffffff; --high: #b42318; --medium: #b54708; --low: #475467; }
@media (prefers-color-scheme: dark) { :root { --bg: #161615; --fg: #ecebe8; --muted: #a3a29c;
  --line: #2e2d2a; --card: #1f1e1c; --high: #f97066; --medium: #fdb022; --low: #98a2b3; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg);
  font: 15px/1.5 ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width: 1040px; margin: 0 auto; padding: 32px 20px 48px; }
h1 { font-size: 22px; margin: 0 0 4px; }
.meta { color: var(--muted); margin: 0 0 24px; }
.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px;
  margin-bottom: 28px; }
.card { background: var(--card); border: 1px solid var(--line); border-radius: 10px;
  padding: 14px 16px; }
.card .label { color: var(--muted); font-size: 13px; }
.card .value { font-size: 22px; font-weight: 600; font-variant-numeric: tabular-nums; }
.clean { padding: 18px; border: 1px solid var(--line); border-radius: 10px;
  background: var(--card); }
table { width: 100%; border-collapse: collapse; background: var(--card);
  border: 1px solid var(--line); border-radius: 10px; overflow: hidden; }
th, td { text-align: left; vertical-align: top; padding: 10px 12px;
  border-bottom: 1px solid var(--line); }
th { font-size: 13px; color: var(--muted); font-weight: 500; }
tr:last-child td { border-bottom: 0; }
td.num { white-space: nowrap; font-variant-numeric: tabular-nums; }
code { font: 13px ui-monospace, SFMono-Regular, Menlo, monospace; word-break: break-all; }
.sev { font-weight: 600; text-transform: uppercase; font-size: 12px; letter-spacing: .03em; }
.sev-high { color: var(--high); }
.sev-medium { color: var(--medium); }
.sev-low { color: var(--low); }
.fix { color: var(--muted); margin-top: 4px; }
.details { color: var(--muted); font-size: 13px; margin-top: 4px; }
footer { color: var(--muted); font-size: 13px; margin-top: 20px; }
"""


def _e(value: object) -> str:
    return escape("" if value is None else str(value), quote=True)


def _card(label: str, value: str) -> str:
    return (
        f'<div class="card"><div class="label">{_e(label)}</div>'
        f'<div class="value">{_e(value)}</div></div>'
    )


def _finding_row(finding: Mapping[str, Any]) -> str:
    severity = finding["severity"]
    money = finding.get("money_at_risk")
    details = finding.get("details") or {}
    detail_html = (
        '<div class="details">'
        + _e(", ".join(f"{key}: {value}" for key, value in sorted(details.items())))
        + "</div>"
        if details
        else ""
    )
    return (
        "<tr>"
        f'<td><span class="sev sev-{_e(severity)}">{_e(severity)}</span></td>'
        f"<td><code>{_e(finding['code'])}</code></td>"
        f"<td><code>{_e(finding['reference'])}</code></td>"
        f"<td>{_e(finding['provider_status'] or '—')} / {_e(finding['local_status'] or '—')}</td>"
        f'<td class="num">{_e(money["display"] + "/mo") if money else "—"}</td>'
        f"<td>{_e(finding['explanation'])}{detail_html}"
        f'<div class="fix">Suggested fix: {_e(finding["suggested_fix"])}</div></td>'
        "</tr>"
    )


def render_html(report: Mapping[str, Any]) -> str:
    provider = report["provider"]
    where = provider.get("mode") or provider.get("environment")
    risk = ", ".join(item["display"] for item in report["monthly_money_at_risk"]) or "—"
    severity = report["counts_by_severity"]
    cards = "".join(
        [
            _card("Findings", str(report["finding_count"])),
            _card(
                "High / medium / low",
                f"{severity['high']} / {severity['medium']} / {severity['low']}",
            ),
            _card("Money at risk per month", risk),
            _card("Provider / local rows", f"{report['provider_count']} / {report['local_count']}"),
        ]
    )
    if report["clean"]:
        body = '<p class="clean">No drift found.</p>'
    else:
        rows = "".join(_finding_row(finding) for finding in report["findings"])
        body = (
            "<table><thead><tr><th>Severity</th><th>Check</th><th>Subscription</th>"
            "<th>Provider / local</th><th>Monthly</th><th>What it means</th></tr></thead>"
            f"<tbody>{rows}</tbody></table>"
        )
    title = f"PayDrift audit: {provider['type']} ({where})"
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'\">"
        '<meta name="robots" content="noindex">'
        f"<title>{_e(title)}</title><style>{_STYLE}</style></head><body><main>"
        f"<h1>{_e(title)}</h1>"
        f'<p class="meta">Generated {_e(report["generated_at"])} from {_e(report["source"])} data '
        f"by {_e(report['tool']['name'])} {_e(report['tool']['version'])}. "
        "Nothing was changed; suggested fixes are for a person to review.</p>"
        f'<section class="cards">{cards}</section>{body}'
        "<footer>Amounts are list prices per month before discounts, tax and proration.</footer>"
        "</main></body></html>\n"
    )
