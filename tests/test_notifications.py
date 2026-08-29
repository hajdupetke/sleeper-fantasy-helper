from __future__ import annotations

import threading

from app.models import Player, Ranking, Recommendation, TurnState
from app.notifications import NotificationManager, build_turn_message, proximity_label
from app.state import StateStore


class FakeNotifier:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def send(self, message: str) -> None:
        self.messages.append(message)


class BlockingNotifier:
    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self.delivered = False

    def send(self, _message: str) -> None:
        self.started.set()
        self.release.wait(timeout=2)
        self.delivered = True


def test_notification_deduplication() -> None:
    store = StateStore(":memory:")
    notifier = FakeNotifier()
    manager = NotificationManager(store, notifier)  # type: ignore[arg-type]
    player = Player("p1", "Player One", "RB", "AAA")
    recommendation = Recommendation(Ranking(1, "p1", "Player One", "RB"), player, 100, "Best overall value", {})
    turn = TurnState(7, 1, 7, "u7", 9, 2, False)
    assert manager.notify_turn(turn, [], {"p1": player}, [recommendation]) is True
    assert manager.notify_turn(turn, [], {"p1": player}, [recommendation]) is False
    assert len(notifier.messages) == 1
    store.close()


def test_async_delivery_does_not_block_notification_claim() -> None:
    store = StateStore(":memory:")
    notifier = BlockingNotifier()
    manager = NotificationManager(store, notifier, async_delivery=True)  # type: ignore[arg-type]
    assert manager.send_once("on-clock", "message") is True
    assert notifier.started.wait(timeout=1)
    assert notifier.delivered is False
    assert manager.send_once("on-clock", "message") is False
    notifier.release.set()
    manager.close()
    assert notifier.delivered is True
    store.close()


def test_all_proximity_labels() -> None:
    assert [proximity_label(i) for i in (3, 2, 1, 0)] == [
        "3 PICKS UNTIL YOU", "2 PICKS UNTIL YOU", "1 PICK UNTIL YOU", "YOU'RE ON THE CLOCK"
    ]


def test_message_shows_structured_values_status_and_turn_note() -> None:
    first_player = Player("p1", "Player One", "WR", "AAA", injury_status="Q")
    second_player = Player("p2", "Player Two", "RB", "BBB")
    first = Recommendation(
        Ranking(9, "p1", "Player One", "WR", ecr=9, market_adp=9, vbd=141),
        first_player,
        955,
        "Strong intrinsic value; unlikely to reach your next pick",
        {},
        status="Q",
        availability_outlook="likely_gone",
    )
    second = Recommendation(
        Ranking(10, "p2", "Player Two", "RB", ecr=10, market_adp=15, vbd=120),
        second_player,
        950,
        "Strong intrinsic value for a 2-FLEX lineup",
        {},
        availability_outlook="plausible_to_survive",
    )
    turn = TurnState(9, 1, 9, "me", 9, 0, True, following_my_pick=12)
    message = build_turn_message(turn, [], {"p1": first_player, "p2": second_player}, [first, second])
    assert "ECR: 9" in message
    assert "ADP: 9" in message
    assert "VBD: 141" in message
    assert "Status: ⚠️ Q" in message
    assert "RECOMMENDATION: PLAYER ONE" in message
    assert "Player Two has a plausible chance to survive to pick 12" in message
