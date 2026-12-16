"""Telegram bot: posts new projects as cards and places bids only after the owner confirms.

Main mode is a group with topics (tabs):
    🆕 Нові · 💬 Обговорення · 💼 Ставки · ⭐ Закладки · ❌ Відхилені
A card moves between tabs with its buttons. A plain channel or a group without topics also works:
then everything goes into one stream and only the buttons change.

Agent tab: "🤖 Агент" - talk to the agent in plain words (reports, pause, settings, wishes);
the AI acts through a fixed list of tools, see assistant.py.

Clients: "📨 Name · project" - a tab per Freelancer conversation with translation and a draft reply,
sent only after "✅ Надіслати клієнту" (see clients.py).

Discussion: "💬 Обговорити" -> the card moves to "💬 Обговорення" and every message there is a question
to the AI about that project (one project at a time) -> "🏁 Завершити" -> bookmark / reject / back to new.

Bid flow: "💼 Ставка" -> the card moves to "💼 Ставки" -> the AI writes a draft -> the owner edits it
-> "✅ Надіслати ставку" -> the bid is placed on Freelancer. Nothing is sent without that button.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
from dataclasses import replace
from html import escape

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, TelegramError
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

from . import digest, stats
from .config import DATA_DIR, Config
from .freelancer import FreelancerClient, FreelancerError, Project
from .assistant import SETTINGS, Assistant, show_value
from .clients import ClientChats
from .llm import make_llm
from .storage import Storage

log = logging.getLogger(__name__)

TOPICS = {  # key -> tab name
    "new": "🆕 Нові",
    "talk": "💬 Обговорення",
    "bids": "💼 Ставки",
    "bookmarks": "⭐ Закладки",
    "rejected": "❌ Відхилені",
    "stats": "📊 Статистика",
    "agent": "🤖 Агент",
}
HELP = (
    "Я шукаю на Freelancer.com нові проєкти за вашими скілами і ключовими словами (FILTER_KEYWORDS у .env) "
    "з коротким резюме українською й англійською. Кожен проєкт показую один раз.\n\n"
    "Вкладки: 🆕 Нові · 💬 Обговорення · 💼 Ставки · ⭐ Закладки · ❌ Відхилені (видаляються самі) · "
    "📊 Статистика · 🤖 Агент (пишіть агенту що завгодно: звіти, пауза, налаштування, побажання) · "
    "📨 Ім'я клієнта (окрема вкладка на кожну розмову: переклад, чернетка відповіді, ✅ Надіслати).\n"
    "Кнопки під карткою: 💼 Ставка · 💬 Обговорити · ⭐ Закладка · ❌ Відхилити.\n"
    "В обговоренні просто пишіть або надсилайте голосові: чи варто брати, скільки просити, що спитати в клієнта.\n"
    "Ставку подаю тільки після вашого «✅ Надіслати ставку».\n\n"
    "/search — шукати зараз · /stats — статистика і скільки ставок лишилось · /status — стан агента · "
    "/stop — скасувати очікування правки"
)
AGENT_HELLO = (
    "🤖 Привіт! Це пульт керування агентом. Пишіть або говоріть звичайними словами, наприклад:\n\n"
    "- «зроби звіт за тиждень»\n"
    "- «переглянь мої останні ставки: де є шанс?»\n"
    "- «у мене лишилось 47 ставок»\n"
    "- «шукай кожні 10 хвилин» або «мінімальний бюджет 50 доларів»\n"
    "- «постав пошук на паузу до ранку»\n"
    "- «запам'ятай: у заявках завжди згадуй досвід з MT5»\n\n"
    "Налаштування змінюю тільки після вашої кнопки ✅. Ставки — лише через картки, як і раніше.\n"
    "Якщо попросите те, чого я ще не вмію, запишу це як ідею для доопрацювання."
)
PROMPTS = {  # what the bot asks after an edit button; the owner's next message is the answer
    "edit": "✏️ Надішліть новий текст заявки повністю.",
    "money": "💲 Надішліть суму і строк у днях, наприклад: 250 5",
    "regen": "🔄 Що змінити? Наприклад «коротше, наголоси на MT5», або «-», щоб просто переписати.",
    "quota": "🎟 Скільки ставок зараз показує Freelancer (Insights → Bids)? Надішліть число, наприклад: 12",
}


def stats_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[
            InlineKeyboardButton("🔄 Оновити", callback_data="stats:0"),
            InlineKeyboardButton("✏️ Виправити залишок", callback_data="quota:0"),
        ]]
    )
MAX_TG = 4000  # Telegram's message limit is 4096


# ---------- keyboards ----------
def card_keyboard(pid: int, place: str = "new") -> InlineKeyboardMarkup | None:
    """The buttons depend on the tab the card is in."""
    if place == "bids":  # all actions are under the draft there
        return None
    if place == "talk":
        return talk_keyboard(pid)
    if place == "rejected":
        return InlineKeyboardMarkup([[InlineKeyboardButton("↩️ Повернути", callback_data=f"unrej:{pid}")]])
    second = (
        InlineKeyboardButton("☆ Прибрати із закладок", callback_data=f"unfav:{pid}")
        if place == "bookmarks"
        else InlineKeyboardButton("⭐ Закладка", callback_data=f"fav:{pid}")
    )
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("💼 Ставка", callback_data=f"bid:{pid}"),
                InlineKeyboardButton("💬 Обговорити", callback_data=f"talk:{pid}"),
            ],
            [second, InlineKeyboardButton("❌ Відхилити", callback_data=f"rej:{pid}")],
        ]
    )


def talk_keyboard(pid: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[
            InlineKeyboardButton("💼 Ставка", callback_data=f"bid:{pid}"),
            InlineKeyboardButton("🏁 Завершити обговорення", callback_data=f"end:{pid}"),
        ]]
    )


def verdict_keyboard(pid: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[
            InlineKeyboardButton("⭐ У закладки", callback_data=f"endfav:{pid}"),
            InlineKeyboardButton("❌ Відхилити", callback_data=f"endrej:{pid}"),
            InlineKeyboardButton("🆕 Назад у нові", callback_data=f"endnew:{pid}"),
        ]]
    )


def draft_keyboard(pid: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("✅ Надіслати ставку", callback_data=f"send:{pid}")],
            [
                InlineKeyboardButton("✏️ Текст", callback_data=f"edit:{pid}"),
                InlineKeyboardButton("💲 Сума/строк", callback_data=f"money:{pid}"),
            ],
            [
                InlineKeyboardButton("🔄 Переписати", callback_data=f"regen:{pid}"),
                InlineKeyboardButton("🚫 Скасувати", callback_data=f"cancel:{pid}"),
            ],
        ]
    )


class Agent:
    """Everything the bot needs in one place: settings, Freelancer client, AI and the database."""

    def __init__(self, cfg: Config):
        self.fl = FreelancerClient(cfg.freelancer_token)
        self.db = Storage(DATA_DIR / "agent.db")
        self.cfg = self._with_overrides(cfg)  # .env + what was changed in the "🤖 Агент" tab
        self.assistant = Assistant(self)
        self.clients = ClientChats(self)
        self.proposals: dict[int, tuple[str, object]] = {}  # settings changes waiting for ✅ / ❌
        self.job_queue = None  # to reschedule the search when its interval changes
        self.llm = make_llm(cfg)  # Claude first, Gemini as the fallback
        self.skills: list[int] = []
        self.self_id: int | None = None  # my Freelancer user ID: needed to place bids
        self.pending: tuple[str, int] | None = None  # (edit|money|regen, project): waiting for the owner's text
        self.last_run = "ще не було"
        self.hub_id: int | str = cfg.telegram_channel  # replaced by the numeric chat ID on start
        self.forum = False  # a group with topics?
        self._lock = asyncio.Lock()  # two searches at once would post the same project twice
        self._topic_lock = asyncio.Lock()  # two cards at once must not create the same tab twice

    # ---------- settings from the "🤖 Агент" tab ----------
    def _overrides(self) -> dict:
        raw = self.db.get_meta("settings")
        return {k: v for k, v in (json.loads(raw) if raw else {}).items() if k in SETTINGS}

    def _with_overrides(self, cfg: Config) -> Config:
        # Config is frozen (immutable): replace() makes a new copy with the changed fields
        return replace(cfg, **self._overrides())

    def apply_setting(self, name: str, value) -> None:
        """Called only after the owner pressed ✅. Saved in the database, so a restart keeps it."""
        self.db.set_meta("settings", json.dumps(self._overrides() | {name: value}, ensure_ascii=False))
        self.cfg = replace(self.cfg, **{name: value})
        log.info("Setting changed: %s = %s", name, value)
        if name == "poll_minutes" and self.job_queue:  # the timer has to be re-created with the new interval
            for job in self.job_queue.get_jobs_by_name("search"):
                job.schedule_removal()
            self.job_queue.run_repeating(scheduled_search, interval=value * 60, first=value * 60, name="search")

    def wishes(self) -> list[str]:
        raw = self.db.get_meta("wishes")
        return json.loads(raw) if raw else []

    def paused_until(self) -> int | None:
        """None = search runs; 0 = paused until resumed; otherwise paused until this time."""
        raw = self.db.get_meta("paused_until")
        if not raw:
            return None
        until = int(raw)
        if until and until <= time.time():  # the pause is over
            self.db.set_meta("paused_until", "")
            return None
        return until

    async def assistant_turn(self, bot, chat_id: int, thread: int | None, text: str) -> None:
        """A message in the "🤖 Агент" tab: the answer, plus a ✅ / ❌ pair for every proposed change."""
        await bot.send_chat_action(chat_id, "typing", message_thread_id=thread)
        answer, proposals = await self.assistant.reply(bot, text)
        rows = []
        for name, value in proposals:
            key = int(time.time() * 1000) % 1_000_000_000 + len(self.proposals)  # a unique number for the button
            self.proposals[key] = (name, value)
            rows.append([
                InlineKeyboardButton(f"✅ {SETTINGS[name].title}: {show_value(value)}"[:60], callback_data=f"aset:{key}"),
                InlineKeyboardButton("❌", callback_data=f"ano:{key}"),
            ])
        await self.say(bot, "agent", chat_id, thread, answer,
                       reply_markup=InlineKeyboardMarkup(rows) if rows else None)

    # ---------- start ----------
    async def setup(self, bot) -> None:
        chat = await bot.get_chat(self.cfg.telegram_channel)
        self.hub_id = chat.id
        self.forum = bool(getattr(chat, "is_forum", False))
        log.info("Telegram: %s, mode: %s", chat.title, "tabs" if self.forum else "one stream")
        if self.forum:
            for key in TOPICS:
                await self.topic(bot, key)
            if not self.db.get_meta("agent_hello"):  # a short guide, once
                await self.send_to_tab(bot, "agent", AGENT_HELLO)
                self.db.set_meta("agent_hello", "1")

    async def load_skills(self) -> None:
        # httpx is synchronous: run it in a thread so the bot keeps answering meanwhile
        me = await asyncio.to_thread(self.fl.get_self)
        self.self_id = int(me["id"])
        self.skills = sorted(int(j["id"]) for j in me.get("jobs") or [])
        log.info("Freelancer: %s, profile skills: %d", me.get("username"), len(self.skills))

    # ---------- tabs ----------
    async def topic(self, bot, key: str, recreate: bool = False) -> int | None:
        """The tab's thread ID; creates the tab if needed. None = the main chat (or no tabs at all)."""
        if not self.forum:
            return None
        if key == "new":
            # "New" lives in the group's built-in General topic: it cannot be deleted, so we rename it once
            if self.db.get_meta("general_ready") not in ("1", "2"):
                # General may be closed or hidden in the group settings: then the cards would not show
                for call in (bot.reopen_general_forum_topic, bot.unhide_general_forum_topic):
                    with contextlib.suppress(TelegramError):
                        await call(self.hub_id)
                with contextlib.suppress(TelegramError):
                    await bot.edit_general_forum_topic(self.hub_id, TOPICS["new"])
                self.db.set_meta("general_ready", "1")
            return None  # a message without a thread ID goes to General
        async with self._topic_lock:
            saved = self.db.get_meta(f"topic:{key}")
            if saved and not recreate:
                return int(saved)
            t = await bot.create_forum_topic(self.hub_id, TOPICS[key])
            self.db.set_meta(f"topic:{key}", str(t.message_thread_id))
            log.info("Tab created: %s", TOPICS[key])
            return t.message_thread_id

    async def send_to_tab(self, bot, key: str, text: str, **kw) -> Message:
        """Send into a tab; if the owner deleted the tab by hand, create it again."""
        thread = await self.topic(bot, key)
        try:
            return await self._send(bot, thread, text, **kw)
        except BadRequest as exc:
            if not self.forum or "thread" not in str(exc).lower():
                raise
            return await self._send(bot, await self.topic(bot, key, recreate=True), text, **kw)

    async def say(self, bot, key: str, chat_id: int, thread: int | None, text: str, **kw) -> Message:
        """With tabs: into tab `key`. Without tabs: right where the owner pressed or wrote."""
        if self.forum:
            return await self.send_to_tab(bot, key, text, **kw)
        return await bot.send_message(
            chat_id, text[:MAX_TG], message_thread_id=thread, disable_web_page_preview=True, **kw
        )

    async def _send(self, bot, thread: int | None, text: str, **kw) -> Message:
        return await bot.send_message(
            self.hub_id, text[:MAX_TG], message_thread_id=thread, disable_web_page_preview=True, **kw
        )

    async def post_card(self, bot, pid: int, place: str, notify: bool = True) -> Message:
        """The project's card in tab `place`. The card text is saved at the first post and reused."""
        text = self.db.get_meta(f"post:{pid}") or digest.format_project(await self.project(pid), None, self.cfg)
        if place == "rejected":
            text = "❌ " + text
        msg = await self.send_to_tab(
            bot, place, text, parse_mode=ParseMode.HTML,
            disable_notification=not notify, reply_markup=card_keyboard(pid, place),
        )
        self.db.set_message(pid, msg.message_id)
        self.db.set_meta(f"place:{pid}", place)
        return msg

    async def move_card(self, bot, card: Message, pid: int, place: str) -> None:
        """Bots cannot move messages: post the card in the new tab and delete the old one."""
        if not self.forum:  # one stream: only the buttons change
            if place == "rejected":
                p = await self.project(pid)
                await card.edit_text(f"❌ <s>{escape(p.title)}</s>", parse_mode=ParseMode.HTML)
            else:
                await card.edit_reply_markup(card_keyboard(pid, place))
            return
        await self.post_card(bot, pid, place, notify=False)
        try:
            await card.delete()
        except TelegramError:  # no right to delete: at least remove the buttons
            await card.edit_reply_markup(None)

    def message_link(self, message_id: int, thread: int | None) -> str:
        """A link that opens a message (and its tab) in the group: bots cannot switch your tab themselves."""
        internal = str(self.hub_id).removeprefix("-100")
        return f"https://t.me/c/{internal}/{thread}/{message_id}" if thread else f"https://t.me/c/{internal}/{message_id}"

    async def cleanup_rejected(self, bot) -> int:
        """Deletes cards that have been in the rejected tab longer than REJECTED_KEEP_DAYS."""
        days = self.cfg.rejected_keep_days
        if days <= 0 or not self.forum:
            return 0
        cards = self.db.rejected_cards()
        border = time.time() - days * 86400
        old = [(pid, mid) for pid, mid, at in cards if at < border]
        if not old:
            return 0
        too_old = False  # Telegram does not let bots delete messages older than 48 hours
        for pid, mid in old:
            try:
                await bot.delete_message(self.hub_id, mid)
            except TelegramError:
                too_old = True
            self.db.drop_card(pid)
        if too_old:
            # Workaround: a whole tab can be deleted whatever the age of its messages.
            # Delete the tab, create it again and re-post the cards that are still young enough.
            keep = [pid for pid, _, at in cards if at >= border]
            saved = self.db.get_meta("topic:rejected")
            if saved:
                with contextlib.suppress(TelegramError):
                    await bot.delete_forum_topic(self.hub_id, int(saved))
            await self.topic(bot, "rejected", recreate=True)
            for pid in keep:
                await self.post_card(bot, pid, "rejected", notify=False)
        log.info("Rejected tab: %d old cards removed", len(old))
        return len(old)

    # ---------- statistics ----------
    async def my_bids(self) -> list[dict]:
        if self.self_id is None:
            await self.load_skills()
        since = int(time.time() - stats.QUOTA_HISTORY_DAYS * 86400)
        return await asyncio.to_thread(self.fl.my_bids, self.self_id, since)

    async def quota_line(self, bids: list[dict] | None = None) -> str:
        """"🎟 Ставок лишилось: N з M · наступна через …" (empty if it cannot be calculated)."""
        try:
            bids = await self.my_bids() if bids is None else bids
            package = await asyncio.to_thread(self.fl.membership)
            saved = self.db.get_meta("quota_anchor")  # "12|1797275870": the number from the website and when
            anchor = (int(saved.split("|")[0]), float(saved.split("|")[1])) if saved else None
            now = time.time()
            return stats.quota_line(stats.bid_quota(bids, package, now, anchor), now)
        except FreelancerError as exc:  # statistics must never break a draft
            log.warning("Remaining bids: %s", exc)
            return ""

    async def stats_text(self) -> str:
        now = time.time()
        counts = {
            "today": self.db.event_counts(stats.day_start(now)),
            "week": self.db.event_counts(int(now - 7 * 86400)),
            "month": self.db.event_counts(int(now - 30 * 86400)),
        }
        bids = await self.my_bids()
        return stats.build(counts, bids, now, await self.quota_line(bids), self.cfg.winner_minutes)

    async def refresh_stats(self, bot) -> None:
        """One message in "📊 Статистика" that is edited in place, not a new message every time."""
        if not self.forum:
            return
        kw = dict(parse_mode=ParseMode.HTML, disable_web_page_preview=True, reply_markup=stats_keyboard())
        text = await self.stats_text()
        saved = self.db.get_meta("stats_msg")
        if saved:
            try:
                await bot.edit_message_text(text, chat_id=self.hub_id, message_id=int(saved), **kw)
                return
            except BadRequest as exc:
                if "not modified" in str(exc).lower():  # nothing changed: Telegram refuses the same text
                    return
                log.info("Statistics: a new message (%s)", exc)  # the old one was deleted
        kw.pop("disable_web_page_preview")  # send_to_tab sets it itself
        msg = await self.send_to_tab(bot, "stats", text, disable_notification=True, **kw)
        self.db.set_meta("stats_msg", str(msg.message_id))

    # ---------- discussion ----------
    def active_talk(self) -> int | None:
        """The project being discussed now (one at a time, so it is always clear what a message is about)."""
        value = self.db.get_meta("active_talk")
        return int(value) if value else None

    def set_active_talk(self, pid: int | None) -> None:
        self.db.set_meta("active_talk", str(pid) if pid else "")

    def talk_history(self, pid: int) -> list[list[str]]:
        """[[role, text], ...] kept in the database, so a restart does not wipe the conversation."""
        return json.loads(self.db.get_meta(f"talk:{pid}") or "[]")

    async def start_talk(self, bot, card: Message, pid: int) -> str | None:
        """Returns a warning if the discussion cannot start."""
        active = self.active_talk()
        if active == pid:
            return "Цей проєкт уже обговорюємо."
        if active:
            other = await self.project(active)
            return f"Уже обговорюємо «{other.title[:80]}». Спочатку завершіть його кнопкою 🏁."
        self.set_active_talk(pid)
        self.db.log_event(pid, "talk")
        await self.move_card(bot, card, pid, "talk")
        await self.say(
            bot, "talk", card.chat_id, _thread(card),
            "💬 Питайте що завгодно: чи варто брати, скільки просити, що спитати в клієнта, як реалізувати.\n"
            + ("Просто пишіть у цій вкладці." if self.forum else "Просто пишіть сюди, поки не натиснете 🏁."),
        )
        return None

    async def discuss(self, bot, pid: int, chat_id: int, thread: int | None, text: str) -> None:
        p = await self.project(pid)
        history = self.talk_history(pid)
        await bot.send_chat_action(chat_id, "typing", message_thread_id=thread)
        self.llm.wishes = self.wishes()
        answer = await asyncio.to_thread(self.llm.chat, p, history, text)
        history += [["me", text], ["ai", answer]]
        self.db.set_meta(f"talk:{pid}", json.dumps(history[-30:], ensure_ascii=False))
        await self.say(bot, "talk", chat_id, thread, answer, reply_markup=talk_keyboard(pid))

    async def end_talk(self, bot, pid: int, place: str) -> None:
        """Close the discussion and put the card into `place` (bookmarks / rejected / new)."""
        self.set_active_talk(None)
        self.db.set_meta(f"talk:{pid}", "")
        mid = self.db.get_message_id(pid)
        if self.forum:
            if mid:
                with contextlib.suppress(TelegramError):
                    await bot.delete_message(self.hub_id, mid)
            await self.post_card(bot, pid, place, notify=False)
        elif mid:  # one stream: the card stays, only its buttons change
            with contextlib.suppress(TelegramError):
                await bot.edit_message_reply_markup(self.hub_id, mid, reply_markup=card_keyboard(pid, place))

    # ---------- search ----------
    async def search(self, bot) -> str:
        async with self._lock:
            if not self.skills:
                await self.load_skills()
            # Separate requests, so the many Python/PHP projects do not push the niche ones out
            # of the 100 newest results; the keyword filter then drops what is not relevant.
            groups = [g for g in (self.cfg.extra_skill_ids, self.skills, self.cfg.trading_skill_ids) if g]
            by_id: dict[int, Project] = {}
            for ids in groups:
                for p in await asyncio.to_thread(self.fl.active_projects, ids, 100):
                    by_id[p.id] = p
            projects = list(by_id.values())
            new = self.db.unseen(projects)
            first_run = self.db.get_meta("initialized") is None
            chosen = digest.select(new, self.cfg, first_run)
            summaries: dict = {}
            for i in range(0, len(chosen), 10):  # summaries in batches of 10 projects
                summaries.update(await asyncio.to_thread(self.llm.summarize, chosen[i : i + 10]))

            # all new projects count as seen, even filtered out ones: they will not come back.
            # Saved before posting, because the buttons need the project from the database.
            self.db.mark_seen(new)
            sent, failed = 0, set()
            for p in chosen:
                low = digest.is_low_priority(p, self.cfg) and not digest.is_hot(p, self.cfg)
                self.db.set_meta(f"post:{p.id}", digest.format_project(p, summaries.get(p.id), self.cfg))
                for attempt in range(3):  # a network hiccup must not lose a project
                    try:
                        await self.post_card(bot, p.id, "new", notify=not low)  # low priority arrives silently
                        self.db.log_event(p.id, "shown")
                        sent += 1
                        break
                    except TelegramError as exc:
                        log.warning("Project %s, attempt %d: %s", p.id, attempt + 1, exc)
                        await asyncio.sleep(5)
                else:
                    failed.add(p.id)
                await asyncio.sleep(1.5)  # Telegram limits how fast a bot may post to one chat
            if failed:  # not seen after all: the next search tries them again
                self.db.forget(failed)
                log.error("%d project(s) were not sent, will retry on the next search", len(failed))

            self.db.set_meta("initialized", "1")
            self.last_run = f"знайдено {len(projects)}, нових {len(new)}, надіслано {sent}"
            log.info("Search: %s", self.last_run)
            return self.last_run

    # ---------- bids ----------
    async def project(self, project_id: int) -> Project:
        return self.db.get_project(project_id) or await asyncio.to_thread(self.fl.get_project, project_id)

    async def make_draft(self, pid: int, extra: str = "") -> None:
        p = await self.project(pid)
        history = self.talk_history(pid)
        if history:  # what we agreed in the discussion goes into the draft
            extra = (extra + "\n\n" if extra else "") + "Take into account our discussion of this project:\n" + "\n".join(
                f"{'FREELANCER' if role == 'me' else 'ASSISTANT'}: {text}" for role, text in history[-8:]
            )
        self.llm.wishes = self.wishes()
        draft = await asyncio.to_thread(self.llm.draft_bid, p, self.cfg.default_bid_period, extra)
        self.db.save_draft(p.id, draft.amount, draft.period_days, draft.text, draft.note_uk)
        self.db.log_event(p.id, "draft")

    async def draft_text(self, pid: int) -> str:
        p, d = await self.project(pid), self.db.get_draft(pid)
        return digest.format_draft(p, d["amount"], d["period"], d["text"], d["note"], d["status"])

    async def show_draft(self, bot, pid: int, chat_id: int, thread: int | None) -> None:
        """In tab mode the draft always goes to "💼 Ставки". Below it: how many bids are left."""
        text, quota = await self.draft_text(pid), await self.quota_line()
        await self.say(
            bot, "bids", chat_id, thread, f"{text}\n\n{quota}" if quota else text,
            parse_mode=ParseMode.HTML, reply_markup=draft_keyboard(pid),
        )

    async def place_bid(self, pid: int) -> str:
        d = self.db.get_draft(pid)
        if not d or d["status"] != "draft":  # a second press must not place a second bid
            return "Чернетки немає або ставку вже оброблено."
        if self.self_id is None:
            await self.load_skills()
        result = await asyncio.to_thread(self.fl.place_bid, pid, self.self_id, d["amount"], d["period"], d["text"])
        self.db.update_draft(pid, status="sent", bid_id=result.get("id"))
        log.info("Bid placed on project %s", pid)
        return "Ставку подано ✅"

    async def after_bid_sent(self, bot, pid: int) -> None:
        """The bid is placed: the project lives only in "💼 Ставки", its card elsewhere is removed."""
        self.db.set_status(pid, "bid")
        self.db.log_event(pid, "bid")
        self.db.set_meta(f"talk:{pid}", "")  # the discussion has done its job
        if not self.forum or self.db.get_meta(f"place:{pid}") == "bids":
            return
        mid = self.db.get_message_id(pid)
        if mid:
            with contextlib.suppress(TelegramError):
                await bot.delete_message(self.hub_id, mid)
            self.db.drop_card(pid)

    async def apply_pending(self, bot, chat_id: int, thread: int | None, text: str) -> None:
        """The owner's answer after ✏️ / 💲 / 🔄 / 🎟."""
        action, pid = self.pending
        self.pending = None
        if action == "quota":
            nums = re.findall(r"\d+", text)
            if not nums:
                self.pending = (action, pid)
                await bot.send_message(chat_id, "Не бачу числа. Надішліть, наприклад: 12", message_thread_id=thread)
                return
            # the exact number from the website and when it was true: the estimate continues from here
            self.db.set_meta("quota_anchor", f"{int(nums[0])}|{time.time()}")
            await bot.send_message(chat_id, "Запам'ятав ✅\n" + await self.quota_line(), message_thread_id=thread,
                                   parse_mode=ParseMode.HTML)
            await self.refresh_stats(bot)
            return
        d = self.db.get_draft(pid)
        if not d or d["status"] != "draft":
            await bot.send_message(chat_id, "Ця чернетка вже неактивна.", message_thread_id=thread)
            return
        if action == "edit":
            self.db.update_draft(pid, text=text)
        elif action == "money":
            nums = re.findall(r"\d+(?:[.,]\d+)?", text)
            if not nums:
                self.pending = (action, pid)  # ask again
                await bot.send_message(chat_id, "Не бачу числа. Приклад: 250 5", message_thread_id=thread)
                return
            fields = {"amount": float(nums[0].replace(",", ".")), "note": ""}  # the AI's note was about the old price
            if len(nums) > 1:
                fields["period"] = int(float(nums[1].replace(",", ".")))
            self.db.update_draft(pid, **fields)
        elif action == "regen":
            await bot.send_chat_action(chat_id, "typing", message_thread_id=thread)
            await self.make_draft(pid, extra="" if text.strip() == "-" else text)
        await self.show_draft(bot, pid, chat_id, thread)


