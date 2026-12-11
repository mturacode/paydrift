"""PostgreSQL reader that is restricted to an explicit read-only SELECT."""

from __future__ import annotations

from collections.abc import Mapping

from paydrift.config import DatabaseConfig
from paydrift.domain import LocalSubscription


class DatabaseError(RuntimeError):
    """A database connection or row could not be safely read."""


def build_select_query(config: DatabaseConfig) -> str:
    """Build a quoted SELECT using only validated schema identifiers."""
    raise NotImplementedError


def fetch_local_subscriptions(
    config: DatabaseConfig,
    environ: Mapping[str, str] | None = None,
) -> list[LocalSubscription]:
    """Fetch the mapped columns in a PostgreSQL READ ONLY transaction."""
    raise NotImplementedError
