from __future__ import annotations

from app.recommender import RecommendationEngine
from app.rankings import fallback_player_id
from tests.conftest import ranking


def test_drafted_players_are_filtered(players) -> None:
    result = RecommendationEngine().recommend(
        [ranking("rb1", 1, "RB"), ranking("wr1", 2, "WR")], players, {"rb1"}, [], 2
    )
    assert [item.player.player_id for item in result] == ["wr1"]


def test_drafted_name_fallback_is_filtered_with_punctuation(players) -> None:
    name_only = ranking("", 1, "WR", name="Marvin Harrison Jr.")
    result = RecommendationEngine().recommend(
        [name_only], players, {fallback_player_id("Marvin Harrison")}, [], 2
    )
    assert result == []


def test_qb2_penalty(players) -> None:
    result = RecommendationEngine().recommend([ranking("qb2", 1, "QB")], players, set(), ["qb1"], 10)
    assert result[0].breakdown["backup_qb_penalty"] == -30


def test_te2_penalty(players) -> None:
    result = RecommendationEngine().recommend([ranking("te2", 1, "TE")], players, set(), ["te1"], 10)
    assert result[0].breakdown["backup_te_penalty"] == -20


def test_late_round_k_def_rules(players) -> None:
    rankings = [ranking("k1", 1, "K"), ranking("def1", 2, "DEF"), ranking("rb1", 50, "RB")]
    early = RecommendationEngine().recommend(rankings, players, set(), [], 13)
    assert {item.player.position for item in early}.isdisjoint({"K", "DEF"})
    round_15 = RecommendationEngine().recommend(rankings, players, set(), [], 15)
    assert round_15[0].player.position == "DEF"
    round_16 = RecommendationEngine().recommend(rankings, players, set(), ["def1"], 16)
    assert round_16[0].player.position == "K"


def test_injury_exclusions_and_questionable_allowed(players) -> None:
    players["rb2"].injury_status = "Q"
    result = RecommendationEngine().recommend(
        [ranking("ir1", 1, "RB"), ranking("rb2", 2, "RB")], players, set(), [], 5
    )
    assert [item.player.player_id for item in result] == ["rb2"]
    assert result[0].breakdown["injury_adjustment"] == 0
    assert result[0].status == "Q"


def test_manual_injury_override(players) -> None:
    result = RecommendationEngine().recommend(
        [ranking("ir1", 1, "RB", availability_status="INCLUDE")], players, set(), [], 5
    )
    assert result[0].player.player_id == "ir1"


def test_recommendation_ranking_is_deterministic(players) -> None:
    result = RecommendationEngine().recommend(
        [ranking("wr1", 8, "WR"), ranking("rb1", 3, "RB"), ranking("qb1", 1, "QB")],
        players,
        set(),
        [],
        2,
    )
    assert result[0].player.player_id == "qb1"
    assert result[0].reason == "Strong intrinsic QB value without forcing the position"


def test_tier_is_not_interpreted_as_round_or_score(players) -> None:
    first = ranking("rb1", 10, "RB", tier="1")
    second = ranking("rb2", 10, "RB", tier="12")
    result = RecommendationEngine().recommend([first, second], players, set(), [], 7)
    assert result[0].score == result[1].score


def test_market_adp_does_not_change_intrinsic_base_value(players) -> None:
    early_market = ranking("rb1", 10, "RB", market_adp=5)
    late_market = ranking("rb2", 10, "RB", market_adp=40)
    result = RecommendationEngine().recommend(
        [early_market, late_market], players, set(), [], 1, current_pick=9, next_user_pick=12
    )
    assert result[0].breakdown["base_rank_score"] == result[1].breakdown["base_rank_score"]