# ---------- Telegram handlers ----------
def _agent(context: ContextTypes.DEFAULT_TYPE) -> Agent:
    return context.application.bot_data["agent"]


def _is_owner(agent: Agent, update: Update) -> bool:
    user = update.effective_user
    return bool(user and agent.cfg.owner_id and user.id == agent.cfg.owner_id)


def _thread(msg: Message) -> int | None:
    return msg.message_thread_id if msg.is_topic_message else None


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    agent = _agent(context)
    uid = update.effective_user.id
    if not agent.cfg.owner_id:
        text = f"Ваш Telegram ID: {uid}\nВпишіть його в .env як TELEGRAM_OWNER_ID.\n\n{HELP}"
    elif uid != agent.cfg.owner_id:
        text = "Цей бот приватний."
    else:
        text = HELP
    await update.effective_message.reply_text(text)


async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """The report right here (in tab mode it is also kept up to date in "📊 Статистика")."""
    agent = _agent(context)
    if not _is_owner(agent, update):
        return
    try:
        text = await agent.stats_text()
    except FreelancerError as exc:
        text = f"Помилка: {exc}"
    await update.effective_message.reply_text(
        text, parse_mode=ParseMode.HTML, disable_web_page_preview=True, reply_markup=stats_keyboard()
    )


