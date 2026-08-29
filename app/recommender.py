from __future__ import annotations

import logging
from collections import Counter
from typing import Any, Iterable

from .models import LeagueScarcity, Player, PositionScarcity, Ranking, Recommendation, normalize_position
from .rankings import fallback_player_id
from .roster import position_counts

LOGGER = logging.getLogger(__name__)

# A ranking spot is deliberately worth more than every ordinary roster/ADP
# adjustment. Only explicit exclusions, the QB3/TE3 maximum, and final K/DEF
# needs are allowed to dominate the neutral value board.
DEFAULT_WEIGHTS: dict[str, Any] = {
    "base_max": 1000.0,
    "rank_step": 5.0,
    "rank_weight": 0.70,
    "ecr_weight": 0.30,
    "vbd_points_per_unit": 0.025,
    "vbd_rank_step": 0.25,
    "vbd_max_adjustment": 6.0,
    "preferred_bonus": 1.5,
    "flex_adjustment": 1.5,
    "minimum_starter_adjustment": 2.5,
    "bench_depth_adjustment": 0.5,
    "round_6_target_adjustment": 0.75,
    "round_9_target_adjustment": 0.75,
    "rb_scarcity_adjustment": 0.5,
    "skill_balance_adjustment": 1.0,
    "skill_position_soft_cap": 6,
    "skill_position_over_cap_penalty": 5.0,
    "early_qb_adjustment": -3.0,
    "early_te_adjustment": -2.5,
    "qb_need_round_7": 2.0,
    "qb_need_round_10": 4.0,
    "te_need_round_6": 2.0,
    "te_need_round_10": 4.0,
    "qb2_round_1_9_penalty": 1000.0,
    "qb2_round_10_11_penalty": 30.0,
    "qb2_round_12_plus_penalty": 15.0,
    "te2_round_1_8_penalty": 1000.0,
    "te2_round_9_10_penalty": 20.0,
    "te2_round_11_plus_penalty": 10.0,
    "qb2_round_12_bonus": 5.0,
    "qb2_round_13_plus_bonus": 7.0,
    "te2_round_11_12_bonus": 5.0,
    "te2_round_13_plus_bonus": 7.0,
    "qb_scarcity_thresholds": [12, 15, 18],
    "qb_scarcity_bonuses": [0.0, 2.0, 7.0, 12.0],
    "te_scarcity_thresholds": [10, 13, 16],
    "te_scarcity_bonuses": [0.0, 2.0, 5.0, 8.0],
    "qb2_max_positional_rank": 16,
    "te2_max_positional_rank": 14,
    "backup_quality_gate_penalty": 1000.0,
    "qb1_elite_max": 5,
    "qb1_strong_max": 10,
    "qb1_average_max": 15,
    "te1_elite_max": 4,
    "te1_strong_max": 8,
    "te1_average_max": 12,
    "elite_starter_backup_penalty": 10.0,
    "strong_starter_backup_penalty": 4.0,
    "average_starter_backup_bonus": 2.0,
    "weak_starter_backup_bonus": 5.0,
    "backup_opportunity_cost_factor": 0.15,
    "backup_opportunity_cost_max_penalty": 10.0,
    "backup_opportunity_cost_max_bonus": 2.0,
    "backup_thin_skill_depth_penalty": 8.0,
    "position_cap_penalty": 1000.0,
    "out_penalty": 40.0,
    "turn_adp_adjustment": 2.0,
    "turn_adp_min_margin": 2.0,
    "turn_adp_max_margin": 5.0,
    "turn_adp_gap_fraction": 0.20,
    "late_def_bonus": 550.0,
    "late_k_bonus": 550.0,
    "excluded_statuses": ["IR", "PUP", "NFI", "SUSPENDED", "SUSPENSION"],
    "k_def_min_round": 14,
    "def_preferred_round": 15,
    "k_preferred_round": 16,
}


