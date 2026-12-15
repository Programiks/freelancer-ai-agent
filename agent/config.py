"""Settings loaded from the local .env file."""
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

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

    def missing(self) -> list[str]:
        """Names of required variables that are not set."""
        required = {
            "FREELANCER_TOKEN": self.freelancer_token,
            "TELEGRAM_BOT_TOKEN": self.telegram_token,
            "TELEGRAM_CHANNEL": self.telegram_channel,
        }
        return [name for name, value in required.items() if not value]
