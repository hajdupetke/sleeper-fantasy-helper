from __future__ import annotations

import json
import logging
import time
from pathlib import Path

from .config import Settings
from .models import DraftPick, Player
from .notifications import NotificationManager
from .rankings import _ranking
from .service import DraftAssistant, StatusSnapshot
from .state import StateStore
from .telegram import TelegramNotifier

LOGGER = logging.getLogger(__name__)


class NoopSleeper:
    """Simulation dependency: process() is driven by fixture snapshots."""


def run_simulation(fixture_path: Path, delay: float = 0.15) -> None:
    with fixture_path.open(encoding="utf-8") as handle:
        fixture = json.load(handle)
    settings = Settings.from_env(validate=False)
    settings.dry_run = True
    settings.material_change_threshold = 5
    players = {key: Player.from_sleeper(key, value) for key, value in fixture["players"].items()}
    rankings = [_ranking(value) for value in fixture["rankings"]]
    picks = [DraftPick.from_api(value) for value in fixture["picks"]]
    store = StateStore(":memory:")
    notifier = TelegramNotifier("", "simulation", dry_run=True)
    assistant = DraftAssistant(
        settings,
        NoopSleeper(),  # type: ignore[arg-type]
        store,
        NotificationManager(store, notifier, namespace="demo-draft"),
        StatusSnapshot(),
        players,
        rankings,
        user_id=fixture["user_id"],
    )
    LOGGER.info("simulation_started fixture=%s picks=%d", fixture_path, len(picks))
    # Start close enough to the user's first turn to exercise 3/2/1/clock alerts.
    for visible in range(5, len(picks) + 1):
        draft = dict(fixture["draft"])
        if visible == len(picks):
            draft["status"] = "complete"
        assistant.process(draft, picks[:visible])
        time.sleep(delay)
    LOGGER.info("simulation_completed")
    notifier.close()
    store.close()
