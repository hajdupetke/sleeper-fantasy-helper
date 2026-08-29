from __future__ import annotations

from app.models import LeagueScarcity, Player, PositionScarcity, Ranking
from app.recommender import RecommendationEngine


def position_board(
    players: dict[str, Player],
    position: str,
    starter_position_rank: int,
    candidate_position_rank: int,
    *,
    total: int,
    base_rank: int = 50,
) -> list[Ranking]:
    starter_id = "qb1" if position == "QB" else "te1"
    candidate_id = "qb2" if position == "QB" else "te2"
    rows: list[Ranking] = []
    for position_rank in range(1, total + 1):
        if position_rank == starter_position_rank:
            player_id = starter_id
        elif position_rank == candidate_position_rank:
            player_id = candidate_id
        else:
            player_id = f"{position.lower()}_pool_{position_rank}"
            players[player_id] = Player(
                player_id, f"{position} Pool {position_rank}", position, "TST"
            )
        player = players[player_id]
        rows.append(
            Ranking(base_rank + position_rank, player_id, player.name, position, team=player.team)
        )
    return rows


def scarcity(position: str, drafted: int) -> LeagueScarcity:
    value = PositionScarcity(
        drafted=drafted,
        opponents_rostered=max(0, drafted - 1),
        teams_with_0=0,
        teams_with_1=max(0, 10 - max(0, drafted - 10)),
        teams_with_2_plus=max(0, drafted - 10),
    )
    return LeagueScarcity(qb=value if position == "QB" else PositionScarcity(), te=value if position == "TE" else PositionScarcity())


def deep_skill_roster() -> list[str]:
    return ["rb1", "rb2", "rb3", "rb4", "rb5", "wr1", "wr2", "wr3", "wr4", "wr5"]


def add_wr_alternative(players: dict[str, Player], rows: list[Ranking], rank: int) -> None:
    rows.append(Ranking(rank, "wrc", "Wide Candidate", "WR", team=players["wrc"].team))


def drafted_position(rows: list[Ranking], available_id: str) -> set[str]:
    return {
        row.player_id
        for row in rows
        if row.position in {"QB", "TE"} and row.player_id != available_id
    }


def test_round_7_qb2_is_strongly_suppressed(players) -> None:
    rows = position_board(players, "QB", 8, 12, total=24)
    add_wr_alternative(players, rows, 65)
    result = RecommendationEngine().recommend(
        rows, players, drafted_position(rows, "qb2"), ["qb1", *deep_skill_roster()], 7
    )
    qb2 = next(item for item in result if item.player.player_id == "qb2")
    assert qb2.breakdown["backup_qb_penalty"] == -1000
    assert result[0].player.player_id != "qb2"


def test_round_12_with_only_11_qbs_drafted_still_suppresses_qb2(players) -> None:
    rows = position_board(players, "QB", 12, 13, total=24)
    add_wr_alternative(players, rows, 64)
    result = RecommendationEngine().recommend(
        rows, players, drafted_position(rows, "qb2"), ["qb1", *deep_skill_roster()], 12, league_scarcity=scarcity("QB", 11)
    )
    qb2 = next(item for item in result if item.player.player_id == "qb2")
    assert qb2.breakdown["league_qb_scarcity_bonus"] == 0
    assert qb2.breakdown["backup_qb_penalty"] == -15
    assert result[0].player.player_id != "qb2"


def test_round_12_with_18_qbs_drafted_adds_meaningful_scarcity(players) -> None:
    rows = position_board(players, "QB", 12, 13, total=24)
    add_wr_alternative(players, rows, 66)
    result = RecommendationEngine().recommend(
        rows, players, drafted_position(rows, "qb2"), ["qb1", *deep_skill_roster()], 12, league_scarcity=scarcity("QB", 18)
    )
    qb2 = next(item for item in result if item.player.player_id == "qb2")
    assert qb2.breakdown["league_qb_scarcity_bonus"] == 7


def test_round_13_high_scarcity_can_make_strong_qb2_beat_wr7(players) -> None:
    rows = position_board(players, "QB", 18, 12, total=24)
    add_wr_alternative(players, rows, 64)
    result = RecommendationEngine().recommend(
        rows, players, drafted_position(rows, "qb2"), ["qb1", *deep_skill_roster(), "wr6"], 13, league_scarcity=scarcity("QB", 20)
    )
    assert result[0].player.player_id == "qb2"
    assert "League QB scarcity" in result[0].reason