class RecommendationEngine:
    def __init__(self, weights: dict[str, Any] | None = None) -> None:
        self.weights = {**DEFAULT_WEIGHTS, **(weights or {})}

    def recommend(
        self,
        rankings: Iterable[Ranking],
        players: dict[str, Player],
        drafted_ids: set[str],
        my_roster_ids: list[str],
        round_no: int,
        limit: int = 5,
        *,
        current_pick: int | None = None,
        next_user_pick: int | None = None,
        league_scarcity: LeagueScarcity | None = None,
    ) -> list[Recommendation]:
        ranking_list = list(rankings)
        counts = position_counts(my_roster_ids, players)
        position_ranks = self._position_rank_map(ranking_list)
        starter_ranks = {
            position: self._rostered_position_rank(
                position, my_roster_ids, position_ranks
            )
            for position in ("QB", "TE")
        }
        league_scarcity = league_scarcity or LeagueScarcity()
        recommendations: list[Recommendation] = []
        for ranking in ranking_list:
            ranking_id = ranking.player_id or fallback_player_id(ranking.player_name)
            if ranking_id in drafted_ids or ranking.avoid_flag:
                continue
            player = self._resolve_player(ranking, players)
            if player is None:
                continue
            result = self._score(
                ranking,
                player,
                counts,
                round_no,
                current_pick=current_pick,
                next_user_pick=next_user_pick,
                candidate_position_rank=position_ranks.get(ranking_id),
                starter_position_rank=starter_ranks.get(player.position),
                league_scarcity=league_scarcity,
            )
            if result is not None:
                recommendations.append(result)
        self._apply_backup_opportunity_cost(recommendations, counts)
        recommendations.sort(
            key=lambda item: (-item.score, self.intrinsic_rank(item.ranking), item.player.name)
        )
        self._attach_backup_decision_note(recommendations, round_no)
        for item in recommendations[:limit]:
            LOGGER.debug(
                "recommendation player=%r base_rank_score=%.2f vbd_adjustment=%.2f "
                "minimum_starter_adjustment=%.2f flex_adjustment=%.2f "
                "bench_depth_adjustment=%.2f round_target_adjustment=%.2f "
                "skill_balance_adjustment=%.2f rb_scarcity_adjustment=%.2f "
                "roster_adjustment=%.2f position_cap_adjustment=%.2f "
                "turn_adp_adjustment=%.2f injury_adjustment=%.2f "
                "preferred_adjustment=%.2f manual_adjustment=%.2f final_score=%.2f",
                item.player.name,
                item.breakdown["base_rank_score"],
                item.breakdown["vbd_adjustment"],
                item.breakdown["minimum_starter_adjustment"],
                item.breakdown["flex_adjustment"],
                item.breakdown["bench_depth_adjustment"],
                item.breakdown["round_target_adjustment"],
                item.breakdown["skill_balance_adjustment"],
                item.breakdown["rb_scarcity_adjustment"],
                item.breakdown["roster_adjustment"],
                item.breakdown["position_cap_adjustment"],
                item.breakdown["turn_adp_adjustment"],
                item.breakdown["injury_adjustment"],
                item.breakdown["preferred_adjustment"],
                item.breakdown["manual_adjustment"],
                item.breakdown["final_score"],
            )
        self._log_best_backup_candidates(recommendations, round_no)
        return recommendations[:limit]

    def intrinsic_rank(self, ranking: Ranking) -> float:
        """Consensus baseline; tier and market ADP are intentionally absent."""
        if ranking.ecr is None:
            return float(ranking.rank)
        rank_weight = float(self.weights["rank_weight"])
        ecr_weight = float(self.weights["ecr_weight"])
        total = rank_weight + ecr_weight
        if total <= 0:
            return float(ranking.rank)
        return (ranking.rank * rank_weight + ranking.ecr * ecr_weight) / total

    def _position_rank_map(self, rankings: list[Ranking]) -> dict[str, int]:
        result: dict[str, int] = {}
        for position in ("QB", "TE"):
            position_rows = sorted(
                (row for row in rankings if normalize_position(row.position) == position),
                key=lambda row: (self.intrinsic_rank(row), row.rank, row.player_name),
            )
            for position_rank, row in enumerate(position_rows, start=1):
                result[row.player_id or fallback_player_id(row.player_name)] = position_rank
        return result

    @staticmethod
    def _log_best_backup_candidates(
        recommendations: list[Recommendation], round_no: int
    ) -> None:
        for position in ("QB", "TE"):
            candidates = [
                item
                for item in recommendations
                if item.player.position == position
                and (item.breakdown["backup_qb_penalty"] or item.breakdown["backup_te_penalty"])
            ]
            if not candidates:
                continue
            item = max(candidates, key=lambda candidate: candidate.score)
            LOGGER.debug(
                "%s2_candidate player=%r round=%d candidate_position_rank=%d "
                "starter_position_rank=%d ecr=%s market_adp=%s tier=%s vbd=%s "
                "position_players_drafted=%d opponents_rostered=%d "
                "teams_with_0=%d teams_with_1=%d teams_with_2_plus=%d "
                "scarcity_bonus=%.2f starter_quality_adjustment=%.2f "
                "late_round_backup_bonus=%.2f opportunity_cost_adjustment=%.2f "
                "best_alternative_score=%.2f final_score=%.2f decision=%s",
                position,
                item.player.name,
                round_no,
                int(item.breakdown["candidate_position_rank"]),
                int(item.breakdown["starter_position_rank"]),
                item.ranking.ecr,
                item.ranking.market_adp,
                item.ranking.tier,
                item.ranking.vbd,
                int(item.breakdown["position_players_drafted"]),
                int(item.breakdown["position_opponents_rostered"]),
                int(item.breakdown["teams_with_0"]),
                int(item.breakdown["teams_with_1"]),
                int(item.breakdown["teams_with_2_plus"]),
                item.breakdown[
                    "league_qb_scarcity_bonus"
                    if position == "QB"
                    else "league_te_scarcity_bonus"
                ],
                item.breakdown[
                    "qb1_quality_adjustment"
                    if position == "QB"
                    else "te1_quality_adjustment"
                ],
                item.breakdown["late_round_backup_bonus"],
                item.breakdown["backup_opportunity_cost_adjustment"],
                item.breakdown.get("best_alternative_score", 0.0),
                item.score,
                "RECOMMEND" if recommendations and recommendations[0] is item else "DO_NOT_RECOMMEND",
            )

    @staticmethod
    def _rostered_position_rank(
        position: str,
        roster_ids: list[str],
        position_ranks: dict[str, int],
    ) -> int | None:
        ranks = [position_ranks[player_id] for player_id in roster_ids if player_id in position_ranks]
        return min(ranks) if ranks else None

    def _backup_adjustments(
        self,
        position: str,
        round_no: int,
        candidate_rank: int | None,
        starter_rank: int | None,
        scarcity: PositionScarcity,
    ) -> dict[str, float]:
        w = self.weights
        values = {
            "backup_qb_penalty": 0.0,
            "backup_te_penalty": 0.0,
            "league_qb_scarcity_bonus": 0.0,
            "league_te_scarcity_bonus": 0.0,
            "qb1_quality_adjustment": 0.0,
            "te1_quality_adjustment": 0.0,
            "late_round_backup_bonus": 0.0,
            "backup_quality_adjustment": 0.0,
            "backup_opportunity_cost_adjustment": 0.0,
        }
        if position == "QB":
            if round_no <= 9:
                values["backup_qb_penalty"] = -float(w["qb2_round_1_9_penalty"])
            elif round_no <= 11:
                values["backup_qb_penalty"] = -float(w["qb2_round_10_11_penalty"])
            else:
                values["backup_qb_penalty"] = -float(w["qb2_round_12_plus_penalty"])
                values["late_round_backup_bonus"] = float(
                    w["qb2_round_12_bonus"] if round_no == 12 else w["qb2_round_13_plus_bonus"]
                )
            values["league_qb_scarcity_bonus"] = self._scarcity_bonus(
                scarcity.drafted,
                w["qb_scarcity_thresholds"],
                w["qb_scarcity_bonuses"],
            )
            values["qb1_quality_adjustment"] = self._starter_quality_adjustment(
                "QB", starter_rank
            )
            max_rank = int(w["qb2_max_positional_rank"])
        else:
            if round_no <= 8:
                values["backup_te_penalty"] = -float(w["te2_round_1_8_penalty"])
            elif round_no <= 10:
                values["backup_te_penalty"] = -float(w["te2_round_9_10_penalty"])
            else:
                values["backup_te_penalty"] = -float(w["te2_round_11_plus_penalty"])
                values["late_round_backup_bonus"] = float(
                    w["te2_round_11_12_bonus"] if round_no <= 12 else w["te2_round_13_plus_bonus"]
                )
            values["league_te_scarcity_bonus"] = self._scarcity_bonus(
                scarcity.drafted,
                w["te_scarcity_thresholds"],
                w["te_scarcity_bonuses"],
            )
            values["te1_quality_adjustment"] = self._starter_quality_adjustment(
                "TE", starter_rank
            )
            max_rank = int(w["te2_max_positional_rank"])
        if candidate_rank is None or candidate_rank > max_rank:
            values["backup_quality_adjustment"] = -float(w["backup_quality_gate_penalty"])
        return values

    def _starter_quality_adjustment(self, position: str, rank: int | None) -> float:
        if rank is None:
            return 0.0
        w = self.weights
        if rank <= int(w[f"{position.lower()}1_elite_max"]):
            return -float(w["elite_starter_backup_penalty"])
        if rank <= int(w[f"{position.lower()}1_strong_max"]):
            return -float(w["strong_starter_backup_penalty"])
        if rank <= int(w[f"{position.lower()}1_average_max"]):
            return float(w["average_starter_backup_bonus"])
        return float(w["weak_starter_backup_bonus"])

    @staticmethod
    def _scarcity_bonus(drafted: int, thresholds: list[int], bonuses: list[float]) -> float:
        for index, threshold in enumerate(thresholds):
            if drafted <= int(threshold):
                return float(bonuses[index])
        return float(bonuses[-1])

    @staticmethod
    def _resolve_player(ranking: Ranking, players: dict[str, Player]) -> Player | None:
        if ranking.player_id and ranking.player_id in players:
            return players[ranking.player_id]
        if not ranking.player_id:
            return Player(
                player_id=fallback_player_id(ranking.player_name),
                name=ranking.player_name,
                position=ranking.position,
                team=ranking.team or "FA",
                injury_status=ranking.injury_status,
            )
        return None

    def _score(
        self,
        ranking: Ranking,
        player: Player,
        counts: Counter[str],
        round_no: int,
        *,
        current_pick: int | None,
        next_user_pick: int | None,
        candidate_position_rank: int | None,
        starter_position_rank: int | None,
        league_scarcity: LeagueScarcity,
    ) -> Recommendation | None:
        w = self.weights
        position = normalize_position(player.position or ranking.position)
        availability = ranking.availability_status.strip().upper()
        if availability in {"DRAFTED", "UNAVAILABLE", "EXCLUDE", "OUT"}:
            return None
        manual_injury_override = availability in {"INCLUDE", "FORCE_INCLUDE"}
        status = self._authoritative_status(ranking, player)
        status_upper = status.upper()
        if not manual_injury_override and any(
            self._status_matches(status_upper, str(excluded))
            for excluded in w["excluded_statuses"]
        ):
            return None
        if (position == "QB" and counts["QB"] >= 2) or (
            position == "TE" and counts["TE"] >= 2
        ):
            return None
        if position in {"K", "DEF"} and round_no < int(w["k_def_min_round"]):
            return None

        intrinsic_rank = self.intrinsic_rank(ranking)
        base_rank_score = float(w["base_max"]) - intrinsic_rank * float(w["rank_step"])
        vbd_adjustment = self._vbd_adjustment(ranking, intrinsic_rank)
        roster_components, position_cap_adjustment = self._roster_adjustments(
            position,
            counts,
            round_no,
            candidate_position_rank=candidate_position_rank,
            starter_position_rank=starter_position_rank,
            scarcity=league_scarcity.qb if position == "QB" else league_scarcity.te,
        )
        roster_adjustment = sum(roster_components.values())
        outlook, turn_adp_adjustment = self._turn_adjustment(
            ranking.market_adp, current_pick, next_user_pick
        )
        injury_adjustment = (
            -float(w["out_penalty"])
            if self._status_matches(status_upper, "OUT")
            else 0.0
        )
        preferred_adjustment = float(w["preferred_bonus"]) if ranking.preferred_flag else 0.0
        manual_adjustment = ranking.manual_adjustment
        final_score = sum(
            (
                base_rank_score,
                vbd_adjustment,
                roster_adjustment,
                position_cap_adjustment,
                turn_adp_adjustment,
                injury_adjustment,
                preferred_adjustment,
                manual_adjustment,
            )
        )
        breakdown = {
            "base_rank_score": round(base_rank_score, 4),
            "vbd_adjustment": round(vbd_adjustment, 4),
            **{key: round(value, 4) for key, value in roster_components.items()},
            "roster_adjustment": round(roster_adjustment, 4),
            "position_cap_adjustment": round(position_cap_adjustment, 4),
            "turn_adp_adjustment": round(turn_adp_adjustment, 4),
            "injury_adjustment": round(injury_adjustment, 4),
            "preferred_adjustment": round(preferred_adjustment, 4),
            "manual_adjustment": round(manual_adjustment, 4),
            "candidate_position_rank": float(candidate_position_rank or 0),
            "starter_position_rank": float(starter_position_rank or 0),
            "position_players_drafted": float(
                league_scarcity.qb.drafted if position == "QB" else league_scarcity.te.drafted
            ),
            "position_opponents_rostered": float(
                league_scarcity.qb.opponents_rostered
                if position == "QB"
                else league_scarcity.te.opponents_rostered
            ),
            "teams_with_0": float(
                league_scarcity.qb.teams_with_0
                if position == "QB"
                else league_scarcity.te.teams_with_0
            ),
            "teams_with_1": float(
                league_scarcity.qb.teams_with_1
                if position == "QB"
                else league_scarcity.te.teams_with_1
            ),
            "teams_with_2_plus": float(
                league_scarcity.qb.teams_with_2_plus
                if position == "QB"
                else league_scarcity.te.teams_with_2_plus
            ),
            "final_score": round(final_score, 4),
        }
        return Recommendation(
            ranking,
            player,
            final_score,
            self._reason(
                position,
                counts,
                vbd_adjustment,
                outlook,
                roster_components,
                candidate_position_rank,
                league_scarcity.qb if position == "QB" else league_scarcity.te,
            ),
            breakdown,
            status=status,
            availability_outlook=outlook,
        )

    def _vbd_adjustment(self, ranking: Ranking, intrinsic_rank: float) -> float:
        cap = float(self.weights["vbd_max_adjustment"])
        if ranking.vbd_rank is not None:
            value = (intrinsic_rank - ranking.vbd_rank) * float(self.weights["vbd_rank_step"])
        elif ranking.vbd is not None:
            value = ranking.vbd * float(self.weights["vbd_points_per_unit"])
        else:
            return 0.0
        return max(-cap, min(cap, value))

    def _roster_adjustments(
        self,
        position: str,
        counts: Counter[str],
        round_no: int,
        *,
        candidate_position_rank: int | None,
        starter_position_rank: int | None,
        scarcity: PositionScarcity,
    ) -> tuple[dict[str, float], float]:
        w = self.weights
        components = {
            "minimum_starter_adjustment": 0.0,
            "flex_adjustment": 0.0,
            "bench_depth_adjustment": 0.0,
            "round_target_adjustment": 0.0,
            "skill_balance_adjustment": 0.0,
            "rb_scarcity_adjustment": 0.0,
            "backup_qb_penalty": 0.0,
            "backup_te_penalty": 0.0,
            "league_qb_scarcity_bonus": 0.0,
            "league_te_scarcity_bonus": 0.0,
            "qb1_quality_adjustment": 0.0,
            "te1_quality_adjustment": 0.0,
            "late_round_backup_bonus": 0.0,
            "backup_quality_adjustment": 0.0,
            "backup_opportunity_cost_adjustment": 0.0,
        }
        cap = 0.0
        if position in {"RB", "WR"}:
            position_count = counts[position]
            other_position = "WR" if position == "RB" else "RB"
            if position_count < 2:
                components["minimum_starter_adjustment"] = float(
                    w["minimum_starter_adjustment"]
                )
            # RB3/RB4 and WR3/WR4 can occupy either of two FLEX slots. Later
            # players are still useful bench depth through the sixth player.
            if position_count < 4:
                components["flex_adjustment"] = float(w["flex_adjustment"])
            elif position_count < int(w["skill_position_soft_cap"]):
                components["bench_depth_adjustment"] = float(w["bench_depth_adjustment"])
            if round_no >= 5 and position_count < 2:
                components["round_target_adjustment"] = float(w["round_6_target_adjustment"])
            elif round_no >= 8 and position_count < 3:
                components["round_target_adjustment"] = float(w["round_9_target_adjustment"])
            if counts[other_position] - position_count >= 2:
                components["skill_balance_adjustment"] = float(w["skill_balance_adjustment"])
            if position == "RB" and 2 <= position_count < 4:
                components["rb_scarcity_adjustment"] = float(w["rb_scarcity_adjustment"])
            if position_count >= int(w["skill_position_soft_cap"]):
                cap -= float(w["skill_position_over_cap_penalty"])
        elif position == "QB":
            if counts["QB"] == 1:
                components.update(
                    self._backup_adjustments(
                        "QB",
                        round_no,
                        candidate_position_rank,
                        starter_position_rank,
                        scarcity,
                    )
                )
            elif round_no < 6:
                components["minimum_starter_adjustment"] += float(w["early_qb_adjustment"])
            elif round_no >= 10:
                components["minimum_starter_adjustment"] += float(w["qb_need_round_10"])
            elif round_no >= 7:
                components["minimum_starter_adjustment"] += float(w["qb_need_round_7"])
        elif position == "TE":
            if counts["TE"] == 1:
                components.update(
                    self._backup_adjustments(
                        "TE",
                        round_no,
                        candidate_position_rank,
                        starter_position_rank,
                        scarcity,
                    )
                )
            elif round_no < 5:
                components["minimum_starter_adjustment"] += float(w["early_te_adjustment"])
            elif round_no >= 10:
                components["minimum_starter_adjustment"] += float(w["te_need_round_10"])
            elif round_no >= 6:
                components["minimum_starter_adjustment"] += float(w["te_need_round_6"])
        elif position == "DEF":
            if counts["DEF"]:
                cap -= float(w["position_cap_penalty"])
            elif round_no >= int(w["def_preferred_round"]):
                components["minimum_starter_adjustment"] += float(w["late_def_bonus"])
            if round_no >= int(w["k_preferred_round"]) and not counts["K"]:
                components["minimum_starter_adjustment"] -= 100.0
        elif position == "K":
            if counts["K"]:
                cap -= float(w["position_cap_penalty"])
            elif round_no >= int(w["k_preferred_round"]):
                components["minimum_starter_adjustment"] += float(w["late_k_bonus"])
            elif round_no == int(w["def_preferred_round"]) and not counts["DEF"]:
                components["minimum_starter_adjustment"] -= 100.0
        return components, cap

    def _apply_backup_opportunity_cost(
        self,
        recommendations: list[Recommendation],
        counts: Counter[str],
    ) -> None:
        w = self.weights
        for item in recommendations:
            is_backup = bool(
                item.breakdown["backup_qb_penalty"]
                or item.breakdown["backup_te_penalty"]
            )
            if not is_backup:
                continue
            allowed_positions = (
                {"RB", "WR", "TE"}
                if item.player.position == "QB"
                else {"RB", "WR", "QB"}
            )
            alternatives = [
                alternative
                for alternative in recommendations
                if alternative is not item and alternative.player.position in allowed_positions
            ]
            if not alternatives:
                continue
            best_alternative = max(alternatives, key=lambda alternative: alternative.score)
            gap = item.score - best_alternative.score
            adjustment = gap * float(w["backup_opportunity_cost_factor"])
            if counts["RB"] < 4 or counts["WR"] < 4:
                adjustment -= float(w["backup_thin_skill_depth_penalty"])
            adjustment = max(
                -float(w["backup_opportunity_cost_max_penalty"]),
                min(float(w["backup_opportunity_cost_max_bonus"]), adjustment),
            )
            item.score += adjustment
            item.breakdown["backup_opportunity_cost_adjustment"] = round(adjustment, 4)
            item.breakdown["best_alternative_score"] = round(best_alternative.score, 4)
            item.breakdown["final_score"] = round(item.score, 4)

    @staticmethod
    def _attach_backup_decision_note(
        recommendations: list[Recommendation], round_no: int
    ) -> None:
        if not recommendations:
            return
        top = recommendations[0]
        notes: list[str] = []
        for position, minimum_round in (("QB", 12), ("TE", 11)):
            candidates = [
                item
                for item in recommendations
                if item.player.position == position
                and (item.breakdown["backup_qb_penalty"] or item.breakdown["backup_te_penalty"])
                and item.breakdown["backup_quality_adjustment"] > -500
            ]
            if round_no < minimum_round or not candidates or top in candidates:
                continue
            label = f"{position}2"
            notes.append(
                f"{label} is available, but {top.player.position} depth provides more expected roster value."
            )
        top.decision_note = " ".join(notes)

    def _turn_adjustment(
        self,
        market_adp: float | None,
        current_pick: int | None,
        next_user_pick: int | None,
    ) -> tuple[str, float]:
        if market_adp is None or current_pick is None or next_user_pick is None:
            return "", 0.0
        gap = next_user_pick - current_pick
        if gap <= 0:
            return "", 0.0
        w = self.weights
        margin = max(
            float(w["turn_adp_min_margin"]),
            min(float(w["turn_adp_max_margin"]), gap * float(w["turn_adp_gap_fraction"])),
        )
        adjustment = float(w["turn_adp_adjustment"])
        if market_adp <= next_user_pick - margin:
            return "likely_gone", adjustment
        if market_adp >= next_user_pick + margin:
            return "plausible_to_survive", -adjustment
        return "uncertain", 0.0

    @staticmethod
    def _authoritative_status(ranking: Ranking, player: Player) -> str:
        if not player.player_id.startswith("name:"):
            injury = player.injury_status.strip()
            general = player.status.strip()
            return injury or (general if general.upper() != "ACTIVE" else "")
        return player.injury_status.strip() or ranking.injury_status.strip()

    @staticmethod
    def _status_matches(status: str, target: str) -> bool:
        normalized = status.strip().upper().replace("-", " ")
        target = target.strip().upper()
        aliases = {
            "IR": ("IR", "INJURED RESERVE"),
            "PUP": ("PUP", "PHYSICALLY UNABLE"),
            "NFI": ("NFI", "NON FOOTBALL INJURY"),
        }
        if target in aliases:
            return any(alias == normalized or alias in normalized for alias in aliases[target])
        if target in {"SUSPENSION", "SUSPENDED"}:
            return "SUSPEND" in normalized
        return normalized == target or target in normalized.split()

    @staticmethod
    def _reason(
        position: str,
        counts: Counter[str],
        vbd_adjustment: float,
        outlook: str,
        roster_components: dict[str, float],
        candidate_position_rank: int | None,
        scarcity: PositionScarcity,
    ) -> str:
        if roster_components["backup_qb_penalty"]:
            candidate = f"QB{candidate_position_rank}" if candidate_position_rank else "ranked QB"
            if roster_components["league_qb_scarcity_bonus"] >= 7:
                return (
                    f"League QB scarcity: {scarcity.drafted} QBs already drafted; "
                    f"this {candidate} remains viable late value"
                )
            return f"Late QB2 value check: {candidate}; {scarcity.drafted} QBs already drafted"
        if roster_components["backup_te_penalty"]:
            candidate = f"TE{candidate_position_rank}" if candidate_position_rank else "ranked TE"
            if roster_components["te1_quality_adjustment"] > 0:
                return f"Your TE1 is replaceable; this {candidate} offers realistic starter upside"
            return f"Late TE2 value check: {candidate} offers plausible weekly upside"
        if outlook == "likely_gone":
            return "Strong intrinsic value; unlikely to reach your next pick"
        if vbd_adjustment >= 3.0:
            return "Excellent 10-team positional value"
        if roster_components["minimum_starter_adjustment"] > 0 and position in {"RB", "WR"}:
            return f"Strong intrinsic value that fills a minimum {position} starter need"
        if roster_components["skill_balance_adjustment"] > 0:
            return f"Similar value that improves {position} depth balance"
        if roster_components["rb_scarcity_adjustment"] > 0:
            return "Similar-value RB with a small scarcity edge"
        if position in {"RB", "WR"}:
            return "Strong intrinsic value for a 2-FLEX lineup"
        if position == "QB" and not counts["QB"]:
            return "Strong intrinsic QB value without forcing the position"
        if position == "TE" and not counts["TE"]:
            return "Strong intrinsic TE value without forcing the position"
        if position == "DEF":
            return "Final-round defense need"
        if position == "K":
            return "Final-round kicker need"
        return "Best available intrinsic value"
