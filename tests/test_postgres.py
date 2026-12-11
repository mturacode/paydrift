from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import paydrift.postgres as postgres
from paydrift.config import DatabaseConfig
from paydrift.domain import LocalSubscription
from paydrift.postgres import DatabaseError, build_select_query, fetch_local_subscriptions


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
        '"iyzico_customer_reference" AS "customer_reference" '
        'FROM "billing"."subscriptions"'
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


def test_fetch_uses_read_only_transaction_and_returns_mapped_rows(monkeypatch):
    events: list[str] = []

    class Cursor:
        def fetchall(self):
            return [("sub-1", "ACTIVE", "customer-1")]

    class FakeConnection:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            events.append("CLOSE")

        @contextmanager
        def transaction(self):
            events.append("BEGIN")
            yield
            events.append("END")

        def execute(self, statement):
            events.append(statement)
            return Cursor()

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

    rows = fetch_local_subscriptions(
        database_config(),
        environ={"PAYDRIFT_DATABASE_URL": "postgresql://offline-test"},
    )

    assert rows == [LocalSubscription("sub-1", "ACTIVE", "customer-1")]
    assert events[0:2] == ["BEGIN", "SET TRANSACTION READ ONLY"]
    assert events[2].startswith("SELECT ")
    assert "INSERT " not in " ".join(events).upper()
    assert "UPDATE " not in " ".join(events).upper()
    assert events[-2:] == ["END", "CLOSE"]


def test_fetch_requires_dsn_environment_variable_without_echoing_dsn(monkeypatch):
    monkeypatch.setattr(
        postgres,
        "psycopg",
        SimpleNamespace(connect=lambda *_a, **_kw: pytest.fail()),
        raising=False,
    )

    with pytest.raises(DatabaseError, match="PAYDRIFT_DATABASE_URL"):
        fetch_local_subscriptions(database_config(), environ={})
