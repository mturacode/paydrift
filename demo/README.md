# PayDrift demo

A two-minute look at PayDrift against a real PostgreSQL database, with no Stripe account.

```bash
PAYDRIFT_UID=$(id -u) PAYDRIFT_GID=$(id -g) \
  docker compose -f demo/docker-compose.yml up --build --exit-code-from paydrift
open demo/out/report.html        # or xdg-open on Linux
docker compose -f demo/docker-compose.yml down -v
```

What happens:

1. `db` starts PostgreSQL 16 and runs [`seed.sql`](seed.sql): a `subscriptions` table with seven synthetic rows, and a `paydrift_reader` role that can only `SELECT` from it.
2. `paydrift` builds the image from this repository, connects as `paydrift_reader`, checks that the role cannot write, and compares the table with the Stripe export in [`examples/stripe-subscriptions.json`](../examples/stripe-subscriptions.json).
3. It prints all seven drift checks, USD 56.00 a month at risk, and writes `report.html`, `report.json` and `paydrift.prom` to `demo/out/`. The command exits with code `1`, which means drift was found.

Try a change: give `paydrift_reader` write access and run it again. PayDrift stops before reading anything.

```bash
docker compose -f demo/docker-compose.yml exec db \
  psql -U demo_owner -d paydrift_demo -c "GRANT UPDATE (status) ON subscriptions TO paydrift_reader"
PAYDRIFT_UID=$(id -u) PAYDRIFT_GID=$(id -g) \
  docker compose -f demo/docker-compose.yml run --rm paydrift
```

The `PAYDRIFT_UID` and `PAYDRIFT_GID` variables make the container run as you, so the files in `demo/out/` are yours. Without them it runs as the image's own non-root user, which may not be able to write there on Linux.

Every value in the demo is made up, including the passwords, which only work inside this Compose network.
