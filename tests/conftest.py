"""Shared test helpers. Tests never touch the network, Telegram or the real database."""
from __future__ import annotations

import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # so "import agent" works from any folder

from agent.config import Config  # noqa: E402
from agent.freelancer import Project  # noqa: E402


def make_project(**overrides) -> Project:
    """A realistic project; each test changes only what it checks."""
    data = dict(
        id=1,
        title="MT5 Expert Advisor for EURUSD",
        description="Need an MQL5 expert advisor with stop loss and take profit.",
        url="https://www.freelancer.com/projects/1",
        type="fixed",
        currency_code="USD",
        currency_sign="$",
        exchange_rate=1.0,
        budget_min=100.0,
        budget_max=250.0,
        bid_count=5,
        bid_avg=180.0,
        time_submitted=int(time.time()) - 600,
        skills=["MQL5", "Trading"],
    )
    data.update(overrides)
    return Project(**data)


@pytest.fixture
def cfg() -> Config:
    """Fixed settings, so the tests do not depend on anybody's .env."""
    return replace(
        Config(),
        platform_only=True,
        project_type="",
        max_bids=0,
        min_budget_usd=0,
        hot_max_bids=10,
        high_priority_currencies=["USD", "EUR"],
        low_priority_currencies=["INR"],
        max_per_run=15,
        first_run_max=20,
        first_run_hours=24,
    )