async def cmd_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    agent = _agent(context)
    if not _is_owner(agent, update):  # only the owner may control the bot
        return
    await update.effective_message.reply_text("Шукаю…")
    try:
        result = await agent.search(context.bot)
    except FreelancerError as exc:
        result = f"Помилка: {exc}"
    await update.effective_message.reply_text(result)


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    agent = _agent(context)
    if not _is_owner(agent, update):
        return
    await update.effective_message.reply_text(
        f"Останній пошук: {agent.last_run}\nІнтервал: {agent.cfg.poll_minutes} хв\n"
        f"Режим: {'група з вкладками' if agent.forum else 'одна стрічка'}"
    )


async def cmd_stop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    agent = _agent(context)
    if not _is_owner(agent, update):
        return
    had, agent.pending = agent.pending, None
    await update.effective_message.reply_text("Готово, нічого не очікую." if had else "Зараз нічого не очікую.")


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    agent = _agent(context)
    query = update.callback_query
    m = re.fullmatch(
        r"(bid|send|edit|money|regen|cancel|rej|unrej|fav|unfav|talk|end|endfav|endrej|endnew|stats|quota|aset|ano|csend|cskip):(\d+)",
        query.data or "",
    )
    if not m:
        await query.answer()
        return
    if not _is_owner(agent, update):  # anyone in a group can press a button: only the owner may act
        await query.answer("Цими кнопками може користуватися тільки власник агента.", show_alert=True)
        return
    action, pid = m.group(1), int(m.group(2))
    msg = query.message
    chat_id, thread = msg.chat_id, _thread(msg)
    bot = context.bot
    try:
        if action == "csend":
            await query.answer("Надсилаю клієнту…")
            text = await agent.clients.send_reply(pid)
            with contextlib.suppress(TelegramError):
                await query.edit_message_reply_markup(None)
            await bot.send_message(
                chat_id, f"✅ Надіслано клієнту:\n\n{text}" if text else "Чернетки вже немає (надіслано або скасовано).",
                message_thread_id=thread, disable_notification=True,
            )
            return

        if action == "cskip":
            agent.clients.skip_reply(pid)
            await query.answer("Не надсилаю")
            with contextlib.suppress(TelegramError):
                await query.edit_message_reply_markup(None)
            return

        if action in ("aset", "ano"):
            proposal = agent.proposals.pop(pid, None)
            if proposal is None:  # e.g. the bot was restarted: pending proposals live in memory only
                await query.answer("Ця пропозиція вже неактуальна.", show_alert=True)
                return
            name, value = proposal
            if action == "aset":
                agent.apply_setting(name, value)
                await query.answer("Змінено ✅")
                note = f"✅ Змінено: {SETTINGS[name].title} → {show_value(value)}"
            else:
                await query.answer("Скасовано")
                note = f"❌ Не змінюю: {SETTINGS[name].title}"
            agent.assistant.remember("ai", note)  # so the AI knows in the next answer what was confirmed
            await bot.send_message(chat_id, note, message_thread_id=thread, disable_notification=True)
            # remove the pressed pair of buttons, keep the others
            rows = [r for r in (msg.reply_markup.inline_keyboard if msg.reply_markup else [])
                    if not any(b.callback_data in (f"aset:{pid}", f"ano:{pid}") for b in r)]
            with contextlib.suppress(TelegramError):
                await query.edit_message_reply_markup(InlineKeyboardMarkup(rows) if rows else None)
            return

        if action == "bid":
            d = agent.db.get_draft(pid)
            if d and d["status"] == "sent":
                await query.answer("На цей проєкт ставку вже подано.", show_alert=True)
                return
            from_talk = agent.active_talk() == pid
            if from_talk:  # the discussion ends, but what was said goes into the draft
                agent.set_active_talk(None)
            bids_thread = await agent.topic(bot, "bids")
            if agent.forum and thread != bids_thread:
                # a bid has started: from any tab the project moves to "💼 Ставки"
                await query.answer("Переношу у «💼 Ставки»…")
                old_card = agent.db.get_message_id(pid)  # the button may be under an AI answer, not the card
                card = await agent.post_card(bot, pid, "bids", notify=False)
                if old_card:
                    with contextlib.suppress(TelegramError):
                        await bot.delete_message(chat_id, old_card)
                # the bot cannot switch your tab, so it gives a button that opens the project there
                note = await bot.send_message(
                    chat_id, "💼 Проєкт у вкладці «Ставки», там готується чернетка.",
                    message_thread_id=thread, disable_notification=True,
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(
                        "➡️ Перейти до ставки", url=agent.message_link(card.message_id, bids_thread))]]),
                )
                if not from_talk:  # in New/Bookmarks the hint disappears by itself; in the discussion it stays
                    context.job_queue.run_once(_delete_later, 120, data=(chat_id, note.message_id))
            else:
                await query.answer("Готую чернетку…")
            await bot.send_chat_action(chat_id, "typing", message_thread_id=bids_thread or thread)
            await agent.make_draft(pid)
            await agent.show_draft(bot, pid, chat_id, thread)

        elif action == "send":
            await query.answer("Подаю ставку…")
            result = await agent.place_bid(pid)
            if (agent.db.get_draft(pid) or {"status": ""})["status"] == "sent":
                await agent.after_bid_sent(bot, pid)
            await query.edit_message_text(  # the draft turns into "✅ Ставку подано" without buttons
                await agent.draft_text(pid), parse_mode=ParseMode.HTML, disable_web_page_preview=True
            )
            quota = await agent.quota_line() if "✅" in result else ""
            await bot.send_message(chat_id, f"{result}\n{quota}".strip(), message_thread_id=thread,
                                   parse_mode=ParseMode.HTML)
            if "✅" in result:
                await agent.refresh_stats(bot)

        elif action == "cancel":
            agent.db.update_draft(pid, status="cancelled")
            agent.pending = None
            if agent.forum:
                # changed my mind: the draft and the card leave "Ставки", the project returns to "Нові"
                await query.answer("Скасовано, проєкт повернуто в «🆕 Нові»")
                card_in_bids = agent.db.get_message_id(pid)
                await agent.move_card(bot, msg, pid, "new")  # card -> "Нові", the draft message is deleted
                if card_in_bids:
                    with contextlib.suppress(TelegramError):
                        await bot.delete_message(agent.hub_id, card_in_bids)
            else:
                await query.answer("Скасовано")
                await query.edit_message_text(
                    await agent.draft_text(pid), parse_mode=ParseMode.HTML, disable_web_page_preview=True
                )

        elif action == "stats":
            await query.answer("Оновлюю…")
            await agent.refresh_stats(bot)

        elif action in ("edit", "money", "regen", "quota"):  # wait for the owner's next message
            agent.pending = (action, pid)
            await query.answer()
            await bot.send_message(chat_id, PROMPTS[action], message_thread_id=thread)

        elif action == "rej":
            agent.db.set_status(pid, "rejected")
            agent.db.log_event(pid, "rejected")
            await query.answer("Відхилено" + (" → «❌ Відхилені»" if agent.forum else ""))
            await agent.move_card(bot, msg, pid, "rejected")

        elif action in ("unrej", "unfav"):
            agent.db.set_status(pid, "")
            await query.answer("Повернуто в «🆕 Нові»")
            await agent.move_card(bot, msg, pid, "new")

        elif action == "talk":
            warning = await agent.start_talk(bot, msg, pid)
            if warning:
                await query.answer(warning, show_alert=True)
            else:
                await query.answer("Проєкт у вкладці «💬 Обговорення»" if agent.forum else "Обговорюємо")

        elif action == "end":
            await query.answer()
            p = await agent.project(pid)
            await bot.send_message(
                chat_id, f"🏁 Завершуємо обговорення «{escape(p.title)}». Яке рішення?",
                message_thread_id=thread, parse_mode=ParseMode.HTML, reply_markup=verdict_keyboard(pid),
            )

        elif action in ("endfav", "endrej", "endnew"):
            place = {"endfav": "bookmarks", "endrej": "rejected", "endnew": "new"}[action]
            agent.db.set_status(pid, {"bookmarks": "bookmarked", "rejected": "rejected", "new": ""}[place])
            if place != "new":
                agent.db.log_event(pid, {"bookmarks": "bookmarked", "rejected": "rejected"}[place])
            await query.answer("Готово")
            await agent.end_talk(bot, pid, place)
            await query.edit_message_text(f"🏁 Обговорення завершено → {TOPICS[place]}. Можна брати наступний проєкт.")

        elif action == "fav":
            agent.db.set_status(pid, "bookmarked")
            agent.db.log_event(pid, "bookmarked")
            await query.answer("⭐ Додано в закладки")
            await agent.move_card(bot, msg, pid, "bookmarks")

    except FreelancerError as exc:
        await bot.send_message(chat_id, f"❌ Freelancer відмовив: {exc}", message_thread_id=thread)
    except RuntimeError as exc:  # the AI did not answer
        await bot.send_message(chat_id, f"❌ {exc}", message_thread_id=thread)
    except TelegramError as exc:
        log.error("Telegram: %s", exc)


