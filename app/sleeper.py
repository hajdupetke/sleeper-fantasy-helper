from __future__ import annotations

import json
import logging
import random
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from .models import DraftPick, Player

LOGGER = logging.getLogger(__name__)


class SleeperAPIError(RuntimeError):
    pass


class SleeperClient:
    BASE_URL = "https://api.sleeper.app/v1"

    def __init__(self, timeout: float = 10.0, max_retries: int = 4) -> None:
        self.max_retries = max_retries
        self.client = httpx.Client(timeout=timeout, headers={"User-Agent": "sleeper-draft-assist/1.0"})

    def _get(self, path: str) -> Any:
        for attempt in range(self.max_retries):
            try:
                response = self.client.get(f"{self.BASE_URL}{path}")
                response.raise_for_status()
                return response.json()
            except (httpx.HTTPError, ValueError) as exc:
                if attempt == self.max_retries - 1:
                    raise SleeperAPIError(f"Sleeper request failed for {path}: {exc}") from exc
                delay = min(2**attempt + random.random(), 15)
                LOGGER.warning("sleeper_retry path=%s attempt=%d delay=%.1f error=%s", path, attempt + 1, delay, exc)
                time.sleep(delay)
        raise AssertionError("unreachable")

    def get_user(self, username_or_id: str) -> dict[str, Any]:
        data = self._get(f"/user/{username_or_id}")
        if not isinstance(data, dict) or not data.get("user_id"):
            raise SleeperAPIError(f"Sleeper user not found: {username_or_id}")
        return data

    def get_draft(self, draft_id: str) -> dict[str, Any]:
        data = self._get(f"/draft/{draft_id}")
        if not isinstance(data, dict) or not data.get("draft_id"):
            raise SleeperAPIError(f"Sleeper draft not found: {draft_id}")
        return data

    def get_picks(self, draft_id: str) -> list[DraftPick]:
        data = self._get(f"/draft/{draft_id}/picks")
        if not isinstance(data, list):
            raise SleeperAPIError("Malformed Sleeper picks response")
        return sorted((DraftPick.from_api(item) for item in data), key=lambda pick: pick.pick_no)

    def get_traded_picks(self, draft_id: str) -> list[dict[str, Any]]:
        data = self._get(f"/draft/{draft_id}/traded_picks")
        if not isinstance(data, list):
            raise SleeperAPIError("Malformed Sleeper traded picks response")
        return data

    def get_players(self) -> dict[str, Player]:
        data = self._get("/players/nfl")
        if not isinstance(data, dict):
            raise SleeperAPIError("Malformed Sleeper players response")
        return {str(player_id): Player.from_sleeper(str(player_id), raw) for player_id, raw in data.items()}

    def get_players_cached(self, path: Path, max_age_hours: int = 24) -> dict[str, Player]:
        if path.exists():
            age = time.time() - path.stat().st_mtime
            if age < max_age_hours * 3600:
                with path.open(encoding="utf-8") as handle:
                    raw = json.load(handle)
                LOGGER.info("player_cache_loaded path=%s players=%d", path, len(raw))
                return {key: Player(**value) for key, value in raw.items()}
        players = self.get_players()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as handle:
            json.dump(
                {key: {field: getattr(value, field) for field in value.__slots__} for key, value in players.items()},
                handle,
                separators=(",", ":"),
            )
        LOGGER.info(
            "player_cache_refreshed path=%s players=%d at=%s",
            path,
            len(players),
            datetime.now(timezone.utc).isoformat(),
        )
        return players

    def close(self) -> None:
        self.client.close()
