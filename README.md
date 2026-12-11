# PayDrift

**See where subscription state drifted. Don’t let a reconciliation script “fix” it.**

PayDrift is a read-only CLI that compares subscription records from **Stripe** or **iyzico** with explicitly mapped rows in PostgreSQL. It produces a compact audit report and suggestions for human review; it never changes either system. It refuses Stripe secret keys and database roles that can write, and expects a Stripe restricted key with read-only Subscriptions access.

> Early alpha. Run first against synthetic data, a Stripe test-mode account or an iyzico sandbox account. Review the status mapping and database columns before connecting production systems.

## What it checks

Seven drift checks, each with a severity, the money it puts at risk each month (when a price is known) and a suggested fix that PayDrift never runs:

| Check | Severity | What it means |
|---|---|---|
| `canceled_but_billing` | high | The provider still charges, but the app shows no access. |
| `refunded_but_active` | high | The latest payment was refunded, but the app still grants access (Stripe, opt-in). |
| `unpaid_but_active` | high | The provider no longer charges (unpaid, canceled, paused), but the app still grants access. |
| `missing_in_local` | high if billing, else low | The provider has a subscription the app has no row for. |
| `missing_in_provider` | medium if active locally, else low | The app has a row the provider does not know. |
| `plan_mismatch` | medium | The provider plan and the app's plan disagree (when a plan column is mapped). |
| `customer_reference_mismatch` | medium | Both sides point at different customers (when a customer column is mapped). |

It also reports integrity problems: statuses missing from `status_map`, duplicate references on either side, and status differences that none of the checks above cover.

The report contains subscription references, statuses, plan ids and list prices only. The adapters discard everything else: payment methods, card details, customer emails and names from Stripe, and email addresses, phone numbers and payment attempts from iyzico.

## Quick start: entirely offline

Requires Python 3.11+.

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"

paydrift audit \
  --config examples/paydrift.example.yaml \
  --provider-json examples/iyzico-subscriptions.json \
  --local-json examples/local-subscriptions.json \
  --format text
```

The same offline check for Stripe:

```bash
paydrift audit \
  --config examples/paydrift.stripe.example.yaml \
  --provider-json examples/stripe-subscriptions.json \
  --local-json examples/local-stripe-subscriptions.json
```

The checked-in examples are synthetic and require no credentials or database. The iyzico sample has four findings and the Stripe sample shows all seven checks, so these commands exit with code `1`.

| Exit code | Meaning |
|---|---|
| `0` | No findings at or above `--fail-on` (default `low`, so any finding counts). |
| `1` | Drift found. |
| `2` | Configuration, input, privilege or database error. |
| `3` | The audit ran, but at least one alert could not be delivered. |

`--fail-on high` is useful in CI or cron when only money findings should fail the job.

To feed the report to another tool, choose `--format json`, or keep the text output and add `--json-out report.json`. The JSON layout is versioned and described in [docs/report-schema.md](docs/report-schema.md).

Example output (Stripe sample, shortened):

```text
PayDrift audit (stripe, test, fixture)
Provider subscriptions: 7
Local subscriptions:    7
Findings:               7
Monthly money at risk:  USD 56.00

Review items (nothing was changed; fixes are suggestions only):
- [high] canceled_but_billing: sub_canceled_but_billing (USD 19.00/month)
  Provider: active | Local: canceled
  Stripe is still charging, but the app shows no access.
  Suggested fix: Decide which side is right. If the customer cancelled, cancel in the Stripe
  Dashboard, or `stripe subscriptions cancel sub_canceled_but_billing`, then consider a refund.
  Otherwise restore access in the app.
- [medium] plan_mismatch: sub_plan_mismatch
  Provider: active | Local: active
  The provider plan and the app's plan disagree.
  Details: expected_local_plan=team, local_plan=pro, provider_plan=price_team_yearly
  Suggested fix: Check which plan the customer chose; update the app row or change the plan in Stripe.
```

## Demo with a real database

[`demo/`](demo/README.md) starts PostgreSQL 16 with seeded drift and a `SELECT`-only role, then runs PayDrift against it in Docker. No Stripe account is needed: the provider side comes from the Stripe example export.

```bash
PAYDRIFT_UID=$(id -u) PAYDRIFT_GID=$(id -g) \
  docker compose -f demo/docker-compose.yml up --build --exit-code-from paydrift
```

It writes `report.html`, `report.json` and `paydrift.prom` to `demo/out/` and exits with code `1`.

## Connect read-only sources

Copy `examples/paydrift.stripe.example.yaml` (Stripe) or `examples/paydrift.example.yaml` (iyzico) and edit its explicit schema mapping. The only secret references in YAML are environment-variable names.

### Stripe

```yaml
provider:
  type: stripe
  mode: test                    # choose live only deliberately
  api_key_env: STRIPE_RESTRICTED_KEY