def test_round_13_high_scarcity_does_not_force_qb24(players) -> None:
    rows = position_board(players, "QB", 10, 24, total=24)
    add_wr_alternative(players, rows, 78)
    result = RecommendationEngine().recommend(
        rows, players, drafted_position(rows, "qb2"), ["qb1", *deep_skill_roster()], 13, league_scarcity=scarcity("QB", 20)
    )
    qb2 = next(item for item in result if item.player.player_id == "qb2")
    assert qb2.breakdown["backup_quality_adjustment"] == -1000
    assert result[0].player.player_id != "qb2"


def test_elite_qb1_reduces_qb2_value_more_than_weak_qb1(players) -> None:
    elite_rows = position_board(players, "QB", 2, 12, total=24)
    elite = RecommendationEngine().recommend(
        elite_rows, players, drafted_position(elite_rows, "qb2"), ["qb1"], 13, league_scarcity=scarcity("QB", 19)
    )
    elite_qb2 = next(item for item in elite if item.player.player_id == "qb2")
    weak_rows = position_board(players, "QB", 18, 12, total=24)
    weak = RecommendationEngine().recommend(
        weak_rows, players, drafted_position(weak_rows, "qb2"), ["qb1"], 13, league_scarcity=scarcity("QB", 19)
    )
    weak_qb2 = next(item for item in weak if item.player.player_id == "qb2")
    assert elite_qb2.breakdown["qb1_quality_adjustment"] == -10
    assert weak_qb2.breakdown["qb1_quality_adjustment"] == 5
    assert weak_qb2.score > elite_qb2.score


def test_weak_qb1_allows_strong_late_qb2(players) -> None:
    rows = position_board(players, "QB", 18, 11, total=24)
    add_wr_alternative(players, rows, 64)
    result = RecommendationEngine().recommend(
        rows, players, drafted_position(rows, "qb2"), ["qb1", *deep_skill_roster()], 13, league_scarcity=scarcity("QB", 20)
    )
    qb2 = next(item for item in result if item.player.player_id == "qb2")
    assert qb2.breakdown["qb1_quality_adjustment"] == 5
    assert qb2.breakdown["late_round_backup_bonus"] == 7


def test_elite_te1_strongly_suppresses_te2(players) -> None:
    rows = position_board(players, "TE", 2, 7, total=18)
    add_wr_alternative(players, rows, 60)
    result = RecommendationEngine().recommend(
        rows, players, drafted_position(rows, "te2"), ["te1", *deep_skill_roster()], 12, league_scarcity=scarcity("TE", 14)
    )
    te2 = next(item for item in result if item.player.player_id == "te2")
    assert te2.breakdown["te1_quality_adjustment"] == -10


def test_mediocre_te1_allows_high_upside_te2_in_round_12(players) -> None:
    rows = position_board(players, "TE", 10, 7, total=18)
    add_wr_alternative(players, rows, 62)
    result = RecommendationEngine().recommend(
        rows, players, drafted_position(rows, "te2"), ["te1", *deep_skill_roster()], 12, league_scarcity=scarcity("TE", 14)
    )
    te2 = next(item for item in result if item.player.player_id == "te2")
    assert te2.breakdown["te1_quality_adjustment"] == 2
    assert te2.breakdown["backup_quality_adjustment"] == 0
    assert "starter upside" in te2.reason


def test_meaningfully_better_te2_can_beat_wr7(players) -> None:
    rows = position_board(players, "TE", 13, 6, total=18)
    add_wr_alternative(players, rows, 64)
    result = RecommendationEngine().recommend(
        rows, players, drafted_position(rows, "te2"), ["te1", *deep_skill_roster(), "wr6"], 13, league_scarcity=scarcity("TE", 17)
    )
    assert result[0].player.player_id == "te2"


def test_thin_rb_depth_beats_marginal_qb2(players) -> None:
    rows = position_board(players, "QB", 16, 12, total=24)
    rows.append(Ranking(62, "rbc", "Runner Candidate", "RB"))
    roster = ["qb1", "rb1", "rb2", "rb3", "wr1", "wr2", "wr3", "wr4", "wr5"]
    result = RecommendationEngine().recommend(
        rows, players, drafted_position(rows, "qb2"), roster, 13, league_scarcity=scarcity("QB", 20)
    )
    assert result[0].player.player_id == "rbc"


def test_qb3_and_te3_are_never_normal_recommendations(players) -> None:
    qb_rows = position_board(players, "QB", 1, 12, total=24)
    qb = RecommendationEngine().recommend(
        qb_rows, players, drafted_position(qb_rows, "qb2"), ["qb1", "qb1"], 14
    )
    te_rows = position_board(players, "TE", 1, 7, total=18)
    te = RecommendationEngine().recommend(
        te_rows, players, drafted_position(te_rows, "te2"), ["te1", "te1"], 14
    )
    assert all(item.player.position != "QB" for item in qb)
    assert all(item.player.position != "TE" for item in te)
