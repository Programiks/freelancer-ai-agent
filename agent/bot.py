"""Telegram bot: every few minutes finds new projects and posts them as cards to a channel or group."""
from __future__ import annotations

import asyncio
import logging

from telegram import Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import Application, CommandHandler, ContextTypes

from . import digest
from .config import DATA_DIR, Config
from .freelancer import FreelancerClient, FreelancerError, Project
from .llm import LLM
from .storage import Storage

log = logging.getLogger(__name__)

HELP = (
    "Я шукаю нові проєкти MetaTrader 4/5, TradingView і Bookmap на Freelancer.com і надсилаю їх сюди "
    "з коротким резюме українською й англійською. "
    "Кожен проєкт показую один раз.\n\n"
    "/search — шукати зараз · /status — стан агента"
)


class Agent:
    """Everything the bot needs in one place: settings, Freelancer client and the database."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.fl = FreelancerClient(cfg.freelancer_token)
        self.db = Storage(DATA_DIR / "agent.db")
        self.llm = LLM(cfg.gemini_key, cfg.gemini_models)
        self.skills: list[int] = []
        self.last_run = "ще не було"
        self._lock = asyncio.Lock()  # two searches at once would post the same project twice

    async def load_skills(self) -> None:
        # httpx is synchronous: run it in a thread so the bot keeps answering meanwhile
        me = await asyncio.to_thread(self.fl.get_self)
        self.skills = sorted(int(j["id"]) for j in me.get("jobs") or [])
        log.info("Freelancer: %s, profile skills: %d", me.get("username"), len(self.skills))

    async def search(self, bot) -> str:
        async with self._lock:
            if not self.skills:
                await self.load_skills()
            # Separate requests, so the many Python/PHP projects do not push MetaTrader ones out
            # of the 100 newest results; the platform filter then drops what is not relevant.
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

            sent = 0
            for p in chosen:
                low = digest.is_low_priority(p, self.cfg) and not digest.is_hot(p, self.cfg)
                try:
                    await bot.send_message(
                        chat_id=self.cfg.telegram_channel,
                        text=digest.format_project(p, summaries.get(p.id), self.cfg),
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=True,
                        disable_notification=low,  # low-priority projects arrive silently
                    )
                    sent += 1
                except TelegramError as exc:
                    log.warning("Project %s was not sent: %s", p.id, exc)
                await asyncio.sleep(1.5)  # Telegram limits how fast a bot may post to one chat

            # all new projects count as seen, even filtered out ones: they will not come back
            self.db.mark_seen(new)
            self.db.set_meta("initialized", "1")
            self.last_run = f"знайдено {len(projects)}, нових {len(new)}, надіслано {sent}"
            log.info("Search: %s", self.last_run)
            return self.last_run


# ---------- Telegram handlers ----------
def _agent(context: ContextTypes.DEFAULT_TYPE) -> Agent:
    return context.application.bot_data["agent"]


def _is_owner(agent: Agent, update: Update) -> bool:
    user = update.effective_user
    return bool(user and agent.cfg.owner_id and user.id == agent.cfg.owner_id)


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
        f"Останній пошук: {agent.last_run}\nІнтервал: {agent.cfg.poll_minutes} хв"
    )


async def scheduled_search(context: ContextTypes.DEFAULT_TYPE) -> None:
    agent = _agent(context)
    try:
        await agent.search(context.bot)
    except (FreelancerError, TelegramError) as exc:  # a failed run must not stop the schedule
        log.error("Search failed: %s", exc)
        agent.last_run = f"помилка: {exc}"


def build_app(cfg: Config) -> Application:
    app = Application.builder().token(cfg.telegram_token).build()
    app.bot_data["agent"] = Agent(cfg)
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("search", cmd_search))
    app.add_handler(CommandHandler("status", cmd_status))
    app.job_queue.run_repeating(scheduled_search, interval=cfg.poll_minutes * 60, first=10)
    return app