async def _route(agent: Agent, bot, msg: Message) -> str | None:
    """Who should get the owner's words: "client" (a conversation tab), "pending" (an edit answer),
    "talk" (the discussion), "agent" (the "🤖 Агент" tab) or None (your own notes in other tabs are ignored)."""
    if agent.forum and _thread(msg) and agent.db.chat_by_topic(_thread(msg)):
        return "client"
    if agent.pending is not None:
        return "pending"
    if not agent.forum:  # one stream: the discussion if there is one, otherwise the agent
        return "talk" if agent.active_talk() else "agent"
    thread = _thread(msg)
    if thread == await agent.topic(bot, "agent"):
        return "agent"
    if thread == await agent.topic(bot, "talk") and agent.active_talk():
        return "talk"
    return None


async def _handle_owner_text(agent: Agent, bot, msg: Message, text: str, route: str) -> None:
    """The same path for typed and spoken words."""
    thread = _thread(msg)
    if route == "pending":
        await agent.apply_pending(bot, msg.chat_id, thread, text)
    elif route == "client":
        await bot.send_chat_action(msg.chat_id, "typing", message_thread_id=thread)
        await agent.clients.owner_input(bot, thread, text)
    elif route == "talk":
        await agent.discuss(bot, agent.active_talk(), msg.chat_id, thread, text)
    else:
        await agent.assistant_turn(bot, msg.chat_id, thread, text)


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    agent = _agent(context)
    msg = update.effective_message
    if not _is_owner(agent, update) or not (route := await _route(agent, context.bot, msg)):
        return
    try:
        await _handle_owner_text(agent, context.bot, msg, msg.text.strip(), route)
    except RuntimeError as exc:  # the AI did not answer
        await msg.reply_text(f"❌ {exc}")


