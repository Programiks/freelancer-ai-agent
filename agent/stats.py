"""Statistics report and the remaining-bids estimate. Pure functions: easy to test, no Telegram or API here."""
from __future__ import annotations

import statistics
import time
from html import escape

ROWS = [  # (event kind, label)
    ("shown", "Показано нових"),
    ("touched", "Розглянуто"),
    ("talk", "Обговорено"),
    ("draft", "Чернеток"),
    ("bid", "Ставок (агент)"),
    ("bookmarked", "У закладки"),
    ("rejected", "Відхилено"),
]
QUOTA_HISTORY_DAYS = 40  # bids from this many days back are used to estimate the remaining bids


def bid_quota(
    bids: list[dict], package: dict, now: float, anchor: tuple[int, float] | None = None
) -> tuple[int, int, float] | None:
    """Remaining bids: (how many now, out of how many, seconds until the next one comes back).

    Freelancer does not return the remaining number, so it is simulated: at the start of the history
    the bids were full, each one comes back after time_bid_refreshed seconds, each placed bid takes one.
    anchor = (number, when): the exact number the owner saw on the website; the simulation continues from it.
    """
    limit = int(package.get("bid_limit") or 0)
    period = float(package.get("time_bid_refreshed") or 0) / float(package.get("bid_refresh_rate") or 1)
    if limit <= 0 or period <= 0:
        return None

    def run(quota: float, t: float, until: float) -> float:
        for b in sorted(bids, key=lambda x: x["time_submitted"]):
            if not t <= b["time_submitted"] < until:
                continue
            quota = min(limit, quota + (b["time_submitted"] - t) / period)  # bids restored since the last one
            quota = max(0.0, quota - 1)  # this bid used one
            t = b["time_submitted"]
        return min(limit, quota + (until - t) / period)

    quota, t = float(limit), now - QUOTA_HISTORY_DAYS * 86400
    if anchor and anchor[1] > t:
        guess = run(quota, t, anchor[1])
        # the whole number comes from the website; the fraction (progress to the next bid) from the model
        quota, t = min(limit, anchor[0] + (guess - int(guess + 1e-6))), anchor[1]
    quota = run(quota, t, now)
    have = int(quota + 1e-6)
    wait = 0.0 if have >= limit else (1 - (quota - have)) * period
    return have, limit, wait


def quota_line(q: tuple[int, int, float] | None, now: float) -> str:
    if not q:
        return ""
    have, limit, wait = q
    line = f"🎟 Ставок лишилось: <b>{have} з {limit}</b>"
    if have < limit:
        at = time.strftime("%d.%m о %H:%M", time.localtime(now + wait))
        line += f" · наступна через {_duration(wait)} ({at})"
    return line


def _duration(sec: float) -> str:
    h = sec / 3600
    if h < 1:
        return f"{sec / 60:.0f} хв"
    if h < 48:
        return f"{h:.0f} год"
    return f"{int(h // 24)} дн {int(h % 24)} год"


def day_start(now: float) -> int:
    t = time.localtime(now)
    return int(time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1)))


def bid_mark(b: dict) -> str:
    """🏆 won · ↩️ retracted · ⏳ project still open · ✖️ closed without me."""
    p = b.get("project") or {}
    if b.get("award_status") == "awarded" or b.get("frontend_bid_status") in ("in_progress", "complete"):
        return "🏆"
    if b.get("retracted"):
        return "↩️"
    if p.get("status") == "active" and p.get("frontend_project_status") == "open":
        return "⏳"
    return "✖️"


def _minutes(m: float) -> str:
    return f"{m:.0f} хв" if m < 120 else f"{m / 60:.1f} год"


def build(
    counts: dict[str, dict[str, int]], bids: list[dict], now: float, quota: str = "", winner_minutes: int = 0
) -> str:
    """counts: {'today'|'week'|'month': {kind: n}}; bids: my bids from Freelancer (newest first)."""
    week_ago, month_ago = now - 7 * 86400, now - 30 * 86400
    bids = [b for b in bids if b["time_submitted"] >= month_ago]
    periods = {
        "today": [b for b in bids if b["time_submitted"] >= day_start(now)],
        "week": [b for b in bids if b["time_submitted"] >= week_ago],
        "month": bids,
    }
    widths = (("today", 9), ("week", 6), ("month", 7))
    # a fixed-width table inside <pre>: Telegram shows it in a monospace font, so the columns line up
    lines = [f"{'':16}{'Сьогодні':>9}{'7 дн':>6}{'30 дн':>7}"]
    for key, label in ROWS:
        lines.append(f"{label:16}" + "".join(f"{counts[p].get(key, 0):>{w}}" for p, w in widths))
    lines.append(f"{'Ставок (усього)':16}" + "".join(f"{len(periods[p]):>{w}}" for p, w in widths))
    lines.append(f"{'Виграно':16}" + "".join(
        f"{sum(bid_mark(b) == '🏆' for b in periods[p]):>{w}}" for p, w in widths
    ))
    out = [
        "📊 <b>Статистика</b>",
        *([quota] if quota else []),
        f"<pre>{escape(chr(10).join(lines))}</pre>",
        "<i>«Ставок (усього)» — з Freelancer, разом із поданими прямо на сайті.</i>",
    ]

    # Speed matters: an early bid wins far more often. Median = typical value, not spoiled by one slow bid.
    delays = [
        (b["time_submitted"] - b["project"]["time_submitted"]) / 60
        for b in periods["week"]
        if (b.get("project") or {}).get("time_submitted")
    ]
    if delays:
        med = statistics.median(delays)
        line = f"\n⚡ <b>Швидкість</b> за 7 днів: ставка через {_minutes(med)} після публікації (медіана)."
        if winner_minutes:
            verdict = "✅ швидше" if med <= winner_minutes else "⚠️ повільніше"
            line += f"\n{verdict} за типового переможця (~{_minutes(winner_minutes)})."
        out.append(line)

    recent = periods["week"][:15]
    if recent:
        out.append("\n💼 <b>Ставки за 7 днів</b> (🏆 виграно · ⏳ відкритий · ✖️ закрито без вас):")
        for b in recent:
            p = b.get("project") or {}
            title = escape((p.get("title") or f"#{b['project_id']}")[:60])
            url = f"https://www.freelancer.com/projects/{p['seo_url']}" if p.get("seo_url") else ""
            sign = (p.get("currency") or {}).get("sign", "$")
            day = time.strftime("%d.%m", time.localtime(b["time_submitted"]))
            link = f'<a href="{url}">{title}</a>' if url else title
            out.append(f"{bid_mark(b)} {day} · {sign}{b['amount']:g} · {link}")

    out.append(f"\n<i>Оновлено {time.strftime('%d.%m %H:%M', time.localtime(now))}</i>")
    return "\n".join(out)
