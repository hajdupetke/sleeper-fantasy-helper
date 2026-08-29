from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


def normalize_position(value: str | None) -> str:
    position = (value or "").strip().upper()
    return "DEF" if position in {"DST", "D/ST", "DEFENSE"} else position


@dataclass(slots=True)
class Player:
    player_id: str
    name: str
    position: str
    team: str = "FA"
    status: str = ""
    injury_status: str = ""

    @classmethod
    def from_sleeper(cls, player_id: str, raw: dict[str, Any]) -> "Player":
        name = raw.get("full_name") or " ".join(
            part for part in (raw.get("first_name"), raw.get("last_name")) if part
        )
        return cls(
            player_id=str(player_id),
            name=name.strip() or str(player_id),
            position=normalize_position(raw.get("position")),
            team=raw.get("team") or "FA",
            status=raw.get("status") or "",
            injury_status=raw.get("injury_status") or "",
        )


@dataclass(slots=True)
class Ranking:
    rank: int
    player_id: str
    player_name: str
    position: str
    team: str = ""
    tier: str = ""
    injury_status: str = ""
    availability_status: str = ""
    notes: str = ""
    manual_adjustment: float = 0.0
    avoid_flag: bool = False
    preferred_flag: bool = False
    ecr: float | None = None
    market_adp: float | None = None
    vbd: float | None = None
    vbd_rank: float | None = None


@dataclass(slots=True)
class DraftPick:
    pick_no: int
    round: int
    draft_slot: int
    player_id: str
    picked_by: str = ""
    roster_id: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> "DraftPick":
        try:
            roster_id = int(raw["roster_id"]) if raw.get("roster_id") not in (None, "") else None
            return cls(
                pick_no=int(raw["pick_no"]),
                round=int(raw.get("round") or 0),
                draft_slot=int(raw.get("draft_slot") or 0),
                player_id=str(raw["player_id"]),
                picked_by=str(raw.get("picked_by") or ""),
                roster_id=roster_id,
                metadata=raw.get("metadata") or {},
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Malformed draft pick: {raw!r}") from exc


@dataclass(slots=True)
class Recommendation:
    ranking: Ranking
    player: Player
    score: float
    reason: str
    breakdown: dict[str, float]
    status: str = ""
    availability_outlook: str = ""
    decision_note: str = ""

    def public_dict(self) -> dict[str, Any]:
        return {
            "player_id": self.player.player_id,
            "name": self.player.name,
            "position": self.player.position,
            "team": self.player.team,
            "rank": self.ranking.rank,
            "ecr": self.ranking.ecr,
            "market_adp": self.ranking.market_adp,
            "vbd": self.ranking.vbd,
            "vbd_rank": self.ranking.vbd_rank,
            "score": round(self.score, 1),
            "reason": self.reason,
            "status": self.status,
            "availability_outlook": self.availability_outlook,
            "decision_note": self.decision_note,
            "score_breakdown": self.breakdown,
        }


@dataclass(slots=True)
class TurnState:
    current_pick: int
    current_round: int
    on_clock_slot: int | None
    on_clock_user_id: str | None
    next_my_pick: int | None
    picks_until: int | None
    is_on_clock: bool
    following_my_pick: int | None = None


@dataclass(slots=True)
class PositionScarcity:
    drafted: int = 0
    opponents_rostered: int = 0
    teams_with_0: int = 0
    teams_with_1: int = 0
    teams_with_2_plus: int = 0


@dataclass(slots=True)
class LeagueScarcity:
    qb: PositionScarcity = field(default_factory=PositionScarcity)
    te: PositionScarcity = field(default_factory=PositionScarcity)
