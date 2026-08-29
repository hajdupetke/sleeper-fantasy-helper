from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from pathlib import Path

from .config import Settings
from .notifications import NotificationManager
from .rankings import load_rankings
from .service import DraftAssistant, StatusSnapshot
from .simulation import run_simulation
from .sleeper import SleeperClient
from .state import StateStore
from .telegram import TelegramNotifier
from .web import serve


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s event=%(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )


def cli() -> None:
    parser = argparse.ArgumentParser(description="Read-only Sleeper live draft assistant")
    parser.add_argument("--simulate", action="store_true", help="replay the bundled mock draft")
    parser.add_argument("--fixture", type=Path, default=Path("tests/fixtures/mock_draft.json"))
    parser.add_argument("--simulation-delay", type=float, default=0.15)
    args = parser.parse_args()
    if args.simulate:
        configure_logging("DEBUG")
        run_simulation(args.fixture, args.simulation_delay)
        return

    try:
        settings = Settings.from_env()
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from exc
    configure_logging(settings.log_level)
    logger = logging.getLogger(__name__)
    sleeper = SleeperClient(settings.request_timeout_seconds, settings.max_retries)
    store = StateStore(settings.state_db_path)
    telegram = TelegramNotifier(
        settings.telegram_bot_token,
        settings.telegram_chat_id,
        dry_run=settings.dry_run,
        timeout=settings.request_timeout_seconds,
        max_retries=settings.max_retries,
    )
    identifier = settings.sleeper_user_id or settings.sleeper_username
    user = sleeper.get_user(identifier)
    user_id = str(user["user_id"])
    if settings.sleeper_user_id and user_id != settings.sleeper_user_id:
        raise RuntimeError("Resolved Sleeper user does not match SLEEPER_USER_ID")
    draft = sleeper.get_draft(settings.sleeper_draft_id)
    players = sleeper.get_players_cached(settings.player_cache_path, settings.player_cache_max_age_hours)
    rankings = load_rankings(settings.rankings_path)
    traded_picks = sleeper.get_traded_picks(settings.sleeper_draft_id)
    status = StatusSnapshot()
    notifications = NotificationManager(
        store,
        telegram,
        namespace=settings.sleeper_draft_id,
        async_delivery=True,
    )
    assistant = DraftAssistant(
        settings,
        sleeper,
        store,
        notifications,
        status,
        players,
        rankings,
        user_id=user_id,
        traded_picks=traded_picks,
    )
    # Validate the draft/user relationship before opening the service.
    if user_id not in (draft.get("draft_order") or {}):
        logger.warning("user_not_in_draft_order user_id=%s; roster extraction may rely on pick data", user_id)
    poller = threading.Thread(target=assistant.run, name="draft-poller", daemon=True)
    poller.start()

    def shutdown(signum: int, _frame: object) -> None:
        logger.info("shutdown_signal signal=%d", signum)
        assistant.stop()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    try:
        serve(status, settings.port, settings.dashboard_enabled)
    finally:
        assistant.stop()
        poller.join(timeout=10)
        notifications.close()
        telegram.close()
        sleeper.close()
        store.close()