async def on_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """A voice message is turned into text and then handled exactly like a typed one."""
    agent = _agent(context)
    msg = update.effective_message
    # check first: there is no point in downloading and transcribing a voice note nobody waits for
    if not _is_owner(agent, update) or not (route := await _route(agent, context.bot, msg)):
        return
    media = msg.voice or msg.audio
    if msg.voice and (msg.voice.duration or 0) < 2:
        # on a near-empty recording speech recognition may "hear" a plausible phrase that was never said
        await msg.reply_text("🎙 Голосове надто коротке, повторіть, будь ласка.")
        return
    try:
        await context.bot.send_chat_action(msg.chat_id, "typing", message_thread_id=_thread(msg))
        data = bytes(await (await media.get_file()).download_as_bytearray())
        text = await asyncio.to_thread(agent.llm.transcribe, data, media.mime_type or "audio/ogg")
        if not text or text == "[нерозбірливо]":
            await msg.reply_text("🎙 Не розібрав голосове, спробуйте ще раз або текстом.")
            return
        await msg.reply_text(f"🎙 «{text}»")  # show what was heard, so a mistake is visible at once
        await _handle_owner_text(agent, context.bot, msg, text, route)
    except RuntimeError as exc:
        await msg.reply_text(f"❌ {exc}")
    except TelegramError as exc:
        log.error("Voice message: %s", exc)


