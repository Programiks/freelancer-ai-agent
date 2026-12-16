"""Settings loaded from the local .env file."""
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
EXAMPLES_DIR = ROOT / "examples"  # about me + example proposals for bid drafts

load_dotenv(ROOT / ".env")


def _str(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _int(name: str, default: int) -> int:
    value = _str(name)
    return int(value) if value else default


def _float(name: str, default: float) -> float:
    value = _str(name)
    return float(value) if value else default


def _list(name: str, default: str) -> list[str]:
    return [x.strip() for x in _str(name, default).split(",") if x.strip()]


@dataclass(frozen=True)
class Config:
    freelancer_token: str = field(default_factory=lambda: _str("FREELANCER_TOKEN"))
    telegram_token: str = field(default_factory=lambda: _str("TELEGRAM_BOT_TOKEN"))
    telegram_channel: str = field(default_factory=lambda: _str("TELEGRAM_CHANNEL"))
    owner_id: int = field(default_factory=lambda: _int("TELEGRAM_OWNER_ID", 0))
    gemini_key: str = field(default_factory=lambda: _str("GEMINI_API_KEY"))
    # tried in order: when one model runs out of its free quota, the next one is used
    gemini_models: list[str] = field(
        default_factory=lambda: _list("GEMINI_MODELS", "gemini-3.5-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite")
    )
    # Claude is the main AI (through Claude Code and your subscription); Gemini is the fallback
    use_claude: bool = field(default_factory=lambda: _str("USE_CLAUDE", "true").lower() != "false")
    claude_cli: str = field(default_factory=lambda: _str("CLAUDE_CLI"))  # empty = find it automatically
    claude_model: str = field(default_factory=lambda: _str("CLAUDE_MODEL", "opus"))  # summaries and drafts
    claude_fast_model: str = field(default_factory=lambda: _str("CLAUDE_FAST_MODEL", "sonnet"))  # discussion
    # Voice messages: whisper = locally on your computer (free, nothing leaves it), gemini = through Gemini
    voice_engine: str = field(default_factory=lambda: _str("VOICE_ENGINE", "whisper").lower())
    whisper_model: str = field(default_factory=lambda: _str("WHISPER_MODEL", "large-v3-turbo"))
    whisper_language: str = field(default_factory=lambda: _str("WHISPER_LANGUAGE", "uk"))  # empty = detect
    poll_minutes: int = field(default_factory=lambda: _int("POLL_MINUTES", 15))
    max_per_run: int = field(default_factory=lambda: _int("MAX_PER_RUN", 15))
    first_run_hours: float = field(default_factory=lambda: _float("FIRST_RUN_HOURS", 24))
    first_run_max: int = field(default_factory=lambda: _int("FIRST_RUN_MAX", 20))
    min_budget_usd: float = field(default_factory=lambda: _float("MIN_BUDGET_USD", 0))
    max_bids: int = field(default_factory=lambda: _int("MAX_BIDS", 0))
    project_type: str = field(default_factory=lambda: _str("PROJECT_TYPE").lower())
    # Search uses the skills from the Freelancer profile PLUS these skill IDs
    # (MetaTrader, MT4, MT5, MQL4, MQL5, Pine Script, TradingView by default)
    extra_skill_ids: list[int] = field(
        default_factory=lambda: [
            int(x) for x in _list("EXTRA_SKILL_IDS", "148,2323,2623,1824,3111,1384,3521")
        ]
    )

    # A typical winner bids this many minutes after the project is published (0 = do not compare).
    # Worth measuring on your own history: open a few projects you lost and look at the winner's bid time.
    winner_minutes: int = field(default_factory=lambda: _int("WINNER_MINUTES", 107))
    # Days a quiet client conversation keeps its Telegram tab (the conversation itself stays on Freelancer)
    chat_keep_days: float = field(default_factory=lambda: _float("CHAT_KEEP_DAYS", 7))
    # Days the cards stay in the rejected tab before they are deleted (0 = never)
    rejected_keep_days: float = field(default_factory=lambda: _float("REJECTED_KEEP_DAYS", 3))
    # Delivery days for a bid draft when the project does not say (the AI may suggest another)
    default_bid_period: int = field(default_factory=lambda: _int("DEFAULT_BID_PERIOD_DAYS", 7))
    # A separate search by Python/Java/trading skills, where Bookmap projects (and MetaTrader ones
    # without MetaTrader tags) show up
    trading_skill_ids: list[int] = field(
        default_factory=lambda: [int(x) for x in _list("TRADING_SKILL_IDS", "13,7,1668,3519,3520,3522")]
    )
    # true = only projects whose title or description has one of filter_keywords
    platform_only: bool = field(default_factory=lambda: _str("PLATFORM_ONLY", "true").lower() != "false")
    # The owner's niche. Whole words, any case; "trading view" also matches "TradingView";
    # "scalp*" = any ending; "EA+forex" = both words must be there. Default: MetaTrader, TradingView, Bookmap.
    filter_keywords: list[str] = field(
        default_factory=lambda: _list(
            "FILTER_KEYWORDS",
            "meta trader, mt 4, mt 5, mql, mql 4, mql 5, .mq4, .mq5, .ex4, .ex5, expert advisor, "
            "trading view, pine script, pine, book map, "
            "EA+forex, EA+fx, EA+broker, EA+stop loss, EA+take profit, EA+lot, EA+xauusd, EA+eurusd, EA+scalp*",
        )
    )
    # Neighbouring niches: a project that only has a matching skill tag is skipped if its text names one
    filter_exclude: list[str] = field(
        default_factory=lambda: _list("FILTER_EXCLUDE", "ninja trader, ctrader, thinkorswim, multicharts, quantconnect")
    )
    # The client's country is not in the API, so the region is guessed by the budget currency
    high_priority_currencies: list[str] = field(
        default_factory=lambda: [
            c.upper() for c in _list("HIGH_PRIORITY_CURRENCIES", "USD,EUR,GBP,CAD,CHF,SEK,NOK,DKK,PLN,CZK")
        ]
    )
    low_priority_currencies: list[str] = field(
        default_factory=lambda: [c.upper() for c in _list("LOW_PRIORITY_CURRENCIES", "INR")]
    )
    # Projects with this many bids or fewer are marked 🔥 and go first
    hot_max_bids: int = field(default_factory=lambda: _int("HOT_MAX_BIDS", 10))

    def missing(self) -> list[str]:
        """Names of required variables that are not set."""
        required = {
            "FREELANCER_TOKEN": self.freelancer_token,
            "TELEGRAM_BOT_TOKEN": self.telegram_token,
            "TELEGRAM_CHANNEL": self.telegram_channel,
        }
        if not self.use_claude:  # without Claude, Gemini is the only AI and its key is required
            required["GEMINI_API_KEY"] = self.gemini_key
        return [name for name, value in required.items() if not value]
