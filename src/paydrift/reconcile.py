"""Deterministic, read-only comparison of provider and local state."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from paydrift.domain import AuditResult, LocalSubscription, ProviderSubscription


def reconcile(
    provider_subscriptions: Sequence[ProviderSubscription],
    local_subscriptions: Sequence[LocalSubscription],
    status_map: Mapping[str, str],
) -> AuditResult:
    """Compare identities, mapped status, and optional customer references."""
    raise NotImplementedError
