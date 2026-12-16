"""Guardrails of the "🤖 Агент" tab: the AI can only use whitelisted tools and valid settings."""
import asyncio
from types import SimpleNamespace

import pytest

from agent.assistant import Assistant, Call, parse_value


@pytest.mark.parametrize(
    "name, raw, expected",
    [
        ("poll_minutes", "10", 10),
        ("min_budget_usd", "49,5", 49.5),
        ("platform_only", "так", True),
        ("platform_only", False, False),
        ("high_priority_currencies", "usd, eur", ["USD", "EUR"]),
        ("project_type", "Fixed", "fixed"),
    ],
)
def test_parse_valid(name, raw, expected):
    assert parse_value(name, raw) == expected


@pytest.mark.parametrize(
    "name, raw",
    [("poll_minutes", "500"), ("poll_minutes", "0"), ("max_bids", "-3"), ("project_type", "monthly"),
     ("platform_only", "maybe"), ("min_budget_usd", "a lot")],
)
def test_parse_rejects(name, raw):
    with pytest.raises(ValueError):
        parse_value(name, raw)


def _assistant() -> Assistant:
    agent = SimpleNamespace(cfg=SimpleNamespace(poll_minutes=15))  # set_setting only reads the old value
    return Assistant(agent)


def test_unknown_tool_is_refused():
    result = asyncio.run(_assistant().run_tool(Call(tool="place_bid", args='{"id": 1}')))
    assert result.startswith("ERROR: unknown tool")


def test_bad_arguments_become_an_error_for_the_ai():
    result = asyncio.run(_assistant().run_tool(Call(tool="set_setting", args="not json")))
    assert result.startswith("ERROR")


def test_settings_are_only_proposed():
    a = _assistant()
    result = asyncio.run(a.run_tool(Call(tool="set_setting", args='{"name": "poll_minutes", "value": 10}')))
    assert "Waiting for the owner's button" in result
    assert a.proposals == [("poll_minutes", 10)]
    assert a.agent.cfg.poll_minutes == 15  # nothing changed until the owner presses ✅


def test_unknown_setting_is_refused():
    a = _assistant()
    result = asyncio.run(a.run_tool(Call(tool="set_setting", args='{"name": "freelancer_token", "value": "x"}')))
    assert result.startswith("ERROR: unknown setting")
    assert a.proposals == []
