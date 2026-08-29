from __future__ import annotations

import logging
import signal
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any

from .config import Settings
from .models import DraftPick, Player, Ranking, Recommendation
from .notifications import NotificationManager, format_roster
from .rankings import canonical_name, fallback_player_id, match_rankings
from .recommender import RecommendationEngine
from .roster import (
    calculate_league_scarcity,
    calculate_turn_state,
    extract_my_roster,
    grouped_roster,
    position_counts,
)
from .sleeper import SleeperClient
from .state import StateStore

LOGGER = logging.getLogger(__name__)


class StatusSnapshot:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._value: dict[str, Any] = {"healthy": True, "ready": False, "draft_status": "starting"}

    def set(self, **values: Any) -> None:
        with self._lock:
            self._value.update(values)

    def get(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._value)


class DraftAssistant:
    def __init__(
        self,
        settings: Settings,
        sleeper: SleeperClient,
        store: StateStore,
        notifications: NotificationManager,
        status: StatusSnapshot,
        players: dict[str, Player],
        rankings: list[Ranking],
        *,
        user_id: str,
        traded_picks: list[dict] | None = None,
    ) -> None:
        self.settings = settings
        self.sleeper = sleeper
        self.store = store
        self.notifications = notifications
        self.status = status
        self.players = players
        self.rankings, missing = match_rankings(rankings, players)
        self.user_id = str(user_id)
        self.traded_picks = traded_picks or []
        self.engine = RecommendationEngine(settings.weights)
        self.stop_event = threading.Event()
        if missing:
            LOGGER.warning("ranking_players_unmatched count=%d examples=%r", len(missing), missing[:8])

    def process(self, draft: dict[str, Any], picks: list[DraftPick]) -> dict[str, Any]:
        draft_status = str(draft.get("status") or "unknown")
        teams = int((draft.get("settings") or {}).get("teams") or 10)
        order = {str(key): int(value) for key, value in (draft.get("draft_order") or {}).items()}
        my_slot = order.get(self.user_id)
        roster_map = {str(key): int(value) for key, value in (draft.get("slot_to_roster_id") or {}).items()}
        my_roster_id = roster_map.get(str(my_slot)) if my_slot else None
        turn = calculate_turn_state(picks, draft, self.user_id, self.traded_picks)
        roster = extract_my_roster(picks, self.user_id, my_roster_id)
        drafted_ids = {pick.player_id for pick in picks}
        drafted_ids.update(self._matched_drafted_ranking_ids(picks))
        league_scarcity = calculate_league_scarcity(
            picks,
            self.players,
            roster_map.values(),
            my_roster_id,
        )
        recommendations = self.engine.recommend(
            self.rankings,
            self.players,
            drafted_ids,
            roster,
            turn.current_round,
            limit=5,
            current_pick=turn.next_my_pick or turn.current_pick,
            next_user_pick=turn.following_my_pick,
            league_scarcity=league_scarcity,
        )

        observed_pick = max((pick.pick_no for pick in picks), default=0)
        previous_pick = int(self.store.get("last_observed_pick_number", 0))
        if observed_pick > previous_pick:
            for pick in picks:
                if pick.pick_no > previous_pick:
                    player = self.players.get(pick.player_id)
                    LOGGER.info(
                        "draft_pick pick=%d round=%d player=%r player_id=%s",
                        pick.pick_no,
                        pick.round,
                        player.name if player else pick.metadata.get("first_name", "") + " " + pick.metadata.get("last_name", ""),
                        pick.player_id,
                    )

        previous_roster = self.store.get("last_known_roster", [])
        if roster != previous_roster:
            LOGGER.info("my_roster_changed count=%d roster=%r", len(roster), roster)

        self._maybe_notify_target_taken(
            picks, recommendations, turn.current_pick, my_roster_id
        )
        if draft_status == "drafting":
            self.notifications.notify_turn(
                turn,
                roster,
                self.players,
                recommendations,
                window=self.settings.notification_window,
            )
        previous_status = self.store.get("last_draft_status")
        if previous_status and previous_status != draft_status:
            LOGGER.info("draft_status_changed old=%s new=%s", previous_status, draft_status)
            if previous_status == "drafting" and draft_status not in {"complete", "drafting"}:
                self.notifications.send_once(f"status:{draft_status}:{turn.current_pick}", f"⏸️ Draft status changed to {draft_status}.")
            elif previous_status != "drafting" and draft_status == "drafting":
                self.notifications.send_once(f"status:resumed:{turn.current_pick}", "▶️ Draft is active.")

        if draft_status == "complete":
            self._send_final_summary(roster, picks)

        now = datetime.now(timezone.utc).isoformat()
        public_recommendations = [item.public_dict() for item in recommendations]
        snapshot = {
            "healthy": True,
            "ready": True,
            "draft_status": draft_status,
            "current_pick": turn.current_pick,
            "current_round": turn.current_round,
            "picks_until_my_turn": turn.picks_until,
            "next_user_pick_after_turn": turn.following_my_pick,
            "is_on_clock": turn.is_on_clock,
            "on_clock_user_id": turn.on_clock_user_id,
            "my_roster": grouped_roster(roster, self.players),
            "top_targets": public_recommendations,
            "drafted_players_count": len(picks),
            "league_scarcity": {
                "qb": {field: getattr(league_scarcity.qb, field) for field in league_scarcity.qb.__slots__},
                "te": {field: getattr(league_scarcity.te, field) for field in league_scarcity.te.__slots__},
            },
            "last_poll_timestamp": now,
        }
        self.status.set(**snapshot)
        self.store.set("last_observed_pick_number", observed_pick)
        self.store.set("last_known_roster", roster)
        self.store.set("last_known_drafted_player_set", sorted(drafted_ids))
        self.store.set("last_draft_status", draft_status)
        if recommendations:
            self.store.set(
                "last_recommendation",
                {"player_id": recommendations[0].player.player_id, "name": recommendations[0].player.name, "score": recommendations[0].score},
            )
        return snapshot

    def _matched_drafted_ranking_ids(self, picks: list[DraftPick]) -> set[str]:
        names: set[str] = set()
        for pick in picks:
            player = self.players.get(pick.player_id)
            if player:
                names.add(canonical_name(player.name))
            else:
                metadata = pick.metadata
                names.add(canonical_name(f"{metadata.get('first_name', '')} {metadata.get('last_name', '')}"))
        return {
            ranking.player_id or fallback_player_id(ranking.player_name)
            for ranking in self.rankings
            if canonical_name(ranking.player_name) in names
        }

    def _maybe_notify_target_taken(
        self,
        picks: list[DraftPick],
        recommendations: list[Recommendation],
        current_pick: int,
        my_roster_id: int | None,
    ) -> None:
        previous = self.store.get("last_recommendation")
        if not previous or not recommendations:
            return
        recent_picks = [
            pick
            for pick in picks
            if pick.pick_no >= current_pick - 1
            and pick.picked_by != self.user_id
            and (my_roster_id is None or pick.roster_id != my_roster_id)
        ]
        recently_drafted = {pick.player_id for pick in recent_picks}
        recently_drafted_names = {
            canonical_name(
                self.players[pick.player_id].name
                if pick.player_id in self.players
                else f"{pick.metadata.get('first_name', '')} {pick.metadata.get('last_name', '')}"
            )
            for pick in recent_picks
        }
        if (
            previous["player_id"] not in recently_drafted
            and canonical_name(previous["name"]) not in recently_drafted_names
        ):
            return
        score_drop = float(previous.get("score", 0)) - recommendations[0].score
        if score_drop >= self.settings.material_change_threshold:
            self.notifications.notify_target_taken(previous["name"], recommendations, current_pick - 1)

    def _send_final_summary(self, roster: list[str], picks: list[DraftPick]) -> None:
        counts = position_counts(roster, self.players)
        missing = [position for position in ("QB", "TE", "K", "DEF") if not counts[position]]
        rank_by_id = {ranking.player_id: ranking.rank for ranking in self.rankings}
        my_picks = [pick for pick in picks if pick.player_id in roster]
        values = sorted(
            ((pick.pick_no - rank_by_id[pick.player_id], self.players.get(pick.player_id)) for pick in my_picks if pick.player_id in rank_by_id),
            key=lambda item: item[0],
            reverse=True,
        )[:3]
        value_names = ", ".join(player.name for _, player in values if player) or "Not enough ranking matches"
        needs = ", ".join(missing) if missing else "No required positions missing"
        depth_needs = sorted((position for position in ("RB", "WR", "QB", "TE") if counts[position] < {"RB": 4, "WR": 4, "QB": 1, "TE": 1}[position]))
        message = (
            f"✅ DRAFT COMPLETE\n\nFinal roster:\n{format_roster(roster, self.players)}\n\n"
            f"Position counts: {dict(counts)}\nBest ranking values: {value_names}\n"
            f"Roster check: {needs}\nWaiver priorities by position: {', '.join(depth_needs[:3]) or 'Monitor best available value'}"
        )
        self.notifications.send_once("draft_complete", message)

    def run(self) -> None:
        LOGGER.info("poller_started draft_id=%s user_id=%s", self.settings.sleeper_draft_id, self.user_id)
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="sleeper-api") as executor:
            while not self.stop_event.is_set():
                cycle_started = time.monotonic()
                try:
                    draft_future = executor.submit(
                        self.sleeper.get_draft, self.settings.sleeper_draft_id
                    )
                    picks_future = executor.submit(
                        self.sleeper.get_picks, self.settings.sleeper_draft_id
                    )
                    draft = draft_future.result()
                    picks = picks_future.result()
                    snapshot = self.process(draft, picks)
                    status = snapshot["draft_status"]
                    interval = (
                        self.settings.poll_interval_seconds
                        if status == "drafting"
                        else self.settings.completed_poll_seconds
                        if status == "complete"
                        else self.settings.inactive_poll_seconds
                    )
                except Exception as exc:
                    LOGGER.exception("poll_failed error=%s", exc)
                    self.status.set(
                        healthy=False,
                        last_error=str(exc),
                        last_error_timestamp=datetime.now(timezone.utc).isoformat(),
                    )
                    interval = min(self.settings.inactive_poll_seconds, 60)
                elapsed = time.monotonic() - cycle_started
                wait_seconds = max(0.05, interval - elapsed)
                LOGGER.debug(
                    "poll_cycle duration_ms=%.0f target_interval_seconds=%.2f next_wait_seconds=%.2f",
                    elapsed * 1000,
                    interval,
                    wait_seconds,
                )
                self.stop_event.wait(wait_seconds)
        LOGGER.info("poller_stopped")

    def stop(self) -> None:
        self.stop_event.set()
