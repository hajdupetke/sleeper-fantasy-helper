from __future__ import annotations

import pytest

from app.models import Player, Ranking


@pytest.fixture
def players() -> dict[str, Player]:
    return {
        "qb1": Player("qb1", "Quarter One", "QB", "AAA"),
        "qb2": Player("qb2", "Quarter Two", "QB", "BBB"),
        "te1": Player("te1", "Tight One", "TE", "CCC"),
        "te2": Player("te2", "Tight Two", "TE", "DDD"),
        "rb1": Player("rb1", "Runner One", "RB", "EEE"),
        "rb2": Player("rb2", "Runner Two", "RB", "FFF"),
        "rb3": Player("rb3", "Runner Three", "RB", "GGG"),
        "rb4": Player("rb4", "Runner Four", "RB", "HHH"),
        "rb5": Player("rb5", "Runner Five", "RB", "III"),
        "rb6": Player("rb6", "Runner Six", "RB", "JJJ"),
        "rb7": Player("rb7", "Runner Seven", "RB", "KKK"),
        "rbc": Player("rbc", "Runner Candidate", "RB", "JJJ"),
        "wr1": Player("wr1", "Wide One", "WR", "GGG"),
        "wr2": Player("wr2", "Wide Two", "WR", "HHH"),
        "wr3": Player("wr3", "Wide Three", "WR", "III"),
        "wr4": Player("wr4", "Wide Four", "WR", "JJJ"),
        "wr5": Player("wr5", "Wide Five", "WR", "KKK"),
        "wr6": Player("wr6", "Wide Six", "WR", "LLL"),
        "wrc": Player("wrc", "Wide Candidate", "WR", "LLL"),
        "k1": Player("k1", "Kicker One", "K", "HHH"),
        "def1": Player("def1", "Defense One", "DEF", "III"),
        "ir1": Player("ir1", "Injured One", "RB", "JJJ", status="Injured Reserve", injury_status="IR"),
    }


def ranking(player_id: str, rank: int, position: str, **kwargs: object) -> Ranking:
    return Ranking(rank, player_id, str(kwargs.pop("name", player_id)), position, **kwargs)
