"""Command-line interface for PayDrift audits."""

from __future__ import annotations

from collections.abc import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    """Run a read-only audit and return a process exit status."""
    raise NotImplementedError
