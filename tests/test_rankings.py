from __future__ import annotations

from app.models import Player, Ranking
from app.rankings import canonical_name, fallback_player_id, load_rankings, match_rankings


def test_generational_suffixes_share_canonical_name() -> None:
    assert canonical_name("Kenneth Walker III") == canonical_name("Kenneth Walker")
    assert canonical_name("Marvin Harrison Jr.") == canonical_name("Marvin Harrison Jr")
    assert canonical_name("Player Sr.") == canonical_name("Player")
    assert fallback_player_id("Oronde Gadsden II") == fallback_player_id("Oronde Gadsden")


def test_suffixless_sleeper_name_maps_to_ranked_player_id() -> None:
    rankings = [Ranking(1, "", "Brian Thomas Jr.", "WR", team="JAX")]
    players = {"p1": Player("p1", "Brian Thomas", "WR", "JAX")}
    matched, missing = match_rankings(rankings, players)
    assert matched[0].player_id == "p1"
    assert missing == []


def test_optional_value_columns_are_backwards_compatible(tmp_path) -> None:
    old = tmp_path / "old.csv"
    old.write_text(
        "rank,player_name,position,tier,notes\n"
        "1,Old Player,RB,7,ECR 99 ADP 100 VBD 200\n",
        encoding="utf-8",
    )
    old_ranking = load_rankings(old)[0]
    assert old_ranking.ecr is None
    assert old_ranking.market_adp is None
    assert old_ranking.vbd is None
    assert old_ranking.vbd_rank is None

    new = tmp_path / "new.csv"
    new.write_text(
        "rank,player_name,position,tier,ecr,market_adp,vbd,vbd_rank\n"
        "2,New Player,WR,3,2.5,8.2,141,1\n",
        encoding="utf-8",
    )
    new_ranking = load_rankings(new)[0]
    assert (new_ranking.ecr, new_ranking.market_adp, new_ranking.vbd, new_ranking.vbd_rank) == (
        2.5, 8.2, 141.0, 1.0
    )
