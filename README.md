# Freelancer AI Agent

🇺🇦 [Українською](README.uk.md)

[![tests](https://github.com/Programiks/freelancer-ai-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Programiks/freelancer-ai-agent/actions/workflows/tests.yml)

An AI agent that finds new Freelancer.com projects in your niche, explains them, writes bid drafts
in your style and helps you talk to clients, all from a Telegram group.
**It never bids or messages a client on its own: you press ✅ for every action.**

## What it does

| | |
|---|---|
| 🔎 **Finds projects** | Every few minutes, by your Freelancer profile skills and your keywords. Each project is shown once. |
| 🧠 **Explains them** | A card with budget, bids, client details and an AI summary in Ukrainian and English, with red flags. |
| 🔥 **Sorts them** | Projects with few bids first: an early bid wins far more often. |
| 💬 **Discusses** | "Is it worth it? What should I charge? What do I ask the client?" by text or voice. |
| 💼 **Writes bids** | A draft in your style, learned from your past proposals. Edit, change the price, or ask for a rewrite. |
| 📨 **Helps with clients** | A tab per conversation: translation, a short comment and a draft reply. |
| 📊 **Counts** | Bids today / week / month, won and lost, bids left, and how fast you bid compared with winners. |
| 🤖 **Listens** | "Pause until morning", "minimum budget $50", "report for the week": the agent does it. |

Telegram tabs: 🆕 New · 💬 Discussion · 💼 Bids · ⭐ Bookmarks · ❌ Rejected · 📊 Statistics · 🤖 Agent · 📨 Clients.

| A new project | A bid draft, waiting for ✅ | The 🤖 Agent tab |
|:---:|:---:|:---:|
| <img src="docs/screenshots/card.png" width="260" alt="Project card with an AI summary"> | <img src="docs/screenshots/draft.png" width="260" alt="Bid draft with buttons"> | <img src="docs/screenshots/agent.png" width="260" alt="The agent answers with a weekly report"> |

## Quick start

You need Python 3.12+, a Telegram group with **Topics** turned on, and:

| What | Where to get it |
|---|---|
| Freelancer token | [accounts.freelancer.com/settings/develop](https://accounts.freelancer.com/settings/develop) |
| Telegram bot token | [@BotFather](https://t.me/BotFather); add the bot to the group as an admin (manage topics, delete messages) |
| AI: Claude **or** Gemini (both = automatic fallback) | [Claude Code](https://docs.claude.com/en/docs/claude-code) logged in to your subscription, or a free [Gemini key](https://aistudio.google.com/apikey) |

```bash
python -m venv .venv
.venv\Scripts\activate              # Windows; on Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env              # fill in the tokens (the file never leaves your computer)
python main.py --ids                # shows the group ID and your Telegram ID for .env
python main.py --check              # checks every token and AI without posting anything
python main.py                      # start
```

Optional: put `about_me.md` and a few of your past proposals (`bid_01.md`, ...) into `examples/`,
like the `*.example.md` files there, so the drafts sound like you. They stay local.

## Your niche

The agent searches by the **skills in your Freelancer profile**. A skill such as Python also brings
projects you do not want, so it keeps only those whose title or description has one of your keywords:

```ini
FILTER_KEYWORDS=react, next.js, landing page, wordpress
```

| You write | It finds |
|---|---|
| `react` | React, react, REACT (whole word: not "Reactor") |
| `trading view` | "trading view" and "TradingView" |
| `scalp*` | scalp, scalping, scalper |
| `EA+forex` | only when both words are there |

`FILTER_EXCLUDE` skips neighbouring niches. `PLATFORM_ONLY=false` turns the filter off.
The defaults are my own niche: MetaTrader 4/5, TradingView and Bookmap. Other settings
(budget, bids, currencies, intervals) are described in [`.env.example`](.env.example).

## Run in the background (Windows)

```powershell
powershell -ExecutionPolicy Bypass -File .\install_autostart.ps1           # starts with Windows, restarts after a crash
powershell -ExecutionPolicy Bypass -File .\install_autostart.ps1 -Remove   # undo
.\run_agent.ps1                                                            # run in a window / watch the live log
```

Only one copy runs at a time. The log is in `data/agent.log`.

## Under the hood

- **Agent loop with tool calling**: the model answers with structured JSON (`say` + `calls`); the code runs
  tools from a fixed whitelist and sends the results back, up to 4 rounds.
- **Guardrails**: the AI has no tool to bid or message clients; settings changes are validated against a typed
  whitelist and wait for a ✅ button; a second press cannot send twice.
- **AI providers behind one interface**: Claude (via `claude -p`, no tools, empty folder) with Google Gemini
  as the fallback; if the main one stops answering, the agent says so in Telegram, retries it every 5 minutes
  and reports when it is back. Structured output is validated by pydantic. Voice is recognized locally with
  [faster-whisper](https://github.com/SYSTRAN/faster-whisper), Gemini as the fallback.
- **Official APIs only**: Freelancer REST API and Telegram Bot API. SQLite keeps state, so a restart loses nothing.

| File | Role |
|---|---|
| `main.py` | Start, `--check`, `--ids`; single-instance lock, logging |
| `agent/bot.py` | Telegram: tabs, buttons, discussion, bid drafts, schedule |
| `agent/assistant.py` | 🤖 Agent tab: tool-calling loop and whitelists |
| `agent/clients.py` | Client conversations: polling, a tab per conversation, draft replies |
| `agent/llm.py` · `agent/voice.py` | AI providers with fallback · local speech recognition |
| `agent/freelancer.py` · `agent/storage.py` | Freelancer API client · SQLite |
| `agent/digest.py` · `agent/stats.py` | Niche filter, ordering, cards · statistics, bids left |
| `agent/config.py` | Settings from `.env` |

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

No network, no real database. GitHub Actions runs them on every push (Windows and Linux, Python 3.12 and 3.13).
