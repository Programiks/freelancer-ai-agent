"""Choosing which new projects to post and formatting them as Telegram cards."""
from __future__ import annotations

import time
from html import escape

from .config import Config
from .freelancer import Project


def passes_filters(p: Project, cfg: Config) -> bool:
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
    """New projects that pass the filters, fewest bids first (an early bid has the best chance)."""
    items = new
    if first_run:  # on the very first run skip old projects instead of posting hundreds of them
        cutoff = time.time() - cfg.first_run_hours * 3600
        items = [p for p in items if p.time_submitted >= cutoff]
    items = [p for p in items if passes_filters(p, cfg)]
    items.sort(key=lambda p: (p.bid_count, -p.time_submitted))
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


def format_project(p: Project) -> str:
    """Card text in Telegram HTML. Everything from the client is escaped: it is untrusted input."""
    kind = "погодинна" if p.type == "hourly" else "фіксована ціна"
    lines = [f"<b>{escape(p.title)}</b>"]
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

    lines += ["", f"📝 {escape(_short(p.description))}", ""]
    lines.append(f'🔗 <a href="{escape(p.url)}">Відкрити на Freelancer</a>')
    return "\n".join(lines)
