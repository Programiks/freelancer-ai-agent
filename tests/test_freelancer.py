"""Turning raw Freelancer API JSON into a clean Project."""
from agent.freelancer import Project


def test_from_api():
    raw = {
        "id": 5, "title": "MT4 indicator", "seo_url": "mql4/indicator", "type": "hourly",
        "currency": {"code": "EUR", "sign": "€", "exchange_rate": 1.1},
        "budget": {"minimum": 20, "maximum": 30},
        "bid_stats": {"bid_count": 7, "bid_avg": 25},
        "time_submitted": 1_800_000_000, "owner_id": 9,
        "jobs": [{"name": "MQL4"}],
    }
    users = {"9": {"status": {"payment_verified": True}, "location": {"country": {"name": "Germany"}}}}
    p = Project.from_api(raw, users)
    assert p.url == "https://www.freelancer.com/projects/mql4/indicator"
    assert (p.currency_code, p.bid_count, p.skills) == ("EUR", 7, ["MQL4"])
    assert p.payment_verified is True and p.owner_country == "Germany"
    assert p.budget_max_usd == 33.0
    assert p.budget_text() == "€20–30/год EUR (≈ $33)"


def test_missing_fields_do_not_crash():
    p = Project.from_api({"id": 6})
    assert p.budget_text().startswith("бюджет не вказано")
    assert p.url.endswith("/projects/6")
