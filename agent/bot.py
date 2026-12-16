"""Telegram bot: posts new projects as cards and places bids only after the owner confirms.

Flow: card -> "💼 Ставка" -> the AI writes a draft -> the owner edits it (text, amount, rewrite)
-> "✅ Надіслати ставку" -> the bid is placed on Freelancer. Nothing is sent without that button.
"""
from __future__ import annotations

import asyncio
import logging
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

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
    "Під карткою — «💼 Ставка»: я напишу чернетку заявки у вашому стилі. "
    "Ставку подаю тільки після вашого «✅ Надіслати ставку».\n\n"
    "/search — шукати зараз · /status — стан агента · /stop — скасувати очікування правки"
)
PROMPTS = {  # what the bot asks after an edit button; the owner's next message is the answer
    "edit": "✏️ Надішліть новий текст заявки повністю.",
    "money": "💲 Надішліть суму і строк у днях, наприклад: 250 5",
    "regen": "🔄 Що змінити? Наприклад «коротше, наголоси на MT5», або «-», щоб просто переписати.",
}


def card_keyboard(pid: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("💼 Ставка", callback_data=f"bid:{pid}")]])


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
    """Everything the bot needs in one place: settings, Freelancer client and the database."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.fl = FreelancerClient(cfg.freelancer_token)
        self.db = Storage(DATA_DIR / "agent.db")
        self.llm = LLM(cfg.gemini_key, cfg.gemini_models)
        self.skills: list[int] = []
        self.self_id: int | None = None  # my Freelancer user ID: needed to place bids
        self.pending: tuple[str, int] | None = None  # (edit|money|regen, project): waiting for the owner's text
        self.last_run = "ще не було"
        self._lock = asyncio.Lock()  # two searches at once would post the same project twice

    async def load_skills(self) -> None:
        # httpx is synchronous: run it in a thread so the bot keeps answering meanwhile
        me = await asyncio.to_thread(self.fl.get_self)
        self.self_id = int(me["id"])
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

            # all new projects count as seen, even filtered out ones: they will not come back.
            # Saved before posting, because the "💼 Ставка" button needs the project from the database.
            self.db.mark_seen(new)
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
                        reply_markup=card_keyboard(p.id),
                    )
                    sent += 1
                except TelegramError as exc:
                    log.warning("Project %s was not sent: %s", p.id, exc)
                await asyncio.sleep(1.5)  # Telegram limits how fast a bot may post to one chat

            self.db.set_meta("initialized", "1")
            self.last_run = f"знайдено {len(projects)}, нових {len(new)}, надіслано {sent}"
            log.info("Search: %s", self.last_run)
            return self.last_run

    # ---------- bids ----------
    async def project(self, project_id: int) -> Project:
        return self.db.get_project(project_id) or await asyncio.to_thread(self.fl.get_project, project_id)

    async def make_draft(self, pid: int, extra: str = "") -> None:
        p = await self.project(pid)
        draft = await asyncio.to_thread(self.llm.draft_bid, p, self.cfg.default_bid_period, extra)
        self.db.save_draft(p.id, draft.amount, draft.period_days, draft.text, draft.note_uk)

    async def draft_text(self, pid: int) -> str:
        p, d = await self.project(pid), self.db.get_draft(pid)
        return digest.format_draft(p, d["amount"], d["period"], d["text"], d["note"], d["status"])

    async def show_draft(self, bot, chat_id: int, pid: int) -> None:
        await bot.send_message(
            chat_id, await self.draft_text(pid), parse_mode=ParseMode.HTML,
            disable_web_page_preview=True, reply_markup=draft_keyboard(pid),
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

    async def apply_pending(self, bot, chat_id: int, text: str) -> None:
        """The owner's answer after ✏️ / 💲 / 🔄."""
        action, pid = self.pending
        self.pending = None
        d = self.db.get_draft(pid)
        if not d or d["status"] != "draft":
            await bot.send_message(chat_id, "Ця чернетка вже неактивна.")
            return
        if action == "edit":
            self.db.update_draft(pid, text=text)
        elif action == "money":
            nums = re.findall(r"\d+(?:[.,]\d+)?", text)
            if not nums:
                self.pending = (action, pid)  # ask again
                await bot.send_message(chat_id, "Не бачу числа. Приклад: 250 5")
                return
            fields = {"amount": float(nums[0].replace(",", ".")), "note": ""}  # the AI's note was about the old price
            if len(nums) > 1:
                fields["period"] = int(float(nums[1].replace(",", ".")))
            self.db.update_draft(pid, **fields)
        elif action == "regen":
            await bot.send_chat_action(chat_id, "typing")
            await self.make_draft(pid, extra="" if text.strip() == "-" else text)
        await self.show_draft(bot, chat_id, pid)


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


async def cmd_stop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    agent = _agent(context)
    if not _is_owner(agent, update):
        return
    had, agent.pending = agent.pending, None
    await update.effective_message.reply_text("Готово, нічого не очікую." if had else "Зараз нічого не очікую.")


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    agent = _agent(context)
    query = update.callback_query
    m = re.fullmatch(r"(bid|send|edit|money|regen|cancel):(\d+)", query.data or "")
    if not m:
        await query.answer()
        return
    if not _is_owner(agent, update):  # anyone in a group can press a button: only the owner may act
        await query.answer("Цими кнопками може користуватися тільки власник агента.", show_alert=True)
        return
    action, pid = m.group(1), int(m.group(2))
    chat_id = query.message.chat_id
    bot = context.bot
    try:
        if action == "bid":
            d = agent.db.get_draft(pid)
            if d and d["status"] == "sent":
                await query.answer("На цей проєкт ставку вже подано.", show_alert=True)
                return
            await query.answer("Готую чернетку…")
            await bot.send_chat_action(chat_id, "typing")
            await agent.make_draft(pid)
            await agent.show_draft(bot, chat_id, pid)
        elif action == "send":
            await query.answer("Подаю ставку…")
            result = await agent.place_bid(pid)
            await query.edit_message_text(  # the draft turns into "✅ Ставку подано" without buttons
                await agent.draft_text(pid), parse_mode=ParseMode.HTML, disable_web_page_preview=True
            )
            await bot.send_message(chat_id, result)
        elif action == "cancel":
            agent.db.update_draft(pid, status="cancelled")
            agent.pending = None
            await query.answer("Скасовано")
            await query.edit_message_text(
                await agent.draft_text(pid), parse_mode=ParseMode.HTML, disable_web_page_preview=True
            )
        else:  # edit | money | regen: wait for the owner's next message
            agent.pending = (action, pid)
            await query.answer()
            await bot.send_message(chat_id, PROMPTS[action])
    except FreelancerError as exc:
        await bot.send_message(chat_id, f"❌ Freelancer відмовив: {exc}")
    except RuntimeError as exc:  # the AI did not answer
        await bot.send_message(chat_id, f"❌ {exc}")


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Plain messages are used only as the answer to an edit button; everything else is ignored."""
    agent = _agent(context)
    if not _is_owner(agent, update) or agent.pending is None:
        return
    msg = update.effective_message
    try:
        await agent.apply_pending(context.bot, msg.chat_id, msg.text.strip())
    except RuntimeError as exc:
        await msg.reply_text(f"❌ {exc}")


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
    app.add_handler(CommandHandler("stop", cmd_stop))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.job_queue.run_repeating(scheduled_search, interval=cfg.poll_minutes * 60, first=10)
    return app