```

PayDrift only accepts a Stripe **restricted key** (`rk_test_...` or `rk_live_...`) whose prefix matches `provider.mode`. It refuses secret keys (`sk_...`), because they can write. In the Stripe Dashboard, create a restricted key under Developers → API keys, give it **Read** access to **Subscriptions** and leave every other permission at **None**. Stripe has no API that reports a restricted key's permissions, so this last part is on you. The adapter lists `GET /v1/subscriptions?status=all` page by page, pins `Stripe-Version: 2024-06-20`, and keeps only `id`, `status`, the customer id and each item's price id, amount, currency and interval. With `include_refunds: true` it also expands `latest_invoice.charge` to read the charge's `refunded` flag; give the key **Read** access to **Invoices** and **Charges** too for that. Stripe leaves subscriptions attached to a test clock out of this list, so PayDrift does not see them; scoped audits for test clocks are planned.

### iyzico

`provider.type` defaults to `iyzico`, so existing configs keep working:

```yaml
provider:
  environment: sandbox          # choose production only deliberately
  api_key_env: IYZICO_API_KEY
  secret_key_env: IYZICO_SECRET_KEY

database:
  dsn_env: PAYDRIFT_DATABASE_URL
  schema: public
  table: subscriptions
  columns:
    reference: iyzico_subscription_reference
    status: status
    customer_reference: iyzico_customer_reference

status_map:
  ACTIVE: active
  PENDING: pending
  UNPAID: past_due
  UPGRADED: upgraded
  CANCELED: canceled
  EXPIRED: expired
```

Set the environment variables in your shell, then run:

```bash
paydrift audit --config ./paydrift.yaml
```

To try your real database before you create a provider key, give only the provider side as a file: `paydrift audit --config ./paydrift.yaml --provider-json export.json`. PayDrift then reads PostgreSQL as usual, with the same privilege check, and marks the report's `source` as `mixed`. `--local-json` always needs `--provider-json` next to it.

For iyzico, PayDrift uses the official production or sandbox host selected by `provider.environment`. The Iyzico adapter signs paginated `GET /v2/subscription/subscriptions` requests.

### PostgreSQL

Map `columns.reference` and `columns.status`; `columns.customer_reference` and `columns.plan` are optional and turn on the customer and plan checks.

The PostgreSQL adapter selects only the configured columns in a transaction explicitly marked `READ ONLY`; identifiers are validated and quoted before the query is built.

Before it reads anything, PayDrift checks the connected role's own privileges and stops with exit code `2` if the role is a superuser, or can `INSERT`, `UPDATE`, `DELETE` or `TRUNCATE` the mapped table or any other table in the mapped schema (foreign tables included). Column-level `INSERT` or `UPDATE` grants count as write access too. A role that passes looks like this:

```sql
CREATE ROLE paydrift_reader LOGIN PASSWORD '...';
GRANT USAGE ON SCHEMA public TO paydrift_reader;
GRANT SELECT ON public.subscriptions TO paydrift_reader;
```

The iyzico integration follows iyzico’s [subscription search documentation](https://docs.iyzico.com/en/products/subscription/subscription-implementation/subscription-transactions) and [HMACSHA256 authentication guide](https://docs.iyzico.com/en/getting-started/preliminaries/authentication/hmacsha256-auth). The provider list and database read happen sequentially, so the two sides are not a globally atomic snapshot; treat near-real-time changes as a possible source of transient drift.

## Money at risk

Every money finding carries a monthly figure in the currency's minor unit (cents, kuruş), so totals are exact. Stripe prices come from the subscription items: yearly, weekly and daily prices are converted to an average month and multiplied by quantity. Metered or tiered prices have no flat amount, so those findings say the amount is unknown instead of guessing. These are list prices before discounts, tax and proration; read them as an estimate of exposure.

iyzico's list response has no price, so give one per pricing plan:

```yaml
plans:
  plan-pro-monthly:            # provider plan id (Stripe price id or iyzico plan reference)
    local: pro                 # optional: the plan name your app stores, for plan_mismatch
    monthly_price: "199.90"    # optional, with currency: used when the provider gives no price
    currency: TRY
```

## What statuses mean

PayDrift ships defaults for which provider statuses still charge the customer and which still entitle them to access:

| Provider | Still charging | Entitled to access |
|---|---|---|
| Stripe | `active`, `past_due` | `active`, `trialing`, `past_due` |
| iyzico | `ACTIVE` | `ACTIVE` |

A local row counts as active when its status is what `status_map` maps an entitled provider status to. If your app has a grace period or extra local states, override any of the three lists:

```yaml
drift:
  billing_statuses: [active]
  entitled_statuses: [active, trialing, past_due]
  local_active_statuses: [active, trialing, past_due, grace]
