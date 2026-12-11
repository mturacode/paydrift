# PayDrift JSON report (schema version 1)

`paydrift audit --format json` prints this object, and `--json-out FILE` writes the same object to a file. Fields are only added within a schema version; a removal or change of meaning bumps `schema_version`.

```json
{
  "schema_version": 1,
  "tool": {"name": "paydrift", "version": "0.1.0"},
  "generated_at": "2026-12-11T12:00:00Z",
  "source": "live",
  "provider": {"type": "stripe", "mode": "live"},
  "drift_checks": ["canceled_but_billing", "refunded_but_active", "..."],
  "provider_count": 1204,
  "local_count": 1199,
  "finding_count": 3,
  "clean": false,
  "counts_by_code": {"canceled_but_billing": 1, "missing_in_local": 2},
  "counts_by_severity": {"high": 3, "medium": 0, "low": 0},
  "monthly_money_at_risk": [
    {"amount_minor": 5700, "currency": "USD", "display": "USD 57.00", "period": "month"}
  ],
  "findings": [
    {
      "code": "canceled_but_billing",
      "reference": "sub_1Q...",
      "severity": "high",
      "provider_status": "active",
      "local_status": "canceled",
      "explanation": "Stripe is still charging, but the app shows no access.",
      "suggested_fix": "Decide which side is right. ...",
      "money_at_risk": {"amount_minor": 1900, "currency": "USD", "display": "USD 19.00", "period": "month"},
      "details": {}
    }
  ]
}
```

## Top level

| Field | Type | Notes |
|---|---|---|
| `schema_version` | integer | `1` for this layout. |
| `tool` | object | `name` and `version` of the PayDrift build that wrote the report. |
| `generated_at` | string | UTC time, ISO 8601 with `Z`. |
| `source` | string | `live` (provider API and PostgreSQL), `fixture` (offline files) or `mixed` (a provider export compared with PostgreSQL). |
| `provider` | object | `type` (`stripe` or `iyzico`) plus `mode` (Stripe) or `environment` (iyzico). |
| `drift_checks` | array of strings | The seven drift checks this version runs. |
| `provider_count`, `local_count` | integer | Rows read from each side. |
| `finding_count` | integer | Length of `findings`. |
| `clean` | boolean | `true` when there are no findings. The CLI then exits `0`, otherwise `1`. |
| `counts_by_code` | object | Finding count per code; codes with no findings are left out. |
| `counts_by_severity` | object | Always has `high`, `medium` and `low`. |
| `monthly_money_at_risk` | array | One entry per currency, sorted by currency code. Empty when no finding has a known amount. |
| `findings` | array | Sorted by severity (high first), then amount (largest first), then reference and code. |

## Finding

| Field | Type | Notes |
|---|---|---|
| `code` | string | One of the seven drift checks, or `status_mismatch`, `unmapped_provider_status`, `duplicate_provider_reference`, `duplicate_local_reference`. |
| `reference` | string | The provider subscription id. |
| `severity` | string | `high`, `medium` or `low`. |
| `provider_status`, `local_status` | string or null | `null` when that side has no row. |
| `explanation` | string | One sentence for a person. |
| `suggested_fix` | string | A suggestion only. PayDrift never runs it. |
| `money_at_risk` | object or null | Monthly list price in minor units; `null` when unknown or not a money finding. |
| `details` | object of strings | Extra facts, for example `provider_plan`, `expected_local_plan`, `local_plan`, or `money_at_risk: "unknown: no price for this plan"`. |

## Money

`amount_minor` is an integer in the currency's minor unit (2 decimals for most currencies, 0 for JPY and other zero-decimal currencies, 3 for KWD and similar). `period` is always `month`: yearly, weekly and daily prices are converted to an average month and rounded half up. Amounts are list prices before discounts, tax and proration.
