"""Keep the Docker demo in step with the checked-in examples."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from paydrift.config import load_config

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize(
    "path",
    [
        "examples/paydrift.example.yaml",
        "examples/paydrift.stripe.example.yaml",
        "demo/paydrift.yaml",
    ],
)
def test_checked_in_configs_load(path):
    config = load_config(ROOT / path)
    assert config.database.table == "subscriptions"


def test_demo_seed_matches_local_stripe_example():
    seed = (ROOT / "demo" / "seed.sql").read_text(encoding="utf-8")
    rows = re.findall(r"\('(sub_\w+)',\s*'(\w+)',\s*'(\w+)',\s*'(\w+)',", seed)
    seeded = [
        {"reference": ref, "customer_reference": customer, "status": status, "plan": plan}
        for ref, customer, status, plan in rows
    ]
    example = json.loads(
        (ROOT / "examples" / "local-stripe-subscriptions.json").read_text(encoding="utf-8")
    )
    assert seeded == example["items"]


def test_demo_role_is_granted_select_only():
    seed = (ROOT / "demo" / "seed.sql").read_text(encoding="utf-8")
    grants = re.findall(r"^GRANT (\w+)", seed, flags=re.MULTILINE)
    assert sorted(set(grants)) == ["CONNECT", "SELECT", "USAGE"]
