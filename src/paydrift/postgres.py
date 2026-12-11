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


class WritePrivilegeError(DatabaseError):
    """The database role can write, so PayDrift refuses to run."""


# Run inside the READ ONLY transaction before any data is read. It asks the
# server about the connected role's own privileges; it never writes. Built-ins
# are qualified with pg_catalog so a same-named function earlier on the
# search_path cannot answer instead. Column-level INSERT/UPDATE grants count as
# write access, and foreign tables count as tables.
PRIVILEGE_QUERY = """\
SELECT
  r.rolsuper AS is_superuser,
  (
    pg_catalog.has_table_privilege(
      current_user, %(qualified_table)s, 'INSERT,UPDATE,DELETE,TRUNCATE'
    )
    OR pg_catalog.has_any_column_privilege(
      current_user, %(qualified_table)s, 'INSERT,UPDATE'
    )
  ) AS can_write_table,
  (
    SELECT pg_catalog.count(*)
    FROM pg_catalog.pg_class c
    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = %(schema)s
      AND c.relkind IN ('r', 'p', 'f')
      AND (
        pg_catalog.has_table_privilege(current_user, c.oid, 'INSERT,UPDATE,DELETE,TRUNCATE')
        OR pg_catalog.has_any_column_privilege(current_user, c.oid, 'INSERT,UPDATE')
      )
  ) AS writable_tables_in_schema
FROM pg_catalog.pg_roles r
WHERE r.rolname = current_user"""


def _quoted_identifier(value: str) -> str:
    if not _IDENTIFIER.fullmatch(value):
        raise DatabaseError("Unsafe SQL identifier in database mapping.")
    return f'"{value}"'


def build_select_query(config: DatabaseConfig) -> str:
    """Build a quoted SELECT using only validated schema identifiers.

    The query always returns four columns, in this order: reference, status,
    customer_reference and plan. Unmapped optional columns come back as NULL.
    """
    selected = [
        f'{_quoted_identifier(config.reference_column)} AS "reference"',
        f'{_quoted_identifier(config.status_column)} AS "status"',
    ]
    for column, alias in (
        (config.customer_reference_column, "customer_reference"),
        (config.plan_column, "plan"),
    ):
        if column is not None:
            selected.append(f'{_quoted_identifier(column)} AS "{alias}"')
        else:
            selected.append(f'NULL AS "{alias}"')
    table = f"{_quoted_identifier(config.schema)}.{_quoted_identifier(config.table)}"
    return f"SELECT {', '.join(selected)} FROM {table}"


def privilege_query_params(config: DatabaseConfig) -> dict[str, str]:
    """Parameters for :data:`PRIVILEGE_QUERY`, passed as bound values."""
    qualified = f"{_quoted_identifier(config.schema)}.{_quoted_identifier(config.table)}"
    return {"qualified_table": qualified, "schema": config.schema}


def write_privilege_problems(row: object) -> list[str]:
    """Explain every reason a privilege-check row shows the role can write.

    An empty list means the role looked read-only for the mapped schema.
    """
    if not isinstance(row, (tuple, list)) or len(row) != 3:
        return ["Could not read the role's privileges; refusing to run."]
    is_superuser, can_write_table, writable_tables = row
    problems: list[str] = []
    if is_superuser:
        problems.append("the role is a superuser")
    if can_write_table:
        problems.append("the role can write to the mapped table or some of its columns")
    try:
        writable_count = int(writable_tables or 0)
    except (TypeError, ValueError):
        return ["Could not read the role's privileges; refusing to run."]
    if writable_count > 0:
        problems.append(f"the role can write to {writable_count} table(s) in the mapped schema")
    return problems


def check_role_is_read_only(connection: object, config: DatabaseConfig) -> None:
    """Refuse to continue if the connected role has any write privilege.

    ``connection`` must already be inside a READ ONLY transaction.
    """
    row = connection.execute(PRIVILEGE_QUERY, privilege_query_params(config)).fetchone()
    if row is None:
        raise WritePrivilegeError("Could not read the role's privileges; refusing to run.")
    problems = write_privilege_problems(row)
    if problems:
        raise WritePrivilegeError(
            "Refusing to run because the database role can write: "
            + "; ".join(problems)
            + ". Use a role that has only SELECT on the mapped table."
        )


def fetch_local_subscriptions(
    config: DatabaseConfig,
    environ: Mapping[str, str] | None = None,
) -> list[LocalSubscription]:
    """Fetch the mapped columns in a PostgreSQL READ ONLY transaction.

    Before reading, the role's own privileges are checked and the run stops if
    the role could write (see :func:`check_role_is_read_only`).
    """
    variables = os.environ if environ is None else environ
    dsn = variables.get(config.dsn_env)
    if not dsn or not dsn.strip():
        raise DatabaseError(f"Required environment variable {config.dsn_env} is not set.")

    query = build_select_query(config)
    try:
        with psycopg.connect(dsn, autocommit=True, connect_timeout=10) as connection:
            with connection.transaction():
                connection.execute("SET TRANSACTION READ ONLY")
                check_role_is_read_only(connection, config)
                rows = connection.execute(query).fetchall()
    except WritePrivilegeError:
        raise
    except Exception:
        raise DatabaseError(
            "PostgreSQL read failed; connection and row details were omitted."
        ) from None

    subscriptions: list[LocalSubscription] = []
    for row in rows:
        if not isinstance(row, (tuple, list)) or len(row) != 4:
            raise DatabaseError("PostgreSQL returned a row with an unexpected shape.")
        reference, status, customer_reference, plan = row
        if reference is None or status is None:
            raise DatabaseError("PostgreSQL returned a row without a reference or status.")
        subscriptions.append(
            LocalSubscription(
                reference=str(reference).strip(),
                status=str(status).strip(),
                customer_reference=_optional_text(customer_reference),
                plan_reference=_optional_text(plan),
            )
        )
    return subscriptions


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
