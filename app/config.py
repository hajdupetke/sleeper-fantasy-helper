from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(slots=True)
class Settings:
    sleeper_user_id: str = ""
    sleeper_username: str = ""
    sleeper_draft_id: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    poll_interval_seconds: float = 5.0
    inactive_poll_seconds: float = 45.0
    completed_poll_seconds: float = 300.0
    port: int = 8080
    dry_run: bool = False
    log_level: str = "INFO"
    rankings_path: Path = Path("data/rankings.csv")
    strategy_path: Path = Path("data/strategy.json")
    state_db_path: Path = Path("data/state.db")
    player_cache_path: Path = Path("data/player_cache.json")
    player_cache_max_age_hours: int = 24
    request_timeout_seconds: float = 10.0
    max_retries: int = 4
    material_change_threshold: float = 8.0
    notification_window: int = 3
    dashboard_enabled: bool = True
    weights: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_env(cls, *, validate: bool = True) -> "Settings":
        # Local convenience: the project .env wins over stale values previously
        # exported by `source .env`, so edits take effect on every restart.
        # Railway does not ship .env and its managed variables retain priority.
        on_railway = bool(os.getenv("RAILWAY_ENVIRONMENT") or os.getenv("RAILWAY_PROJECT_ID"))
        load_dotenv(dotenv_path=Path.cwd() / ".env", override=not on_railway)
        value = cls(
            sleeper_user_id=os.getenv("SLEEPER_USER_ID", "").strip(),
            sleeper_username=os.getenv("SLEEPER_USERNAME", "").strip(),
            sleeper_draft_id=os.getenv("SLEEPER_DRAFT_ID", "").strip(),
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
            telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", "").strip(),
            poll_interval_seconds=float(os.getenv("POLL_INTERVAL_SECONDS", "5")),
            inactive_poll_seconds=float(os.getenv("INACTIVE_POLL_SECONDS", "45")),
            completed_poll_seconds=float(os.getenv("COMPLETED_POLL_SECONDS", "300")),
            port=int(os.getenv("PORT", "8080")),
            dry_run=_bool("DRY_RUN"),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
            rankings_path=Path(os.getenv("RANKINGS_PATH", "data/rankings.csv")),
            strategy_path=Path(os.getenv("STRATEGY_PATH", "data/strategy.json")),
            state_db_path=Path(os.getenv("STATE_DB_PATH", "data/state.db")),
            player_cache_path=Path(os.getenv("PLAYER_CACHE_PATH", "data/player_cache.json")),
            player_cache_max_age_hours=int(os.getenv("PLAYER_CACHE_MAX_AGE_HOURS", "24")),
            request_timeout_seconds=float(os.getenv("REQUEST_TIMEOUT_SECONDS", "10")),
            max_retries=int(os.getenv("MAX_RETRIES", "4")),
            material_change_threshold=float(os.getenv("MATERIAL_CHANGE_THRESHOLD", "8")),
            notification_window=int(os.getenv("NOTIFICATION_WINDOW", "3")),
            dashboard_enabled=_bool("DASHBOARD_ENABLED", True),
        )
        if value.strategy_path.exists():
            with value.strategy_path.open(encoding="utf-8") as handle:
                value.weights = json.load(handle)
        if validate:
            value.validate()
        return value

    def validate(self) -> None:
        errors: list[str] = []
        if not (self.sleeper_user_id or self.sleeper_username):
            errors.append("set SLEEPER_USER_ID or SLEEPER_USERNAME")
        if not self.sleeper_draft_id:
            errors.append("set SLEEPER_DRAFT_ID")
        if not self.dry_run and not self.telegram_bot_token:
            errors.append("set TELEGRAM_BOT_TOKEN or enable DRY_RUN")
        if not self.dry_run and not self.telegram_chat_id:
            errors.append("set TELEGRAM_CHAT_ID or enable DRY_RUN")
        if not self.rankings_path.exists():
            errors.append(f"rankings file not found: {self.rankings_path}")
        if errors:
            raise ValueError("Configuration error: " + "; ".join(errors))
