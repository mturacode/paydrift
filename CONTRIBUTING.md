# Contributing

Thanks for helping make subscription audits safer and easier to explain.

## Project boundary

PayDrift compares Stripe or iyzico subscription state with explicitly mapped PostgreSQL rows. Keep the project read-only, and keep the checks that refuse credentials able to write: do not add automatic repair, status mutation, payment initiation, or customer-data export. If a report needs more context, prefer a small safe identifier or aggregate rather than email, phone, or payment details.

## Before opening a change

- Use synthetic fixtures; never commit customer or payment data, API keys, DSNs, or `.env` files.
- Add or update tests for the user-visible behavior and preserve an offline fixture path.
- Keep provider status translations explicit in YAML; do not infer business policy in code.
- Explain what an operator can verify and what remains uncertain.

## Checks

```bash
.venv/bin/pytest
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

## Reporting a bug

Include the PayDrift version, a synthetic or redacted input shape, and the exact command and output. Never attach a real customer export or credential.