async def _delete_later(context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id, message_id = context.job.data
    with contextlib.suppress(TelegramError):
        await context.bot.delete_message(chat_id, message_id)


async def scheduled_search(context: ContextTypes.DEFAULT_TYPE) -> None:
    agent = _agent(context)
    if agent.paused_until() is not None:  # paused from the "🤖 Агент" tab
        return
    try:
        await agent.search(context.bot)
    except (FreelancerError, TelegramError) as exc:  # a failed run must not stop the schedule
        log.error("Search failed: %s", exc)
        agent.last_run = f"помилка: {exc}"


async def scheduled_chats(context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        await _agent(context).clients.poll(context.bot)
    except (FreelancerError, RuntimeError, TelegramError) as exc:  # e.g. no internet: try again next time
        log.error("Conversations: %s", exc)


async def scheduled_chats_cleanup(context: ContextTypes.DEFAULT_TYPE) -> None:
    await _agent(context).clients.cleanup(context.bot)


async def scheduled_stats(context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        await _agent(context).refresh_stats(context.bot)
    except (FreelancerError, TelegramError) as exc:
        log.error("Statistics were not updated: %s", exc)


async def scheduled_cleanup(context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        await _agent(context).cleanup_rejected(context.bot)
    except TelegramError as exc:
        log.error("Rejected tab cleanup failed: %s", exc)


async def scheduled_notices(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Notices from the AI layer (the main AI is down / is back) go to the "🤖 Агент" tab."""
    agent = _agent(context)
    while agent.llm.notices:
        text = agent.llm.notices.pop(0)
        try:
            await agent.send_to_tab(context.bot, "agent", text)
        except TelegramError as exc:
            log.error("Notice not sent: %s", exc)


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Any unexpected error in a handler goes to the log with its traceback; the bot keeps running."""
    log.exception("Unhandled error", exc_info=context.error)


def build_app(cfg: Config) -> Application:
    agent = Agent(cfg)

    async def post_init(app: Application) -> None:
        await agent.setup(app.bot)

    app = Application.builder().token(cfg.telegram_token).post_init(post_init).build()
    app.bot_data["agent"] = agent
    agent.job_queue = app.job_queue
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("search", cmd_search))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("stop", cmd_stop))
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_error_handler(on_error)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, on_voice))
    # the interval comes from agent.cfg: it may have been changed in the "🤖 Агент" tab
    app.job_queue.run_repeating(scheduled_search, interval=agent.cfg.poll_minutes * 60, first=10, name="search")
    app.job_queue.run_repeating(scheduled_cleanup, interval=3600, first=60)  # every hour
    app.job_queue.run_repeating(scheduled_stats, interval=600, first=30)  # every 10 minutes
    app.job_queue.run_repeating(scheduled_chats, interval=120, first=20)  # client messages: every 2 minutes
    app.job_queue.run_repeating(scheduled_chats_cleanup, interval=3600, first=120)
    app.job_queue.run_repeating(scheduled_notices, interval=20, first=15)
    return app
