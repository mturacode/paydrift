from __future__ import annotations

import re
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import paydrift.postgres as postgres
from paydrift.config import DatabaseConfig
from paydrift.domain import LocalSubscription
from paydrift.postgres import (
    PRIVILEGE_QUERY,
    DatabaseError,
    WritePrivilegeError,
    build_select_query,
    fetch_local_subscriptions,
    privilege_query_params,
    write_privilege_problems,
)

READ_ONLY_ROLE = (False, False, 0)


def database_config() -> DatabaseConfig:
    return DatabaseConfig(
        dsn_env="PAYDRIFT_DATABASE_URL",
        schema="billing",
        table="subscriptions",
        reference_column="iyzico_reference",
        status_column="state",
        customer_reference_column="iyzico_customer_reference",
    )


def test_query_selects_only_explicitly_mapped_columns_with_quoted_identifiers():
    assert build_select_query(database_config()) == (
        'SELECT "iyzico_reference" AS "reference", "state" AS "status", '
        '"iyzico_customer_reference" AS "customer_reference", NULL AS "plan" '
        'FROM "billing"."subscriptions"'
    )


def test_query_selects_plan_column_and_nulls_for_unmapped_optional_columns():
    config = DatabaseConfig(
        dsn_env="PAYDRIFT_DATABASE_URL",
        schema="public",
        table="subscriptions",
        reference_column="ref",
        status_column="status",
        customer_reference_column=None,
        plan_column="price_id",
    )
    assert build_select_query(config) == (
        'SELECT "ref" AS "reference", "status" AS "status", '
        'NULL AS "customer_reference", "price_id" AS "plan" FROM "public"."subscriptions"'
    )


def test_query_builder_rejects_unsafe_identifier_even_if_config_is_constructed_directly():
    unsafe = DatabaseConfig(
        dsn_env="PAYDRIFT_DATABASE_URL",
        schema="public",
        table='subscriptions"; DROP TABLE users; --',
        reference_column="reference",
        status_column="status",
        customer_reference_column=None,
    )

    with pytest.raises(DatabaseError, match="identifier"):
        build_select_query(unsafe)


def fake_database(monkeypatch, events: list[str], privileges: tuple) -> None:
    class Cursor:
        def __init__(self, statement: str):
            self.statement = statement

        def fetchone(self):
            assert self.statement == PRIVILEGE_QUERY
            return privileges

        def fetchall(self):
            assert self.statement.startswith("SELECT ")
            return [("sub-1", "ACTIVE", "customer-1", None), ("sub-2", "ACTIVE", None, " pro ")]

    class FakeConnection:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            events.append("CLOSE")

        @contextmanager
        def transaction(self):
            events.append("BEGIN")
            try:
                yield
            finally:
                events.append("END")

        def execute(self, statement, params=None):
            if statement == PRIVILEGE_QUERY:
                assert params == {
                    "qualified_table": '"billing"."subscriptions"',
                    "schema": "billing",
                }
                events.append("PRIVILEGE CHECK")
            else:
                assert params is None
                events.append(statement)
            return Cursor(statement)

    def fake_connect(dsn, *, autocommit, connect_timeout):
        assert dsn == "postgresql://offline-test"
        assert autocommit is True
        assert connect_timeout == 10
        return FakeConnection()

    monkeypatch.setattr(
        postgres,
        "psycopg",
        SimpleNamespace(connect=fake_connect),
        raising=False,
    )


def test_fetch_uses_read_only_transaction_and_returns_mapped_rows(monkeypatch):
    events: list[str] = []
    fake_database(monkeypatch, events, READ_ONLY_ROLE)

    rows = fetch_local_subscriptions(
        database_config(),
        environ={"PAYDRIFT_DATABASE_URL": "postgresql://offline-test"},
    )

    assert rows == [
        LocalSubscription("sub-1", "ACTIVE", "customer-1"),
        LocalSubscription("sub-2", "ACTIVE", None, "pro"),
    ]
    assert events[0:3] == ["BEGIN", "SET TRANSACTION READ ONLY", "PRIVILEGE CHECK"]
    assert events[3].startswith("SELECT ")
    assert "INSERT " not in " ".join(events).upper()
    assert "UPDATE " not in " ".join(events).upper()
    assert events[-2:] == ["END", "CLOSE"]


@pytest.mark.parametrize(
    ("privileges", "reason"),
    [
        ((True, True, 3), "superuser"),
        ((False, True, 1), "mapped table"),
        ((False, False, 2), "2 table(s)"),
    ],
)
def test_fetch_refuses_to_read_when_role_can_write(monkeypatch, privileges, reason):
    events: list[str] = []
    fake_database(monkeypatch, events, privileges)

    with pytest.raises(WritePrivilegeError, match="can write") as error:
        fetch_local_subscriptions(
            database_config(),
            environ={"PAYDRIFT_DATABASE_URL": "postgresql://offline-test"},
        )

    assert reason in str(error.value)
    assert "postgresql://offline-test" not in str(error.value)
    assert not any(event.startswith("SELECT ") for event in events)


def test_write_privilege_problems_lists_every_reason():
    assert write_privilege_problems(READ_ONLY_ROLE) == []
    assert write_privilege_problems((True, True, 4)) == [
        "the role is a superuser",
        "the role can write to the mapped table or some of its columns",
        "the role can write to 4 table(s) in the mapped schema",
    ]


@pytest.mark.parametrize("row", [None, (), (False, False), (False, False, "many")])
def test_write_privilege_problems_fails_closed_on_unexpected_rows(row):
    assert write_privilege_problems(row) == [
        "Could not read the role's privileges; refusing to run."
    ]


def test_privilege_query_is_read_only_and_binds_identifiers_as_values():
    upper = PRIVILEGE_QUERY.upper()
    for keyword in ("INSERT INTO", "UPDATE ", "DELETE FROM", "TRUNCATE ", "GRANT ", "ALTER "):
        assert keyword not in upper
    assert "%(qualified_table)s" in PRIVILEGE_QUERY
    assert "%(schema)s" in PRIVILEGE_QUERY
    assert privilege_query_params(database_config()) == {
        "qualified_table": '"billing"."subscriptions"',
        "schema": "billing",
    }


def test_privilege_query_covers_column_grants_foreign_tables_and_search_path():
    # A role with only UPDATE(status) has no table-level write privilege, so
    # the check must also ask about column-level INSERT/UPDATE grants.
    assert PRIVILEGE_QUERY.count("pg_catalog.has_any_column_privilege(") == 2
    assert "'INSERT,UPDATE'" in PRIVILEGE_QUERY
    assert "c.relkind IN ('r', 'p', 'f')" in PRIVILEGE_QUERY
    assert "pg_catalog.count(*)" in PRIVILEGE_QUERY
    unqualified = re.findall(
        r"(?<!pg_catalog\.)\b(has_table_privilege|has_any_column_privilege|count)\(",
        PRIVILEGE_QUERY,
    )
    assert unqualified == []


def test_fetch_requires_dsn_environment_variable_without_echoing_dsn(monkeypatch):
    monkeypatch.setattr(
        postgres,
        "psycopg",
        SimpleNamespace(connect=lambda *_a, **_kw: pytest.fail()),
        raising=False,
    )

    with pytest.raises(DatabaseError, match="PAYDRIFT_DATABASE_URL"):
        fetch_local_subscriptions(database_config(), environ={})
