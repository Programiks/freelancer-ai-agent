"""The remaining-bids simulation and the bid marks."""
import time

from agent import stats

PLAN = {"bid_limit": 50, "time_bid_refreshed": 3600}  # 50 bids, one comes back every hour
NOW = 1_800_000_000.0


def bid(minutes_ago: float) -> dict:
    return {"time_submitted": NOW - minutes_ago * 60}


def test_full_without_bids():
    assert stats.bid_quota([], PLAN, NOW) == (50, 50, 0.0)


def test_each_bid_takes_one_and_comes_back():
    have, limit, wait = stats.bid_quota([bid(1), bid(2), bid(3)], PLAN, NOW)
    assert (have, limit) == (47, 50)
    assert 0 < wait <= 3600  # the next one comes back within an hour
    have, _, _ = stats.bid_quota([bid(150), bid(151), bid(152)], PLAN, NOW)  # 2.5 hours later
    assert have == 49


def test_never_above_the_limit():
    assert stats.bid_quota([bid(60 * 24 * 10)], PLAN, NOW)[0] == 50


def test_anchor_from_the_website_wins():
    """The owner typed the exact number an hour ago; the simulation continues from it."""
    have, _, _ = stats.bid_quota([], PLAN, NOW, anchor=(10, NOW - 3600))
    assert have == 11


def test_unknown_plan():
    assert stats.bid_quota([], {}, NOW) is None
    assert stats.quota_line(None, NOW) == ""


def test_quota_line():
    assert "50 з 50" in stats.quota_line((50, 50, 0.0), time.time())
    line = stats.quota_line((3, 50, 1800), time.time())
    assert "3 з 50" in line and "30 хв" in line


def test_bid_marks():
    assert stats.bid_mark({"award_status": "awarded"}) == "🏆"
    assert stats.bid_mark({"retracted": True}) == "↩️"
    assert stats.bid_mark({"project": {"status": "active", "frontend_project_status": "open"}}) == "⏳"
    assert stats.bid_mark({"project": {"status": "closed"}}) == "✖️"
