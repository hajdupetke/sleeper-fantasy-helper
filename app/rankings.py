from __future__ import annotations

import csv
import json
import logging
import re
from pathlib import Path

from .models import Player, Ranking, normalize_position

LOGGER = logging.getLogger(__name__)
GENERATIONAL_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}


def normalize_name(value: str) -> str:
    return "".join(re.findall(r"[a-z0-9]+", value.casefold()))


def canonical_name(value: str) -> str:
    """Normalize a player name and ignore an optional generational suffix."""
    parts = re.findall(r"[a-z0-9]+", value.casefold())
    if parts and parts[-1] in GENERATIONAL_SUFFIXES:
        parts.pop()
    return "".join(parts)


def fallback_player_id(value: str) -> str:
    """Stable identifier for ranking rows that cannot be mapped to Sleeper IDs."""
    return f"name:{canonical_name(value)}"


def _flag(value: object) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "y"}


def _optional_number(value: object) -> float | None:
    text = str(value or "").strip().replace(",", "")
    return float(text) if text else None


def _ranking(raw: dict) -> Ranking:
    return Ranking(
        rank=int(raw["rank"]),
        player_id=str(raw.get("player_id") or "").strip(),
        player_name=str(raw.get("player_name") or "").strip(),
        position=normalize_position(str(raw.get("position") or "")),
        team=str(raw.get("team") or "").strip().upper(),
        tier=str(raw.get("tier") or "").strip(),
        injury_status=str(raw.get("injury_status") or "").strip(),
        availability_status=str(raw.get("availability_status") or "").strip(),
        notes=str(raw.get("notes") or "").strip(),
        manual_adjustment=float(raw.get("manual_adjustment") or 0),
        avoid_flag=_flag(raw.get("avoid_flag")),
        preferred_flag=_flag(raw.get("preferred_flag")),
        ecr=_optional_number(raw.get("ecr")),
        market_adp=_optional_number(raw.get("market_adp")),
        vbd=_optional_number(raw.get("vbd")),
        vbd_rank=_optional_number(raw.get("vbd_rank")),
    )


def load_rankings(path: Path) -> list[Ranking]:
    with path.open(encoding="utf-8", newline="") as handle:
        if path.suffix.lower() == ".json":
            rows = json.load(handle)
        else:
            rows = list(csv.DictReader(handle))
    rankings = [_ranking(row) for row in rows if row.get("rank")]
    if not rankings:
        raise ValueError(f"No ranking rows found in {path}; add your draft rankings first")
    return sorted(rankings, key=lambda item: item.rank)


def match_rankings(rankings: list[Ranking], players: dict[str, Player]) -> tuple[list[Ranking], list[str]]:
    by_name: dict[str, list[Player]] = {}
    by_canonical_name: dict[str, list[Player]] = {}
    for player in players.values():
        by_name.setdefault(normalize_name(player.name), []).append(player)
        by_canonical_name.setdefault(canonical_name(player.name), []).append(player)
    missing: list[str] = []
    for ranking in rankings:
        if ranking.player_id and ranking.player_id in players:
            continue
        candidates = by_name.get(normalize_name(ranking.player_name), [])
        if not candidates:
            candidates = by_canonical_name.get(canonical_name(ranking.player_name), [])
        if ranking.position:
            candidates = [item for item in candidates if item.position == ranking.position]
        if len(candidates) > 1 and ranking.team:
            same_team = [item for item in candidates if item.team == ranking.team]
            if same_team:
                candidates = same_team
        if len(candidates) == 1:
            ranking.player_id = candidates[0].player_id
            LOGGER.info("ranking_player_matched name=%r player_id=%s", ranking.player_name, ranking.player_id)
        else:
            missing.append(ranking.player_name)
    return rankings, missing
