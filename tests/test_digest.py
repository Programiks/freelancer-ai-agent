"""Which projects get posted and in what order, and how the card looks."""
import time
from dataclasses import replace

import pytest

from agent import digest
from tests.conftest import make_project


@pytest.mark.parametrize(
    "title, description, skills, expected",  # with the default keywords (MetaTrader, TradingView, Bookmap)
    [
        ("MT5 EA", "", [], True),
        ("Indicator", "Port my Pine Script strategy", [], True),
        ("Bookmap add-on", "Python, Bookmap API", [], True),
        ("Facebook mapping tool", "We need facebook mapping of users", [], False),  # "book map" inside words
        ("Build an EA", "forex scalping, stop loss", [], True),  # "EA" + trading words
        ("EA Sports fan site", "WordPress site about football games", [], False),  # "EA" without trading
        ("Strategy", "NinjaTrader 8 strategy", ["MetaTrader"], False),  # another platform despite the tag
        ("Strategy", "convert my strategy", ["MetaTrader"], True),  # only the tag, no other platform
        ("Logo design", "a logo for a bakery", ["Graphic Design"], False),
    ],
)
def test_default_keywords(cfg, title, description, skills, expected):
    p = make_project(title=title, description=description, skills=skills)
    assert digest.matches_keywords(p, cfg) is expected


def test_own_keywords(cfg):
    """Another freelancer puts their own niche in .env and gets their own projects."""
    web = replace(cfg, filter_keywords=["react", "next.js", "landing page", "scalp*"], filter_exclude=[])
    assert digest.matches_keywords(make_project(title="Landing page in Next.js", description=""), web)
    assert digest.matches_keywords(make_project(title="React dashboard", description="", skills=[]), web)
    assert not digest.matches_keywords(make_project(title="Reactor design", description="", skills=[]), web)
    assert digest.matches_keywords(make_project(title="Scalping bot", description="", skills=[]), web)
    assert not digest.matches_keywords(make_project(), web)  # the MetaTrader project is not theirs


def test_filter_can_be_switched_off(cfg):
    logo = make_project(title="Logo design", description="a logo for a bakery", skills=[])
    assert not digest.passes_filters(logo, cfg)
    assert digest.passes_filters(logo, replace(cfg, platform_only=False))


def test_filters(cfg):
    assert digest.passes_filters(make_project(), cfg)
    assert not digest.passes_filters(make_project(bid_count=50), replace(cfg, max_bids=30))
    assert not digest.passes_filters(make_project(type="hourly"), replace(cfg, project_type="fixed"))
    # 250 INR is about $3: below the minimum budget once converted to USD
    cheap = make_project(currency_code="INR", exchange_rate=0.012, budget_min=100, budget_max=250)
    assert not digest.passes_filters(cheap, replace(cfg, min_budget_usd=30))
    assert digest.passes_filters(make_project(budget_min=None, budget_max=None), replace(cfg, min_budget_usd=30))


def test_select_order(cfg):
    """Region by currency first, then hot projects (few bids), then fewer bids."""
    usd_crowded = make_project(id=1, bid_count=40)
    usd_hot = make_project(id=2, bid_count=3)
    other_hot = make_project(id=3, currency_code="AUD", bid_count=1)
    inr_hot = make_project(id=4, currency_code="INR", bid_count=0)
    chosen = digest.select([inr_hot, other_hot, usd_crowded, usd_hot], cfg, first_run=False)
    assert [p.id for p in chosen] == [2, 1, 3, 4]


def test_first_run_skips_old_and_limits(cfg):
    old = make_project(id=1, time_submitted=int(time.time()) - 48 * 3600)
    fresh = [make_project(id=i) for i in range(2, 40)]
    chosen = digest.select([old, *fresh], cfg, first_run=True)
    assert len(chosen) == cfg.first_run_max
    assert old not in chosen


def test_card_escapes_client_html(cfg):
    """Anything the client writes is untrusted: it must not break or inject Telegram HTML."""
    p = make_project(title="<b>Fake</b> & <a href='x'>", description="<script>")
    card = digest.format_project(p, None, cfg)
    assert "<b>Fake</b>" not in card
    assert "&lt;b&gt;Fake&lt;/b&gt; &amp;" in card
    assert "&lt;script&gt;" in card


def test_card_marks_hot_and_low_priority(cfg):
    assert "🔥" in digest.format_project(make_project(bid_count=2), None, cfg)
    assert "🔻" in digest.format_project(make_project(currency_code="INR", bid_count=30), None, cfg)
