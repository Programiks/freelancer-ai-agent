"""Conversations with clients: a separate Telegram tab "📨 Name · project" for every Freelancer conversation.

Every two minutes the agent looks at my conversations on Freelancer. When a client writes, the tab gets
the message, a Ukrainian translation, a short comment and a draft reply. In the tab I can ask a question
or say what to answer ("tell him I can start tomorrow"), by text or voice, and the draft is rewritten.
Nothing is sent to the client without my "✅ Надіслати клієнту".
A tab with no messages for CHAT_KEEP_DAYS days is deleted; if the client writes again, it comes back.
Works only in a group with topics: every conversation needs its own tab.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import TYPE_CHECKING

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, TelegramError

if TYPE_CHECKING:  # only for type hints: bot.py imports this file
    from .bot import Agent

log = logging.getLogger(__name__)

HISTORY_ON_OPEN = 6  # how many earlier messages to show when a tab opens
FETCH = 40  # messages per conversation given to the AI


def thread_url(thread_id: int) -> str:
    return f"https://www.freelancer.com/messages/thread/{thread_id}"


def reply_keyboard(thread_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Надіслати клієнту", callback_data=f"csend:{thread_id}"),
        InlineKeyboardButton("🚫 Не надсилати", callback_data=f"cskip:{thread_id}"),
    ]])


def _text(m: dict) -> str:
    text = (m.get("message") or "").strip()
    files = [a.get("filename") or a.get("name") or "файл" for a in m.get("attachments") or []]
    if files:
        text += ("\n" if text else "") + "📎 " + ", ".join(files)
    return text or "(порожнє повідомлення)"


class ClientChats:
    def __init__(self, agent: "Agent"):
        self.agent = agent
        self._lock = asyncio.Lock()  # a poll and a button press must not handle the same message twice

    @property
    def me(self) -> int | None:
        return self.agent.self_id

    # ---------- polling Freelancer ----------
    async def poll(self, bot) -> None:
        a = self.agent
        if not a.forum:
            return
        async with self._lock:
            if self.me is None:
                await a.load_skills()
            threads = await asyncio.to_thread(a.fl.threads, 25)
            if not a.db.get_meta("chats_initialized"):
                # First run: old conversations are not dumped into Telegram. Only remember where each one
                # ends now; from here on, only new messages are shown.
                for t in threads:
                    last = (t.get("thread") or {}).get("message") or {}
                    a.db.save_chat(t["id"], last_msg_id=int(last.get("id") or 0))
                a.db.set_meta("chats_initialized", str(int(time.time())))
                log.info("Conversations: remembered %d, from now on only new messages are shown", len(threads))
                return
            for t in threads:
                last = (t.get("thread") or {}).get("message") or {}
                row = a.db.get_chat(t["id"])
                if row and int(last.get("id") or 0) <= row["last_msg_id"]:
                    continue  # nothing new: one cheap request covers all conversations
                try:
                    await self.on_new(bot, t, row)
                except (TelegramError, RuntimeError) as exc:  # one broken conversation must not stop the others
                    log.error("Conversation %s: %s", t["id"], exc)

    async def on_new(self, bot, t: dict, row) -> None:
        a = self.agent
        tid = int(t["id"])
        thread = t.get("thread") or {}
        context = thread.get("context") or {}
        project_id = int(context["id"]) if context.get("type") == "project" else None
        messages = await asyncio.to_thread(a.fl.thread_messages, tid, FETCH)
        since = row["last_msg_id"] if row else 0
        new = [m for m in messages if m["id"] > since]
        if row is None:  # a conversation the agent has not seen: new = only what came after the first run
            started = int(a.db.get_meta("chats_initialized") or 0)
            new = [m for m in new if m.get("time_created", 0) >= started]
        newest = max([m["id"] for m in messages] + [since])
        client_new = [m for m in new if m["from_user"] != self.me]
        if not client_new and not (row and row["topic_id"]):
            # only my own messages (written on the website) and no tab: nothing to show
            a.db.save_chat(tid, last_msg_id=newest, project_id=project_id)
            return

        others = [u for u in thread.get("members") or [] if u != self.me]
        name = (row["client_name"] if row and row["client_name"] else "") or (
            (await asyncio.to_thread(a.fl.user_names, others[:1])).get(others[0], "Клієнт") if others else "Клієнт"
        )
        project = await a.project(project_id) if project_id else None
        a.db.save_chat(tid, project_id=project_id, client_name=name)
        _, opened = await self.ensure_topic(bot, tid)

        if opened:  # a new tab: briefly what was said before
            earlier = [m for m in messages if m not in new][-HISTORY_ON_OPEN:]
            head = f"📨 Розмова з {name}"
            if project:
                head += f"\nПроєкт: {project.title}\n{project.url}"
            head += f"\nНа Freelancer: {thread_url(tid)}"
            if earlier:
                head += "\n\nРаніше:\n" + "\n\n".join(
                    f"{'Ви' if m['from_user'] == self.me else name}: {_text(m)[:600]}" for m in earlier
                )
            await self.send(bot, tid, head)
        for m in new:
            if m["from_user"] == self.me:
                await self.send(bot, tid, f"📤 Ви написали на сайті:\n{_text(m)}", disable_notification=True)
        if client_new:
            await self.send(bot, tid, f"📩 {name}:\n\n" + "\n\n".join(_text(m) for m in client_new))
            await self.advise(bot, tid, messages, {m["id"] for m in client_new})
        a.db.save_chat(tid, last_msg_id=newest, updated_at=int(time.time()))

    # ---------- AI ----------
    def _dialog(self, messages: list[dict], fresh: set[int]) -> list[tuple[str, str]]:
        return [
            ("ME" if m["from_user"] == self.me else ("NEW CLIENT" if m["id"] in fresh else "CLIENT"), _text(m))
            for m in messages
        ]

    async def advise(self, bot, tid: int, messages: list[dict], fresh: set[int], instruction: str = "") -> None:
        """Translation + comment + draft reply (or the answer to the owner's question)."""
        a = self.agent
        row = a.db.get_chat(tid)
        project = await a.project(row["project_id"]) if row and row["project_id"] else None
        bid = a.db.get_draft(row["project_id"]) if row and row["project_id"] else None
        current = a.db.get_meta(f"chatdraft:{tid}")
        if instruction and current:
            instruction += f"\n\n(Current draft of the reply: {json.loads(current)})"
        a.llm.wishes = a.wishes()
        r = await asyncio.to_thread(
            a.llm.client_reply, project, bid["text"] if bid else "", self._dialog(messages, fresh), instruction
        )
        notes = []
        if r.translation_uk and not instruction:
            notes.append(f"🇺🇦 Переклад:\n{r.translation_uk}")
        if r.comment_uk:
            notes.append(f"💡 {r.comment_uk}")
        if notes:
            await self.send(bot, tid, "\n\n".join(notes))
        elif instruction and not r.reply.strip():  # the AI returned nothing: never leave the owner in silence
            await self.send(bot, tid, "🤔 ШІ нічого не відповів. Спробуйте сформулювати інакше.")
        if r.reply.strip():
            # the exact text that ✅ will send: stored, so the button sends what I saw, not a new AI answer
            a.db.set_meta(f"chatdraft:{tid}", json.dumps(r.reply.strip(), ensure_ascii=False))
            text = f"✍️ Чернетка відповіді:\n\n{r.reply.strip()}"
            if r.reply_uk:
                text += f"\n\n🇺🇦 {r.reply_uk}"
            text += "\n\nЩоб змінити, просто напишіть або скажіть тут, що виправити."
            await self.send(bot, tid, text, reply_markup=reply_keyboard(tid))

    async def owner_input(self, bot, topic_id: int, text: str) -> None:
        """I wrote in a conversation tab: a question to the AI or what to tell the client."""
        a = self.agent
        row = a.db.chat_by_topic(topic_id)
        if row is None:
            return
        messages = await asyncio.to_thread(a.fl.thread_messages, row["thread_id"], FETCH)
        await self.advise(bot, row["thread_id"], messages, set(), instruction=text)

    # ---------- buttons ----------
    async def send_reply(self, tid: int) -> str:
        a = self.agent
        async with self._lock:
            raw = a.db.get_meta(f"chatdraft:{tid}")
            if not raw:  # a second press must not send the same message twice
                return ""
            text = json.loads(raw)
            result = await asyncio.to_thread(a.fl.send_message, tid, text)
            a.db.set_meta(f"chatdraft:{tid}", "")
            row = a.db.get_chat(tid)
            # my own message must not come back from the next poll as "new"
            last = max(int(result.get("id") or 0), row["last_msg_id"] if row else 0)
            a.db.save_chat(tid, last_msg_id=last, updated_at=int(time.time()))
        log.info("Conversation %s: reply sent", tid)
        return text

    def skip_reply(self, tid: int) -> None:
        self.agent.db.set_meta(f"chatdraft:{tid}", "")

    # ---------- tabs ----------
    async def ensure_topic(self, bot, tid: int, recreate: bool = False) -> tuple[int, bool]:
        """(the tab's thread ID, whether it was just created)."""
        a = self.agent
        row = a.db.get_chat(tid)
        if row["topic_id"] and not recreate:
            return row["topic_id"], False
        project = await a.project(row["project_id"]) if row["project_id"] else None
        title = f"📨 {row['client_name'] or 'Клієнт'}" + (f" · {project.title}" if project else "")
        t = await bot.create_forum_topic(a.hub_id, title[:120])  # Telegram allows 128 characters
        a.db.save_chat(tid, topic_id=t.message_thread_id, updated_at=int(time.time()))
        log.info("Conversation tab created: %s", title)
        return t.message_thread_id, True

    async def send(self, bot, tid: int, text: str, **kw):
        a = self.agent
        topic, _ = await self.ensure_topic(bot, tid)
        try:
            return await bot.send_message(a.hub_id, text[:4000], message_thread_id=topic,
                                          disable_web_page_preview=True, **kw)
        except BadRequest as exc:  # the tab was deleted by hand: create it again
            if "thread" not in str(exc).lower():
                raise
            topic, _ = await self.ensure_topic(bot, tid, recreate=True)
            return await bot.send_message(a.hub_id, text[:4000], message_thread_id=topic,
                                          disable_web_page_preview=True, **kw)

    async def cleanup(self, bot) -> None:
        """Remove tabs of conversations that have been quiet for a while (the conversation stays on Freelancer)."""
        a = self.agent
        border = time.time() - a.cfg.chat_keep_days * 86400
        for row in a.db.open_chats():
            if row["updated_at"] < border:
                try:
                    await bot.delete_forum_topic(a.hub_id, row["topic_id"])
                except TelegramError as exc:
                    log.warning("Conversation tab %s: %s", row["thread_id"], exc)
                a.db.save_chat(row["thread_id"], topic_id=None)
                a.db.set_meta(f"chatdraft:{row['thread_id']}", "")
                log.info("Quiet conversation tab removed: %s", row["client_name"])
