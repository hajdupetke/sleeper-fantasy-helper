from __future__ import annotations

from collections import Counter, defaultdict
from typing import Iterable

from .models import (
    DraftPick,
    LeagueScarcity,
    Player,
    PositionScarcity,
    TurnState,
    normalize_position,
)


def snake_slot_for_pick(pick_no: int, teams: int) -> int:
    if pick_no < 1 or teams < 1:
        raise ValueError("pick_no and teams must be positive")
    round_no, index = divmod(pick_no - 1, teams)
    return index + 1 if round_no % 2 == 0 else teams - index


def pick_number(round_no: int, slot: int, teams: int) -> int:
    if not (1 <= slot <= teams) or round_no < 1:
        raise ValueError("invalid round or slot")
    offset = slot if round_no % 2 else teams - slot + 1
    return (round_no - 1) * teams + offset


def roster_id_for_pick(
    pick_no: int,
    teams: int,
    slot_to_roster_id: dict[str, int],
    traded_picks: Iterable[dict] = (),
) -> int | None:
    slot = snake_slot_for_pick(pick_no, teams)
    original = slot_to_roster_id.get(str(slot))
    round_no = (pick_no - 1) // teams + 1
    for trade in traded_picks:
        if int(trade.get("round", -1)) == round_no and int(trade.get("roster_id", -1)) == int(original or -1):
            return int(trade["owner_id"])
    return int(original) if original is not None else None


def calculate_turn_state(
    picks: list[DraftPick],
    draft: dict,
    user_id: str,
    traded_picks: Iterable[dict] = (),
) -> TurnState:
    settings = draft.get("settings") or {}
    teams = int(settings.get("teams") or 10)
    rounds = int(settings.get("rounds") or 16)
    total = teams * rounds
    current = max((pick.pick_no for pick in picks), default=0) + 1
    current = min(current, total + 1)
    order = {str(k): int(v) for k, v in (draft.get("draft_order") or {}).items()}
    slot = order.get(str(user_id))
    slot_to_roster = {str(k): int(v) for k, v in (draft.get("slot_to_roster_id") or {}).items()}
    my_roster = slot_to_roster.get(str(slot)) if slot else None

    upcoming_picks: list[int] = []
    if current <= total:
        for candidate in range(current, total + 1):
            owner = roster_id_for_pick(candidate, teams, slot_to_roster, traded_picks)
            if (my_roster is not None and owner == my_roster) or (
                my_roster is None and slot is not None and snake_slot_for_pick(candidate, teams) == slot
            ):
                upcoming_picks.append(candidate)
                if len(upcoming_picks) == 2:
                    break
    next_pick = upcoming_picks[0] if upcoming_picks else None
    following_pick = upcoming_picks[1] if len(upcoming_picks) > 1 else None
    clock_slot = snake_slot_for_pick(current, teams) if current <= total else None
    roster_to_user = {
        slot_to_roster[str(draft_slot)]: uid
        for uid, draft_slot in order.items()
        if str(draft_slot) in slot_to_roster
    }
    clock_roster = (
        roster_id_for_pick(current, teams, slot_to_roster, traded_picks)
        if current <= total
        else None
    )
    return TurnState(
        current_pick=current,
        current_round=min((current - 1) // teams + 1, rounds) if current <= total else rounds,
        on_clock_slot=clock_slot,
        on_clock_user_id=roster_to_user.get(clock_roster) if clock_roster is not None else None,
        next_my_pick=next_pick,
        picks_until=(next_pick - current) if next_pick is not None else None,
        is_on_clock=next_pick == current,
        following_my_pick=following_pick,
    )


def extract_my_roster(picks: Iterable[DraftPick], user_id: str, roster_id: int | None = None) -> list[str]:
    return [
        pick.player_id
        for pick in sorted(picks, key=lambda item: item.pick_no)
        if pick.picked_by == str(user_id) or (roster_id is not None and pick.roster_id == roster_id)
    ]


def position_counts(player_ids: Iterable[str], players: dict[str, Player]) -> Counter[str]:
    return Counter(normalize_position(players[player_id].position) for player_id in player_ids if player_id in players)


def grouped_roster(player_ids: Iterable[str], players: dict[str, Player]) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = defaultdict(list)
    for player_id in player_ids:
        player = players.get(player_id)
        if player:
            groups[normalize_position(player.position)].append(player.name)
        else:
            groups["UNKNOWN"].append(player_id)
    return dict(groups)


def calculate_league_scarcity(
    picks: Iterable[DraftPick],
    players: dict[str, Player],
    roster_ids: Iterable[int],
    my_roster_id: int | None,
) -> LeagueScarcity:
    """Count actual QB/TE players removed and how teams distribute them."""
    roster_ids = list(roster_ids)
    counts = {"QB": Counter(), "TE": Counter()}
    for pick in picks:
        player = players.get(pick.player_id)
        position = normalize_position(
            player.position if player else str(pick.metadata.get("position") or "")
        )
        if position in counts and pick.roster_id is not None:
            counts[position][pick.roster_id] += 1

    def summarize(position: str) -> PositionScarcity:
        by_roster = counts[position]
        drafted = sum(by_roster.values())
        mine = by_roster.get(my_roster_id, 0) if my_roster_id is not None else 0
        values = [by_roster.get(roster_id, 0) for roster_id in roster_ids]
        return PositionScarcity(
            drafted=drafted,
            opponents_rostered=drafted - mine,
            teams_with_0=sum(value == 0 for value in values),
            teams_with_1=sum(value == 1 for value in values),
            teams_with_2_plus=sum(value >= 2 for value in values),
        )

    return LeagueScarcity(qb=summarize("QB"), te=summarize("TE"))