def test_ecr_is_part_of_primary_baseline_but_vbd_is_bounded(players) -> None:
    consensus = ranking("rb1", 10, "RB", ecr=12, vbd=10000)
    engine = RecommendationEngine()
    result = engine.recommend([consensus], players, set(), [], 2)[0]
    expected_intrinsic_rank = 10 * 0.7 + 12 * 0.3
    assert result.breakdown["base_rank_score"] == 1000 - expected_intrinsic_rank * 5
    assert result.breakdown["vbd_adjustment"] == 6


def test_preference_cannot_overwhelm_major_rank_gap(players) -> None:
    better = ranking("rb1", 5, "RB")
    preferred_worse = ranking("rb2", 10, "RB", preferred_flag=True)
    result = RecommendationEngine().recommend([preferred_worse, better], players, set(), [], 2)
    assert result[0].player.player_id == "rb1"


def test_score_breakdown_has_transparent_components(players) -> None:
    result = RecommendationEngine().recommend([ranking("rb1", 1, "RB")], players, set(), [], 1)[0]
    assert {
        "base_rank_score",
        "vbd_adjustment",
        "minimum_starter_adjustment",
        "flex_adjustment",
        "bench_depth_adjustment",
        "round_target_adjustment",
        "skill_balance_adjustment",
        "rb_scarcity_adjustment",
        "roster_adjustment",
        "position_cap_adjustment",
        "turn_adp_adjustment",
        "injury_adjustment",
        "preferred_adjustment",
        "manual_adjustment",
        "final_score",
        "backup_qb_penalty",
        "backup_te_penalty",
        "league_qb_scarcity_bonus",
        "league_te_scarcity_bonus",
        "qb1_quality_adjustment",
        "te1_quality_adjustment",
        "late_round_backup_bonus",
        "backup_opportunity_cost_adjustment",
    }.issubset(result.breakdown)


def test_short_turn_uses_adp_as_tiebreaker(players) -> None:
    likely_gone = ranking("rb1", 9, "RB", market_adp=9)
    plausible = ranking("rb2", 9, "RB", market_adp=15)
    result = RecommendationEngine().recommend(
        [plausible, likely_gone], players, set(), [], 1, current_pick=9, next_user_pick=12
    )
    assert result[0].player.player_id == "rb1"
    assert result[0].availability_outlook == "likely_gone"
    assert result[1].availability_outlook == "plausible_to_survive"


def test_long_turn_is_less_willing_to_wait(players) -> None:
    target = ranking("rb1", 10, "RB", market_adp=15)
    short = RecommendationEngine().recommend(
        [target], players, set(), [], 1, current_pick=9, next_user_pick=12
    )[0]
    long = RecommendationEngine().recommend(
        [target], players, set(), [], 2, current_pick=12, next_user_pick=29
    )[0]
    assert short.availability_outlook == "plausible_to_survive"
    assert long.availability_outlook == "likely_gone"
    assert long.breakdown["turn_adp_adjustment"] > short.breakdown["turn_adp_adjustment"]


def test_adp_never_overcomes_substantial_rank_gap(players) -> None:
    better = ranking("rb1", 5, "RB", market_adp=50)
    worse = ranking("rb2", 10, "RB", market_adp=5)
    result = RecommendationEngine().recommend(
        [worse, better], players, set(), [], 1, current_pick=9, next_user_pick=12
    )
    assert result[0].player.player_id == "rb1"


def test_out_is_penalized_and_pup_is_excluded(players) -> None:
    players["rb1"].injury_status = "OUT"
    players["rb2"].injury_status = "PUP"
    result = RecommendationEngine().recommend(
        [ranking("rb1", 1, "RB"), ranking("rb2", 2, "RB")], players, set(), [], 5
    )
    assert [item.player.player_id for item in result] == ["rb1"]
    assert result[0].breakdown["injury_adjustment"] == -40
    assert result[0].status == "OUT"