```

## Outputs: HTML, metrics and alerts

```bash
paydrift audit --config paydrift.yaml \
  --html-out report.html \
  --metrics-out /var/lib/node_exporter/textfile/paydrift.prom \
  --send-alerts
```

- `--html-out` writes one self-contained page: no scripts, nothing loaded from the network, every value escaped.
- `--metrics-out` writes a Prometheus textfile-collector file atomically: `paydrift_last_run_success`, `paydrift_last_run_timestamp_seconds`, `paydrift_subscriptions`, `paydrift_findings{code,severity}` and `paydrift_monthly_money_at_risk{currency}`. A failed run still writes `paydrift_last_run_success 0`, so you can alert on a stalled audit too.
- `--send-alerts` sends one short message per channel when findings reach `alerts.min_severity`. `--dry-run-alerts` shows what would be sent and which environment variables are missing, and sends nothing.

Alerts carry finding codes, subscription references and amounts, never customer details. Webhook URLs and tokens are secrets, so YAML holds only the names of the environment variables that contain them, and error messages never repeat them:

```yaml
alerts:
  min_severity: high            # high, medium or low
  channels:
    - type: slack
      webhook_url_env: PAYDRIFT_SLACK_WEBHOOK
    - type: discord
      webhook_url_env: PAYDRIFT_DISCORD_WEBHOOK
    - type: ntfy
      topic_url_env: PAYDRIFT_NTFY_URL       # e.g. https://ntfy.sh/your-topic
      token_env: PAYDRIFT_NTFY_TOKEN         # optional
    - type: telegram
      bot_token_env: PAYDRIFT_TELEGRAM_TOKEN
      chat_id_env: PAYDRIFT_TELEGRAM_CHAT
    - type: email
      smtp_host: smtp.example.com
      smtp_port: 587                         # default 587, STARTTLS on by default
      from: paydrift@example.com
      to: [ops@example.com]
      username_env: PAYDRIFT_SMTP_USER       # optional, together with password_env
      password_env: PAYDRIFT_SMTP_PASSWORD
```

Webhook and topic URLs must use `https://`, and redirects are not followed.

## Docker

```bash
docker build -t paydrift .
docker run --rm \
  -v "$PWD/paydrift.yaml:/config/paydrift.yaml:ro" \
  -v paydrift-data:/data \
  -e STRIPE_RESTRICTED_KEY -e PAYDRIFT_DATABASE_URL -e PAYDRIFT_SLACK_WEBHOOK \
  -e PAYDRIFT_INTERVAL_SECONDS=3600 \
  paydrift audit --config /config/paydrift.yaml \
    --html-out /data/report.html --metrics-out /data/paydrift.prom --send-alerts
```

The image runs as an unprivileged user (uid 10001) with `/data` as its working directory. Without `PAYDRIFT_INTERVAL_SECONDS` it runs once and exits with the audit's code. With an interval of 60 seconds or more it audits on that schedule, logs each run's result and keeps going until it is stopped. The synthetic examples are inside the image at `/opt/paydrift/examples`.

## Signed run records

Each audit can append a signed, hash-chained record to a JSON Lines file, so you can later show which audit ran when and what it found:

```bash
paydrift keygen --private-key paydrift.key --public-key paydrift.pub
paydrift audit --config paydrift.yaml --json-out report.json \
  --record-file runs.jsonl --signing-key paydrift.key
paydrift verify --record-file runs.jsonl --public-key paydrift.pub --report report.json
```

A record holds the SHA-256 of the canonical JSON report, a short summary, the hash of the previous record and an Ed25519 signature. `verify` exits `0` when every record checks out, `1` when something was edited, removed or re-signed, and `2` when a file cannot be read. Records cut from the end of the file cannot be seen from the file alone, so keep the last hash `verify` prints somewhere else if that matters. The private key is written with mode `0600`; keep it out of the repository.

## Safety boundaries

- No `INSERT`, `UPDATE`, `DELETE`, or repair command exists.
- PayDrift refuses a Stripe secret or publishable key and a database role with write privileges in the mapped schema. For a Stripe restricted key it checks the key type and mode only; keeping that key to read-only Subscriptions access is up to you.
- Provider access is list-only (`GET`) against official API hosts; the clients do not follow redirects.
- No credentials belong in YAML, command-line arguments, fixtures, or reports. Set them in the named environment variables.
- Production mode is never inferred: it must be named explicitly in YAML (`mode: live` for Stripe, `environment: production` for iyzico).
- Ambiguous duplicate references are reported and not pairwise-matched.
- A suggested fix is an invitation to inspect the source data. PayDrift never runs it, and has no code path that could.

PayDrift is an audit aid, not a billing, entitlement, or accounting system. It does not decide which source is authoritative, infer cancellation policy, or guarantee that all upstream records are visible to the API key.

## Development

```bash
.venv/bin/pytest
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

## License

MIT. See [LICENSE](LICENSE).
