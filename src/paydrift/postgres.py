"""PostgreSQL reader that is restricted to an explicit read-only SELECT."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping

import psycopg

from paydrift.config import DatabaseConfig
from paydrift.domain import LocalSubscription

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class DatabaseError(RuntimeError):
    """A database connection or row could not be safely read."""


def _quoted_identifier(value: str) -> str:
    if not _IDENTIFIER.fullmatch(value):
        raise DatabaseError("Unsafe SQL identifier in database mapping.")
    return f'"{value}"'


def build_select_query(config: DatabaseConfig) -> str:
    """Build a quoted SELECT using only validated schema identifiers."""
    selected = [
        f'{_quoted_identifier(config.reference_column)} AS "reference"',
        f'{_quoted_identifier(config.status_column)} AS "status"',
    ]
    if config.customer_reference_column is not None:
        selected.append(
            f'{_quoted_identifier(config.customer_reference_column)} AS "customer_reference"'
        )
    table = f"{_quoted_identifier(config.schema)}.{_quoted_identifier(config.table)}"
    return f"SELECT {', '.join(selected)} FROM {table}"


def fetch_local_subscriptions(
    config: DatabaseConfig,
    environ: Mapping[str, str] | None = None,
) -> list[LocalSubscription]:
    """Fetch the mapped columns in a PostgreSQL READ ONLY transaction."""
    variables = os.environ if environ is None else environ
    dsn = variables.get(config.dsn_env)
    if not dsn or not dsn.strip():
        raise DatabaseError(f"Required environment variable {config.dsn_env} is not set.")

    query = build_select_query(config)
    try:
        with psycopg.connect(dsn, autocommit=True, connect_timeout=10) as connection:
            with connection.transaction():
                connection.execute("SET TRANSACTION READ ONLY")
                rows = connection.execute(query).fetchall()
    except Exception:
        raise DatabaseError(
            "PostgreSQL read failed; connection and row details were omitted."
        ) from None

    subscriptions: list[LocalSubscription] = []
    for row in rows:
        if not isinstance(row, (tuple, list)) or len(row) not in {2, 3}:
            raise DatabaseError("PostgreSQL returned a row with an unexpected shape.")
        reference, status = row[0], row[1]
        customer_reference = row[2] if len(row) == 3 else None
        if reference is None or status is None:
            raise DatabaseError("PostgreSQL returned a row without a reference or status.")
        if customer_reference is not None and not isinstance(customer_reference, str):
            customer_reference = str(customer_reference)
        subscriptions.append(
            LocalSubscription(
                reference=str(reference).strip(),
                status=str(status).strip(),
                customer_reference=(
                    customer_reference.strip() if customer_reference is not None else None
                ),
            )
        )
    return subscriptions
