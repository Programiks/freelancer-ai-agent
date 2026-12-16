"""Agent entry point.

    python main.py          - start the Telegram bot (runs until you close the window)
    python main.py --check  - verify the tokens without posting anything
    python main.py --ids    - show chat IDs and your Telegram ID (to fill in .env)

Only one copy can run at a time: a second one exits with code 3 (run_agent.ps1 then shows the log).
"""
import argparse
import asyncio
import logging
import sys
from logging.handlers import RotatingFileHandler

from agent.config import DATA_DIR, Config

ALREADY_RUNNING = 3  # exit code when the agent is already running
_lock_file = None  # kept open while the agent runs: the OS releases the lock even if the process crashes


def single_instance() -> bool:
    """Only one copy of the agent. A second one would fight the first for Telegram updates
    ("Conflict: terminated by other getUpdates request") and post every project twice."""
    global _lock_file
    DATA_DIR.mkdir(exist_ok=True)
    _lock_file = open(DATA_DIR / "agent.lock", "a+")
    try:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(_lock_file.fileno(), msvcrt.LK_NBLCK, 1)  # non-blocking: fail at once if taken
        else:
            import fcntl

            fcntl.flock(_lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def setup_logging() -> None:
    for stream in (sys.stdout, sys.stderr):  # the Windows console can't print emoji and ₹ by default
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    DATA_DIR.mkdir(exist_ok=True)
    # the log file rotates at 1 MB and keeps 3 old files, so it never fills the disk
    handlers: list[logging.Handler] = [
        RotatingFileHandler(DATA_DIR / "agent.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"),
    ]
    if sys.stdout is not None:  # pythonw.exe (background, no window) has no console at all
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers)
    for noisy in ("httpx", "telegram", "apscheduler"):  # keep the log readable
        logging.getLogger(noisy).setLevel(logging.WARNING)


async def check(cfg: Config) -> None:
    from telegram import Bot

    from agent.freelancer import FreelancerClient

    me = FreelancerClient(cfg.freelancer_token).get_self()
    print(f"Freelancer OK: @{me.get('username')}, profile skills: {len(me.get('jobs') or [])}")
    async with Bot(cfg.telegram_token) as bot:
        bot_me = await bot.get_me()
        chat = await bot.get_chat(cfg.telegram_channel)
    print(f"Telegram OK: bot @{bot_me.username}, posts go to \"{chat.title}\"")

    from agent.llm import make_llm

    llm = make_llm(cfg)
    if not llm.providers:
        print("AI: none configured (set USE_CLAUDE=true or GEMINI_API_KEY)")
    for provider in llm.providers:  # ask every provider separately, in the order the agent uses them
        try:
            answer = await asyncio.to_thread(provider.generate, "Answer in one word.", "Say: ready", None, 0, True)
            print(f"{provider.name} OK: {answer}")
        except Exception as exc:  # noqa: BLE001
            print(f"{provider.name} NOT WORKING: {exc}")


async def show_ids(cfg: Config) -> None:
    """Lists chats the bot was added to and people who wrote to it, with their IDs."""
    from telegram import Bot

    async with Bot(cfg.telegram_token) as bot:
        updates = await bot.get_updates(timeout=0, allowed_updates=["message", "my_chat_member", "channel_post"])
    chats: dict[int, str] = {}
    people: dict[int, str] = {}
    for u in updates:
        if u.my_chat_member:
            chats[u.my_chat_member.chat.id] = u.my_chat_member.chat.title or ""
        if u.channel_post:
            chats[u.channel_post.chat.id] = u.channel_post.chat.title or ""
        if u.message and u.message.chat.type == "private":
            people[u.message.from_user.id] = u.message.from_user.full_name
        elif u.message:
            chats[u.message.chat.id] = u.message.chat.title or ""
    print("Chats (put the ID into TELEGRAM_CHANNEL):")
    for cid, title in chats.items():
        print(f"   {cid}   {title}")
    print("People (put your ID into TELEGRAM_OWNER_ID):")
    for uid, name in people.items():
        print(f"   {uid}   {name}")
    if not chats and not people:
        print("   nothing yet: write to the bot and post something in the channel, then run again")


def main() -> None:
    parser = argparse.ArgumentParser(description="Freelancer AI agent")
    parser.add_argument("--check", action="store_true", help="verify the tokens without posting anything")
    parser.add_argument("--ids", action="store_true", help="show chat IDs and your Telegram ID")
    args = parser.parse_args()

    setup_logging()
    cfg = Config()
    if args.ids:
        if not cfg.telegram_token:
            sys.exit("Please set TELEGRAM_BOT_TOKEN in .env first")
        asyncio.run(show_ids(cfg))
        return
    if missing := cfg.missing():
        sys.exit("Please set in .env: " + ", ".join(missing))
    if args.check:
        asyncio.run(check(cfg))
        return

    if not single_instance():
        print("The agent is already running (in the background or in another window).")
        sys.exit(ALREADY_RUNNING)

    from agent.bot import build_app

    logging.getLogger(__name__).info("Agent started, searching every %d min", cfg.poll_minutes)
    build_app(cfg).run_polling(allowed_updates=["message", "callback_query"])


if __name__ == "__main__":
    main()
