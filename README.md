# PayDrift

**See where subscription state drifted. Don’t let a reconciliation script “fix” it.**

PayDrift is a read-only CLI that compares subscription records from iyzico with explicitly mapped rows in PostgreSQL. It produces a compact audit report and suggestions for human review; it never changes either system.

> Early alpha. Run first against synthetic data or an iyzico sandbox account. Review the status mapping and database columns before connecting production systems.

## What it checks

- A provider subscription reference with no matching local row, or a local reference missing from the provider response.
- Provider and local statuses that differ after an explicit `status_map` translation.
- Provider statuses that have not been mapped, duplicate references, and (when configured) customer-reference mismatches.

The report contains subscription references and state only. Iyzico email addresses, phone numbers, payment attempts, and other fields are discarded by the adapter.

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

The checked-in examples are synthetic and require no credentials or database. The sample intentionally contains four findings, so this command exits with code `1` (drift found); a clean audit exits `0`, while configuration or I/O errors exit `2`.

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

Copy `examples/paydrift.example.yaml` and edit its explicit schema mapping. The only secret references in YAML are environment-variable names:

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

Set the three environment variables in your shell, then run:

```bash
paydrift audit --config ./paydrift.yaml
```

PayDrift uses the official iyzico production or sandbox host selected by `provider.environment`. The Iyzico adapter signs paginated `GET /v2/subscription/subscriptions` requests. The PostgreSQL adapter selects only the configured columns in a transaction explicitly marked `READ ONLY`; identifiers are validated and quoted before the query is built. Use a database account that itself has only `SELECT` access as an additional safeguard.

The integration follows iyzico’s [subscription search documentation](https://docs.iyzico.com/en/products/subscription/subscription-implementation/subscription-transactions) and [HMACSHA256 authentication guide](https://docs.iyzico.com/en/getting-started/preliminaries/authentication/hmacsha256-auth). The provider list and database read happen sequentially, so the two sides are not a globally atomic snapshot; treat near-real-time changes as a possible source of transient drift.

## Safety boundaries

- No `INSERT`, `UPDATE`, `DELETE`, or repair command exists.
- Provider access is list-only (`GET`); the client rejects non-official base URLs and does not follow redirects.
- No credentials belong in YAML, command-line arguments, fixtures, or reports. Set them in the named environment variables.
- Production mode is never inferred: it must be named explicitly in YAML.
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
