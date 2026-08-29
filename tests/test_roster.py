from __future__ import annotations

from app.models import DraftPick
from app.models import Player
from app.roster import (
    calculate_league_scarcity,
    calculate_turn_state,
    extract_my_roster,
    pick_number,
    snake_slot_for_pick,
)


def draft() -> dict:
    return {
        "settings": {"teams": 10, "rounds": 16},
        "draft_order": {"me": 9},
        "slot_to_roster_id": {str(i): i for i in range(1, 11)},
    }


def test_snake_pick_calculation_for_slot_nine() -> None:
    expected = [9, 12, 29, 32, 49, 52, 69, 72, 89, 92, 109, 112, 129, 132, 149, 152]
    actual = [pick_number(round_no, 9, 10) for round_no in range(1, 17)]
    assert actual == expected
    assert [snake_slot_for_pick(number, 10) for number in expected] == [9] * 16


def test_turn_state_includes_following_dynamic_pick() -> None:
    picks = [DraftPick(i, 1, i, str(i), f"u{i}", i) for i in range(1, 9)]
    turn = calculate_turn_state(picks, draft(), "me")
    assert turn.next_my_pick == 9
    assert turn.following_my_pick == 12


def test_roster_extraction_by_user_or_roster() -> None:
    picks = [
        DraftPick(1, 1, 1, "a", "other", 9),
        DraftPick(2, 1, 2, "b", "me", 2),
        DraftPick(3, 1, 3, "c", "other", 3),
    ]
    assert extract_my_roster(picks, "me", 9) == ["a", "b"]


def test_proximity_and_on_clock_detection() -> None:
    for completed, distance in ((5, 3), (6, 2), (7, 1), (8, 0)):
        picks = [DraftPick(i, 1, i, str(i), f"u{i}", i) for i in range(1, completed + 1)]
        turn = calculate_turn_state(picks, draft(), "me")
        assert turn.next_my_pick == 9
        assert turn.picks_until == distance
        assert turn.is_on_clock is (distance == 0)


def test_traded_pick_changes_on_clock_manager() -> None:
    picks = [DraftPick(i, 1, i, str(i), f"u{i}", i) for i in range(1, 8)]
    value = draft()
    value["draft_order"] = {"me": 9, "other": 8}
    trades = [{"round": 1, "roster_id": 8, "owner_id": 9}]
    turn = calculate_turn_state(picks, value, "me", trades)
    assert turn.current_pick == 8
    assert turn.is_on_clock is True
    assert turn.on_clock_user_id == "me"


def test_league_scarcity_counts_players_and_team_distribution() -> None:
    players = {
        **{f"q{i}": Player(f"q{i}", f"QB {i}", "QB") for i in range(1, 7)},
        "t1": Player("t1", "TE 1", "TE"),
    }
    picks = [
        DraftPick(1, 1, 1, "q1", "u1", 1),
        DraftPick(2, 1, 1, "q2", "u1", 1),
        DraftPick(3, 1, 1, "q3", "u1", 1),
        DraftPick(4, 1, 2, "q4", "u2", 2),
        DraftPick(5, 1, 2, "q5", "u2", 2),
        DraftPick(6, 1, 3, "q6", "u3", 3),
        DraftPick(7, 1, 3, "t1", "u3", 3),
    ]
    value = calculate_league_scarcity(picks, players, range(1, 11), my_roster_id=1)
    assert value.qb.drafted == 6
    assert value.qb.opponents_rostered == 3
    assert value.qb.teams_with_0 == 7
    assert value.qb.teams_with_1 == 1
    assert value.qb.teams_with_2_plus == 2
    assert value.te.drafted == 1
