# Freelancer AI Agent

A personal AI agent that watches Freelancer.com for new jobs that match my skills,
summarizes them with AI and posts them to Telegram, so I can respond fast.
I use it for MetaTrader 4/5, TradingView and Bookmap development projects.

> 🚧 Work in progress: the project is published step by step.

## Features

- **Job search** via the official Freelancer.com API, by profile skills plus extra skill IDs.
  Separate searches keep niche projects from being crowded out by popular categories.
- **Each project is shown once**: seen projects are remembered in SQLite.
- **Telegram cards**: title, budget (converted to USD), number of bids, client details, link.
- **AI summaries in Ukrainian and English** with red flags such as vague scope or unrealistic budget.
  The model returns structured JSON validated by pydantic; without AI the card still arrives.
- **Two AI providers with automatic fallback**: Claude is the main one, Google Gemini answers when
  Claude fails (and Gemini itself falls back from model to model when one runs out of its free quota).
  Each provider is a small class with one `generate()` method behind a common `Provider` interface,
  so adding another one does not touch the rest of the code. Claude runs through Claude Code in
  non-interactive mode (`claude -p`) with no tools, in an empty folder: it can only read the prompt and answer.
- **Smart filtering and ordering**: only MetaTrader / TradingView / Bookmap projects,
  🔥 projects with few bids first (an early bid wins far more often),
  region priority by budget currency, low-priority projects arrive silently.
- **Bid drafts with human-in-the-loop**: "💼 Ставка" under a card makes the AI write a proposal in my
  own style (learned from my past winning bids in `examples/`) with a suggested price and delivery time.
  I can edit the text, change the amount, or ask for a rewrite ("shorter, mention MT5").
  **The bid is placed only when I press "✅ Надіслати ставку"**; a second press cannot place a second bid.
- **Discuss a project with the AI**: "💬 Обговорити" moves the card to the Discussion tab, where every
  message is a question about that project: is it worth bidding, what to charge, what to ask the client,
  how to build it. The model is stateless, so each request carries the whole story: my profile, the project
  and the conversation so far (kept in SQLite, so a restart does not lose it). What was agreed goes into
  the bid draft. "🏁 Завершити" ends it: bookmark, reject or back to New.
- **Tabs in a Telegram group with topics**: 🆕 New · 💬 Discussion · 💼 Bids · ⭐ Bookmarks · ❌ Rejected.
  A card moves between tabs with its buttons; "💼 Ставка" moves the project to Bids and gives a link
  that jumps there (a bot cannot switch your tab itself). Rejected cards are deleted after a few days:
  Telegram does not let bots delete messages older than 48 hours, so the agent deletes and re-creates
  the whole tab instead. A plain channel or group without topics also works, as one stream.
- **Owner-only control**: `/search`, `/status`, `/stop`; buttons pressed by anyone else are refused.

## How it works

```
Freelancer API ──> filter & sort ──> AI summaries ──────> Telegram cards
        │                                                     ▲
        └──────────── SQLite: seen projects ──────────────────┘
```

| File | Role |
|---|---|
| `agent/freelancer.py` | API client; `Project` converts raw JSON into a clean object |
| `agent/storage.py` | SQLite: seen projects, bid drafts, card status and message IDs, service values |
| `agent/digest.py` | Filters, priorities and the HTML card |
| `agent/llm.py` | AI providers (Claude, Gemini) with fallback; summaries, bid drafts, discussion |
| `examples/` | About me + example proposals the drafts imitate (real ones stay local) |
| `agent/bot.py` | Telegram bot: tabs, card buttons, discussion, bid drafts, scheduled search and cleanup |
| `agent/config.py` | All settings from `.env` |

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate        # Windows
pip install -r requirements.txt
copy .env.example .env        # then fill in your tokens
```

You need:
- a Freelancer.com personal access token: https://accounts.freelancer.com/settings/develop
- a Telegram bot token from @BotFather, added as an admin to a group with **Topics** turned on
  (a group, not a channel: in a channel the bot cannot tell who wrote a message, so text edits of drafts
  would not work). The bot needs the rights to manage topics and delete messages.
- AI: [Claude Code](https://docs.claude.com/en/docs/claude-code) logged in to your Claude subscription
  (or a token from `claude setup-token` in `CLAUDE_CODE_OAUTH_TOKEN`), and/or a free Gemini API key:
  https://aistudio.google.com/apikey. One is enough; with both, Gemini is the fallback.

Tokens are kept only in the local `.env` file, which is never committed.

For bid drafts, put `about_me.md` and a few of your past proposals (`bid_01.md`, ...) into `examples/`,
following `examples/*.example.md`. Your own files are git-ignored.

## Run

```bash
python main.py --ids     # find your chat ID and Telegram ID for .env
python main.py --check   # verify all tokens and each AI provider without posting anything
python main.py           # start the agent
```
