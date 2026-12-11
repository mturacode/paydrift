# PayDrift

**See where subscription state drifted. Don’t let a reconciliation script “fix” it.**

PayDrift is a read-only CLI that compares subscription records from **Stripe** or **iyzico** with explicitly mapped rows in PostgreSQL. It produces a compact audit report and suggestions for human review; it never changes either system. It refuses Stripe secret keys and database roles that can write, and expects a Stripe restricted key with read-only Subscriptions access.

> Early alpha. Run first against synthetic data, a Stripe test-mode account or an iyzico sandbox account. Review the status mapping and database columns before connecting production systems.

## What it checks

- A provider subscription reference with no matching local row, or a local reference missing from the provider response.
- Provider and local statuses that differ after an explicit `status_map` translation.
- Provider statuses that have not been mapped, duplicate references, and (when configured) customer-reference mismatches.

The report contains subscription references and state only. The adapters discard everything else: Stripe prices, amounts, payment methods and customer details, and iyzico email addresses, phone numbers and payment attempts.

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

The checked-in examples are synthetic and require no credentials or database. Each sample intentionally contains four findings, so these commands exit with code `1` (drift found); a clean audit exits `0`, while configuration, I/O or privilege errors exit `2`.

To feed the report to another tool, choose `--format json`. Reports contain counts, finding codes, subscription references, statuses, and review recommendations; they do not include contact details.

Example output:

```text
PayDrift audit
Provider subscriptions: 4
Local subscriptions:    4
Findings:               4

Review items (no data was changed):
- customer_reference_mismatch: sub-customer-drift
  Provider: ACTIVE | Local: active
  Recommendation: Verify customer-reference mapping; no data is written.
```

## Connect read-only sources

Copy `examples/paydrift.stripe.example.yaml` (Stripe) or `examples/paydrift.example.yaml` (iyzico) and edit its explicit schema mapping. The only secret references in YAML are environment-variable names.

### Stripe

```yaml
provider:
  type: stripe
  mode: test                    # choose live only deliberately
  api_key_env: STRIPE_RESTRICTED_KEY
```

PayDrift only accepts a Stripe **restricted key** (`rk_test_...` or `rk_live_...`) whose prefix matches `provider.mode`. It refuses secret keys (`sk_...`), because they can write. In the Stripe Dashboard, create a restricted key under Developers → API keys, give it **Read** access to **Subscriptions** and leave every other permission at **None**. Stripe has no API that reports a restricted key's permissions, so this last part is on you. The adapter lists `GET /v1/subscriptions?status=all` page by page and keeps only `id`, `status` and the customer id. Stripe leaves subscriptions attached to a test clock out of this list, so PayDrift does not see them; scoped audits for test clocks are planned.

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

For iyzico, PayDrift uses the official production or sandbox host selected by `provider.environment`. The Iyzico adapter signs paginated `GET /v2/subscription/subscriptions` requests.

### PostgreSQL

The PostgreSQL adapter selects only the configured columns in a transaction explicitly marked `READ ONLY`; identifiers are validated and quoted before the query is built.

Before it reads anything, PayDrift checks the connected role's own privileges and stops with exit code `2` if the role is a superuser, or can `INSERT`, `UPDATE`, `DELETE` or `TRUNCATE` the mapped table or any other table in the mapped schema (foreign tables included). Column-level `INSERT` or `UPDATE` grants count as write access too. A role that passes looks like this:

```sql
CREATE ROLE paydrift_reader LOGIN PASSWORD '...';
GRANT USAGE ON SCHEMA public TO paydrift_reader;
GRANT SELECT ON public.subscriptions TO paydrift_reader;
```

The iyzico integration follows iyzico’s [subscription search documentation](https://docs.iyzico.com/en/products/subscription/subscription-implementation/subscription-transactions) and [HMACSHA256 authentication guide](https://docs.iyzico.com/en/getting-started/preliminaries/authentication/hmacsha256-auth). The provider list and database read happen sequentially, so the two sides are not a globally atomic snapshot; treat near-real-time changes as a possible source of transient drift.

## Safety boundaries

- No `INSERT`, `UPDATE`, `DELETE`, or repair command exists.
- PayDrift refuses a Stripe secret or publishable key and a database role with write privileges in the mapped schema. For a Stripe restricted key it checks the key type and mode only; keeping that key to read-only Subscriptions access is up to you.
- Provider access is list-only (`GET`) against official API hosts; the clients do not follow redirects.
- No credentials belong in YAML, command-line arguments, fixtures, or reports. Set them in the named environment variables.
- Production mode is never inferred: it must be named explicitly in YAML (`mode: live` for Stripe, `environment: production` for iyzico).
- Ambiguous duplicate references are reported and not pairwise-matched.
- A recommendation is an invitation to inspect the source data, never a suggested automatic mutation.

PayDrift is an audit aid, not a billing, entitlement, or accounting system. It does not decide which source is authoritative, infer cancellation policy, or guarantee that all upstream records are visible to the API key.

## Development

```bash
.venv/bin/pytest
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

## License

MIT. See [LICENSE](LICENSE).
