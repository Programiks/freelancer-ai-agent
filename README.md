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
- **AI summaries in Ukrainian and English** (Google Gemini) with red flags such as vague scope
  or unrealistic budget. The model returns structured JSON validated by pydantic.
  If one model runs out of its free quota, the next one is used; without AI the card still arrives.
- **Smart filtering and ordering**: only MetaTrader / TradingView / Bookmap projects,
  🔥 projects with few bids first (an early bid wins far more often),
  region priority by budget currency, low-priority projects arrive silently.
- **Owner-only control**: `/search`, `/status`.

## How it works

```
Freelancer API ──> filter & sort ──> Gemini summaries ──> Telegram cards
        │                                                     ▲
        └──────────── SQLite: seen projects ──────────────────┘
```

| File | Role |
|---|---|
| `agent/freelancer.py` | API client; `Project` converts raw JSON into a clean object |
| `agent/storage.py` | SQLite: seen projects and service values |
| `agent/digest.py` | Filters, priorities and the HTML card |
| `agent/llm.py` | AI summaries with structured output and model fallback |
| `agent/bot.py` | Telegram bot: scheduled search, owner commands |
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
- a Telegram bot token from @BotFather, added to your channel or group
- a free Gemini API key: https://aistudio.google.com/apikey

Tokens are kept only in the local `.env` file, which is never committed.

## Run

```bash
python main.py --ids     # find your chat ID and Telegram ID for .env
python main.py --check   # verify all tokens without posting anything
python main.py           # start the agent
```
