from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Iterable

from .models import Player, Recommendation, TurnState
from .roster import grouped_roster
from .state import StateStore
from .telegram import TelegramNotifier

LOGGER = logging.getLogger(__name__)


def proximity_label(distance: int) -> str | None:
    return {3: "3 PICKS UNTIL YOU", 2: "2 PICKS UNTIL YOU", 1: "1 PICK UNTIL YOU", 0: "YOU'RE ON THE CLOCK"}.get(distance)


def format_roster(player_ids: Iterable[str], players: dict[str, Player]) -> str:
    groups = grouped_roster(player_ids, players)
    rows = []
    for position in ("QB", "RB", "WR", "TE", "K", "DEF"):
        rows.append(f"{position}: {', '.join(groups.get(position, [])) or '—'}")
    return "\n".join(rows)


def format_targets(recommendations: list[Recommendation], limit: int = 3) -> str:
    if not recommendations:
        return "No eligible ranked targets. Check rankings/player mappings."
    rows: list[str] = []
    for index, item in enumerate(recommendations[:limit], start=1):
        details = [f"Rank: {item.ranking.rank}"]
        if item.ranking.ecr is not None:
            details.append(f"ECR: {_number(item.ranking.ecr)}")
        if item.ranking.market_adp is not None:
            details.append(f"ADP: {_number(item.ranking.market_adp)}")
        if item.ranking.vbd is not None:
            details.append(f"VBD: {_number(item.ranking.vbd)}")
        elif item.ranking.vbd_rank is not None:
            details.append(f"VBD rank: {_number(item.ranking.vbd_rank)}")
        if item.status:
            details.append(f"Status: ⚠️ {item.status}")
        rows.append(
            f"{index}. {item.player.name} — {item.player.position}, {item.player.team}\n"
            f"   {' · '.join(details)}\n   Reason: {item.reason}"
        )
    return "\n\n".join(rows)


def _number(value: float) -> str:
    numeric = float(value)
    return str(int(numeric)) if numeric.is_integer() else f"{numeric:.1f}"


def turn_note(recommendations: list[Recommendation], next_pick: int | None) -> str:
    if not recommendations or next_pick is None:
        return ""
    top_value = recommendations[0].ranking.ecr or float(recommendations[0].ranking.rank)
    for item in recommendations[1:4]:
        item_value = item.ranking.ecr or float(item.ranking.rank)
        if item.availability_outlook == "plausible_to_survive" and abs(item_value - top_value) <= 3:
            return (
                f"\n\nTURN NOTE:\n{item.player.name} has a plausible chance "
                f"to survive to pick {next_pick}."
            )
    return ""


def build_turn_message(
    turn: TurnState,
    my_roster: list[str],
    players: dict[str, Player],
    recommendations: list[Recommendation],
) -> str:
    label = proximity_label(turn.picks_until or 0) or "DRAFT UPDATE"
    pick = turn.next_my_pick or turn.current_pick
    top = recommendations[0] if recommendations else None
    recommendation = top.player.name.upper() if top else "Review your board"
    backup_note = (
        f"\n\nBACKUP NOTE:\n{top.decision_note}"
        if top and top.decision_note
        else ""
    )
    return (
        f"🏈 {label}\n\n"
        f"Round {turn.current_round}, Pick {pick}\n\n"
        f"Your roster:\n{format_roster(my_roster, players)}\n\n"
        f"Best targets:\n\n{format_targets(recommendations)}\n\n"
        f"RECOMMENDATION: {recommendation}"
        f"{turn_note(recommendations, turn.following_my_pick)}"
        f"{backup_note}"
    )


class NotificationManager:
    def __init__(
        self,
        store: StateStore,
        notifier: TelegramNotifier,
        namespace: str = "",
        *,
        async_delivery: bool = False,
    ) -> None:
        self.store = store
        self.notifier = notifier
        self.namespace = namespace
        self.async_delivery = async_delivery
        self._queue: queue.Queue[tuple[str, str, float] | None] = queue.Queue()
        self._worker: threading.Thread | None = None
        if async_delivery:
            self._worker = threading.Thread(
                target=self._deliver_messages,
                name="telegram-delivery",
                daemon=True,
            )
            self._worker.start()

    def send_once(self, event_key: str, message: str) -> bool:
        scoped_key = f"{self.namespace}:{event_key}" if self.namespace else event_key
        state_key = f"notification:{scoped_key}"
        if not self.store.mark_once(state_key):
            return False
        if self.async_delivery:
            self._queue.put((state_key, message, time.monotonic()))
            LOGGER.info("telegram_queued event_key=%s", scoped_key)
            return True
        try:
            self.notifier.send(message)
        except Exception:
            # Release the claim so a later polling cycle can retry the failed send.
            self.store.delete(state_key)
            raise
        return True

    def _deliver_messages(self) -> None:
        while True:
            job = self._queue.get()
            try:
                if job is None:
                    return
                state_key, message, queued_at = job
                try:
                    self.notifier.send(message)
                    LOGGER.info(
                        "telegram_delivered queue_latency_ms=%.0f",
                        (time.monotonic() - queued_at) * 1000,
                    )
                except Exception:
                    self.store.delete(state_key)
                    LOGGER.exception("telegram_delivery_failed notification_released=true")
            finally:
                self._queue.task_done()

    def close(self) -> None:
        if self._worker is None:
            return
        self._queue.put(None)
        self._worker.join(timeout=15)
        if self._worker.is_alive():
            LOGGER.warning("telegram_delivery_worker_shutdown_timeout")

    def notify_turn(
        self,
        turn: TurnState,
        roster: list[str],
        players: dict[str, Player],
        recommendations: list[Recommendation],
        window: int = 3,
    ) -> bool:
        if (
            turn.picks_until is None
            or turn.picks_until < 0
            or turn.picks_until > window
            or turn.next_my_pick is None
        ):
            return False
        key = f"turn:{turn.next_my_pick}:distance:{turn.picks_until}"
        return self.send_once(key, build_turn_message(turn, roster, players, recommendations))

    def notify_target_taken(self, taken_name: str, recommendations: list[Recommendation], pick_no: int) -> bool:
        return self.send_once(
            f"target_taken:{pick_no}:{taken_name}",
            f"⚠️ TARGET TAKEN\n\n{taken_name} was drafted.\n\n"
            f"Updated targets:\n\n{format_targets(recommendations)}",
        )
