"""Choosing which new projects to post and formatting them as Telegram cards."""
from __future__ import annotations

import re
import time
from functools import lru_cache
from html import escape

from .config import Config
from .freelancer import Project
from .llm import Summary

def _word(word: str) -> str:
    """One keyword as a regex: case-insensitive, whole words only ("book map" does not match "facebook
    mapping"), a space also matches no space ("trading view" = "TradingView"), a trailing * means
    "any ending" ("scalp*" = scalp, scalping, scalper)."""
    prefix = word.endswith("*")
    word = word.rstrip("*").strip()
    body = r"\s*".join(re.escape(part) for part in word.split())
    start = r"\b" if word[:1].isalnum() else ""
    end = "" if prefix or not word[-1:].isalnum() else r"\b"
    return start + body + end


@lru_cache(maxsize=8)
def _rules(keywords: tuple[str, ...]) -> list[list[re.Pattern]]:
    """ "EA+forex" = both words must be in the text: "EA" alone also means EA Sports."""
    return [[re.compile(_word(part), re.I) for part in k.split("+") if part.strip()] for k in keywords]


def _has(text: str, keywords: list[str]) -> bool:
    return any(rule and all(r.search(text) for r in rule) for rule in _rules(tuple(keywords)))


def matches_keywords(p: Project, cfg: Config) -> bool:
    """Is the project about the owner's niche? The search by skills also brings neighbours
    (a Python skill brings web sites and parsers), so the title and description are checked too."""
    body = f"{p.title}\n{p.description}"
    if _has(body, cfg.filter_keywords):
        return True
    # a matching skill tag without a mention in the text counts, unless the text names an excluded niche
    return _has(" ".join(p.skills), cfg.filter_keywords) and not _has(body, cfg.filter_exclude)


def is_low_priority(p: Project, cfg: Config) -> bool:
    return p.currency_code.upper() in cfg.low_priority_currencies


def tier(p: Project, cfg: Config) -> int:
    """Freelancer does not give the client's country, so the region is guessed by the budget currency:
    0 - Europe/US/Canada, 1 - others, 2 - low priority."""
    code = p.currency_code.upper()
    if code in cfg.high_priority_currencies:
        return 0
    return 2 if code in cfg.low_priority_currencies else 1


def is_hot(p: Project, cfg: Config) -> bool:
    return cfg.hot_max_bids > 0 and p.bid_count <= cfg.hot_max_bids


def passes_filters(p: Project, cfg: Config) -> bool:
    if cfg.platform_only and not matches_keywords(p, cfg):
        return False
    if cfg.project_type in ("fixed", "hourly") and p.type != cfg.project_type:
        return False
    if cfg.max_bids and p.bid_count > cfg.max_bids:
        return False
    if cfg.min_budget_usd:
        usd = p.budget_max_usd
        if usd is not None and usd < cfg.min_budget_usd:
            return False
    return True


def select(new: list[Project], cfg: Config, first_run: bool) -> list[Project]:
    """New projects that pass the filters.

    Order: region by currency, then hot projects (few bids) first: an early bid on a fresh project
    wins far more often than one among 40+ competitors.
    """
    items = new
    if first_run:  # on the very first run skip old projects instead of posting hundreds of them
        cutoff = time.time() - cfg.first_run_hours * 3600
        items = [p for p in items if p.time_submitted >= cutoff]
    items = [p for p in items if passes_filters(p, cfg)]
    items.sort(key=lambda p: (tier(p, cfg), not is_hot(p, cfg), p.bid_count, -p.time_submitted))
    return items[: cfg.first_run_max if first_run else cfg.max_per_run]


def _ago(ts: int) -> str:
    minutes = max(0, int(time.time() - ts) // 60)
    if minutes < 60:
        return f"{minutes} хв тому"
    hours = minutes // 60
    return f"{hours} год тому" if hours < 48 else f"{hours // 24} дн тому"


def _short(text: str, limit: int = 350) -> str:
    text = " ".join(text.split())
    return text[:limit] + ("…" if len(text) > limit else "")


def format_project(p: Project, summary: Summary | None, cfg: Config) -> str:
    """Card text in Telegram HTML. Everything from the client is escaped: it is untrusted input."""
    kind = "погодинна" if p.type == "hourly" else "фіксована ціна"
    lines = []
    if is_hot(p, cfg):
        lines.append(f"🔥 <i>Мало ставок ({p.bid_count}) — гарний шанс</i>")
    if is_low_priority(p, cfg):
        lines.append(f"🔻 <i>Низький пріоритет ({escape(p.currency_code)})</i>")
    lines.append(f"<b>{escape(p.title)}</b>")
    bids = f"📨 {p.bid_count} ставок"
    if p.bid_avg and p.bid_count:
        bids += f" (сер. {escape(p.currency_sign)}{p.bid_avg:,.0f})".replace(",", " ")
    lines.append(f"💰 {escape(p.budget_text())} · {kind} · {bids}")

    meta = [f"🕒 {_ago(p.time_submitted)}"]
    if p.payment_verified is True:
        meta.append("✅ оплата підтверджена")
    elif p.payment_verified is False:
        meta.append("⚠️ оплата не підтверджена")
    if p.owner_country:
        meta.append(f"📍 {escape(p.owner_country)}")
    lines.append(" · ".join(meta))
    if p.skills:
        lines.append("🏷 " + escape(", ".join(p.skills[:8])))

    lines.append("")
    if summary:
        lines += [f"🇺🇦 {escape(summary.uk)}", "", f"🇬🇧 {escape(summary.en)}"]
    else:  # the AI did not answer: show the start of the description instead
        lines.append(f"📝 {escape(_short(p.description))}")
    lines.append("")
    lines.append(f'🔗 <a href="{escape(p.url)}">Відкрити на Freelancer</a>')
    return "\n".join(lines)


def format_draft(p: Project, amount: float, period: int, text: str, note: str, status: str) -> str:
    head = {
        "draft": "✍️ <b>Чернетка ставки</b>",
        "sent": "✅ <b>Ставку подано</b>",
        "cancelled": "🚫 <b>Ставку скасовано</b>",
    }.get(status, "✍️ <b>Чернетка ставки</b>")
    lines = [
        head,
        f'<a href="{escape(p.url)}">{escape(p.title)}</a>',
        f"💰 Бюджет клієнта: {escape(p.budget_text())} · 📨 {p.bid_count} ставок",
        f"📌 Ваша ставка: <b>{escape(p.currency_sign)}{amount:g} {escape(p.currency_code)}</b>"
        + (" за годину" if p.type == "hourly" else "")
        + f" · строк <b>{period} дн.</b>",
    ]
    if note and status == "draft":
        lines.append(f"💡 <i>{escape(note)}</i>")
    lines += ["", escape(text)]
    return "\n".join(lines)
