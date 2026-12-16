# Freelancer AI Agent

[![tests](https://github.com/Programiks/freelancer-ai-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Programiks/freelancer-ai-agent/actions/workflows/tests.yml)

A personal AI agent that watches Freelancer.com for new jobs that match my skills,
summarizes them with AI and posts them to Telegram, so I can respond fast.
I use it for MetaTrader 4/5, TradingView and Bookmap development projects.

> 🚧 Work in progress: the project is published step by step.

## Features

**Finding projects**
- **Job search** via the official Freelancer.com API, by profile skills plus extra skill IDs.
  Separate searches keep niche projects from being crowded out by popular categories.
- **Smart filtering and ordering**: only MetaTrader / TradingView / Bookmap projects,
  🔥 projects with few bids first (an early bid wins far more often),
  region priority by budget currency, low-priority projects arrive silently.
- **Each project is shown once**: seen projects are remembered in SQLite.

**Telegram**
- **Cards**: title, budget (converted to USD), number of bids, client details, link, AI summary.
- **Tabs in a group with topics**: 🆕 New · 💬 Discussion · 💼 Bids · ⭐ Bookmarks · ❌ Rejected · 📊 Statistics · 🤖 Agent · 📨 a tab per client conversation.
  A card moves between tabs with its buttons; "💼 Ставка" moves the project to Bids and gives a link
  that jumps there (a bot cannot switch your tab itself). Rejected cards are deleted after a few days:
  Telegram does not let bots delete messages older than 48 hours, so the agent deletes and re-creates
  the whole tab instead. A plain channel or group without topics also works, as one stream.
- **Statistics tab** (`/stats` without tabs): one message, updated in place every 10 minutes:
  projects shown / discussed / drafted / bid / bookmarked / rejected today, for 7 and 30 days;
  all my bids from Freelancer (including the ones placed on the website) with won / open / lost marks;
  and how fast I bid after a project appears, compared with a typical winner.
- **Remaining bids**: Freelancer does not return this number, so the agent simulates it from the plan
  (bid limit and refill time) and my bid history; if it drifts, I type the exact number from the website
  once and the estimate continues from it. Shown under every draft, so I know if a bid is worth spending.
- **Client conversations**: a separate tab "📨 Name · project" for every Freelancer conversation where
  a client writes (needs a group with topics). The agent polls the official Messages API every 2 minutes;
  on the first run it only remembers where each conversation ends, so old messages are not dumped into Telegram.
  Each new client message comes with a Ukrainian translation, a short comment and a draft reply in my style;
  in the tab I can ask a question or say what to answer, by text or voice, and the draft is rewritten.
  **Nothing is sent without "✅ Надіслати клієнту"**, and the button sends exactly the draft I saw.
  Tabs of quiet conversations are removed after `CHAT_KEEP_DAYS`.
- **Runs in the background on Windows**: a Task Scheduler task starts it after login without a window
  and restarts it within a minute if it crashes. Only one copy can run (a file lock): a second one would
  fight the first for Telegram updates and post every project twice. Unexpected errors go to a rotating
  log file with the traceback, and the bot keeps working.
- **Owner-only control**: `/search`, `/stats`, `/status`, `/stop`; buttons pressed by anyone else are refused.

**AI**
- **An agent you can talk to** (the 🤖 Agent tab, text or voice): "report for the week", "which of my
  recent bids still have a chance?", "pause the search until morning", "minimum budget $50",
  "always mention my MT5 experience in proposals". This is an agent loop with tool calling: the model
  answers with structured JSON (`say` + `calls`), the code runs the requested tools from a fixed whitelist
  (statistics, my bids, projects, search now, pause / resume, settings, wishes), sends the results back,
  and repeats (at most 4 rounds) until the final answer. Guardrails: the AI cannot place bids at all;
  a settings change is only a proposal with a "✅" button, validated against a typed whitelist; it may only
  report what a tool returned; ideas it cannot do yet are saved as feature requests instead of being faked.
- **Summaries in Ukrainian and English** with red flags such as vague scope or unrealistic budget.
  The model returns structured JSON validated by pydantic; without AI the card still arrives.
- **Bid drafts with human-in-the-loop**: "💼 Ставка" makes the AI write a proposal in my own style
  (learned from my past winning bids in `examples/`) with a suggested price and delivery time.
  I can edit the text, change the amount, or ask for a rewrite ("shorter, mention MT5").
  **The bid is placed only when I press "✅ Надіслати ставку"**; a second press cannot place a second bid.
- **Discuss a project with the AI**: "💬 Обговорити" moves the card to the Discussion tab, where every
  message is a question about that project: is it worth bidding, what to charge, what to ask the client,
  how to build it. The model is stateless, so each request carries the whole story: my profile, the project
  and the conversation so far (kept in SQLite, so a restart does not lose it). What was agreed goes into
  the bid draft. "🏁 Завершити" ends it: bookmark, reject or back to New.
- **Voice messages**: questions and draft edits can be spoken. Speech is recognized locally with
  [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (free, the audio never leaves the computer,
  the model loads only on the first voice message). The bot first replies with what it heard,
  so a recognition mistake is visible at once.
- **Several AI providers with automatic fallback**: Claude is the main one and Google Gemini answers when
  Claude fails (Gemini itself also falls back from model to model when one runs out of its free quota).
  For voice, Whisper is first and Gemini is the fallback, because Claude does not accept audio.
  Each provider is a small class with one `generate()` method behind a common `Provider` interface,
  so adding another one does not touch the rest of the code. Claude runs through Claude Code in
  non-interactive mode (`claude -p`) with no tools, in an empty folder: it can only read the prompt and answer.

## How it works

```
                    every N minutes
Freelancer API ──> filter & sort ──> AI summary ──> Telegram card in 🆕 New
                                                        │
              buttons: 💬 discuss · 💼 bid · ⭐ bookmark · ❌ reject
                                                        │
  text or 🎙 voice (Whisper) ──> AI: Claude ─fails─> Gemini
                                                        │
                    bid draft ──> owner edits ──> ✅ ──> bid placed on Freelancer

client writes on Freelancer ──> 📨 tab: message + translation + comment + draft reply ──> ✅ ──> sent

owner in 🤖 Agent ──> AI ──> tool calls (stats, bids, pause, settings…) ──> results ──> AI ──> answer + ✅ buttons

SQLite keeps: seen projects, card status and message IDs, drafts, discussion history, events for statistics,
settings changed from the Agent tab, wishes, conversation <-> tab links
```

| File | Role |
|---|---|
| `main.py` | Entry point: start the bot, `--check` tokens and AI, `--ids`; single-instance lock, logging |
| `run_agent.ps1`, `install_autostart.ps1` | Start in a window / register the background autostart task (Windows) |
| `agent/config.py` | All settings from `.env` |
| `agent/freelancer.py` | API client; `Project` converts raw JSON into a clean object; placing bids |
| `agent/storage.py` | SQLite: seen projects, bid drafts, card status and message IDs, events, service values |
| `agent/digest.py` | Filters, priorities, the HTML card and draft |
| `agent/stats.py` | Statistics report and remaining-bids estimate (pure functions) |
| `agent/llm.py` | AI providers (Claude, Gemini) with fallback; summaries, bid drafts, discussion, voice |
| `agent/voice.py` | Local speech recognition (Whisper): Telegram ogg -> 16 kHz mono -> text |
| `agent/assistant.py` | The Agent tab: tool-calling loop, tool whitelist, typed settings whitelist |
| `agent/clients.py` | Client conversations: polling Freelancer messages, a tab per conversation, draft replies |
| `agent/bot.py` | Telegram bot: tabs, card buttons, discussion, bid drafts, scheduled search and cleanup |
| `tests/` | pytest: filters and ordering, HTML escaping, bids-left simulation, agent guardrails, storage |
| `examples/` | About me + example proposals the drafts imitate (real ones stay local) |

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

Voice messages need `faster-whisper` (in `requirements.txt`). The Whisper model is downloaded once into
`data/whisper` on the first voice message (`large-v3-turbo` is ~1.6 GB and needs ~3-4 GB of free RAM;
`WHISPER_MODEL=small` is lighter). Without it, voice goes to Gemini.

For bid drafts, put `about_me.md` and a few of your past proposals (`bid_01.md`, ...) into `examples/`,
following `examples/*.example.md`. Your own files are git-ignored.

## Run

```bash
python main.py --ids     # find your chat ID and Telegram ID for .env
python main.py --check   # verify all tokens and each AI provider without posting anything
python main.py           # start the agent
```

### Run in the background (Windows)

```powershell
powershell -ExecutionPolicy Bypass -File .\install_autostart.ps1          # start with Windows, restart on crash
Start-ScheduledTask -TaskName "Freelancer AI Agent"                       # start now
Stop-ScheduledTask -TaskName "Freelancer AI Agent"                        # stop
powershell -ExecutionPolicy Bypass -File .\install_autostart.ps1 -Remove  # remove the autostart
.\run_agent.ps1   # run in a window; if it already runs in the background, shows the live log
```

The log is in `data/agent.log`. One bot token = one running agent: do not run two copies
(for example, from two folders) with the same `TELEGRAM_BOT_TOKEN`.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

The tests cover the logic that decides things without calling any external service: which projects pass the
filters and in what order, escaping of client text in Telegram HTML, the remaining-bids simulation,
the guardrails of the Agent tab (unknown tools and settings are refused, a setting is only proposed),
and the SQLite storage on a temporary database. GitHub Actions runs them on every push
on Windows and Linux with Python 3.12 and 3.13.