def test_two_rb_two_wr_preserves_better_ranked_rb(players) -> None:
    roster = ["rb1", "rb2", "wr1", "wr2"]
    result = RecommendationEngine().recommend(
        [ranking("rbc", 35, "RB"), ranking("wrc", 38, "WR")], players, set(), roster, 7
    )
    assert result[0].player.player_id == "rbc"


def test_two_rb_two_wr_preserves_better_ranked_wr(players) -> None:
    roster = ["rb1", "rb2", "wr1", "wr2"]
    result = RecommendationEngine().recommend(
        [ranking("wrc", 35, "WR"), ranking("rbc", 38, "RB")], players, set(), roster, 7
    )
    assert result[0].player.player_id == "wrc"


def test_two_rb_four_wr_modestly_prefers_similar_rb(players) -> None:
    roster = ["rb1", "rb2", "wr1", "wr2", "wr3", "wr4"]
    result = RecommendationEngine().recommend(
        [ranking("wrc", 35, "WR"), ranking("rbc", 35, "RB")], players, set(), roster, 8
    )
    assert result[0].player.player_id == "rbc"
    assert result[0].breakdown["skill_balance_adjustment"] == 1
    assert result[0].breakdown["rb_scarcity_adjustment"] == 0.5


def test_four_rb_two_wr_modestly_prefers_similar_wr(players) -> None:
    roster = ["rb1", "rb2", "rb3", "rb4", "wr1", "wr2"]
    result = RecommendationEngine().recommend(
        [ranking("rbc", 35, "RB"), ranking("wrc", 35, "WR")], players, set(), roster, 8
    )
    assert result[0].player.player_id == "wrc"
    assert result[0].breakdown["skill_balance_adjustment"] == 1


def test_exactly_two_rb_has_no_positional_penalty(players) -> None:
    roster = ["rb1", "rb2", "wr1", "wr2"]
    result = RecommendationEngine().recommend(
        [ranking("rbc", 35, "RB")], players, set(), roster, 7
    )[0]
    assert result.breakdown["position_cap_adjustment"] == 0
    assert result.breakdown["flex_adjustment"] > 0
    assert result.breakdown["bench_depth_adjustment"] == 0


def test_two_flex_increases_both_rb_and_wr_utility(players) -> None:
    roster = ["rb1", "rb2", "wr1", "wr2"]
    result = RecommendationEngine().recommend(
        [ranking("rbc", 35, "RB"), ranking("wrc", 35, "WR")], players, set(), roster, 7
    )
    by_position = {item.player.position: item for item in result}
    assert by_position["RB"].breakdown["flex_adjustment"] > 0
    assert by_position["WR"].breakdown["flex_adjustment"] > 0


def test_round_targets_are_soft_and_explicit(players) -> None:
    round_six = RecommendationEngine().recommend(
        [ranking("rbc", 40, "RB")], players, set(), ["rb1", "wr1", "wr2"], 6
    )[0]
    round_nine = RecommendationEngine().recommend(
        [ranking("wrc", 40, "WR")], players, set(), ["rb1", "rb2", "rb3", "wr1", "wr2"], 9
    )[0]
    assert round_six.breakdown["minimum_starter_adjustment"] > 0
    assert round_six.breakdown["round_target_adjustment"] == 0.75
    assert round_nine.breakdown["minimum_starter_adjustment"] == 0
    assert round_nine.breakdown["round_target_adjustment"] == 0.75


def test_rb_soft_cap_starts_only_when_considering_seventh_rb(players) -> None:
    five_rb = ["rb1", "rb2", "rb3", "rb4", "rb5"]
    six_rb = [*five_rb, "rb6"]
    sixth = RecommendationEngine().recommend(
        [ranking("rb7", 60, "RB")], players, set(), five_rb, 10
    )[0]
    seventh = RecommendationEngine().recommend(
        [ranking("rb7", 60, "RB")], players, set(), six_rb, 10
    )[0]
    assert sixth.breakdown["position_cap_adjustment"] == 0
    assert seventh.breakdown["position_cap_adjustment"] == -5
