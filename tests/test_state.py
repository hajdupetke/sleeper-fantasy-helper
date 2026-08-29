from app.state import StateStore


def test_mark_once_is_persistent(tmp_path) -> None:
    path = tmp_path / "state.db"
    first = StateStore(path)
    assert first.mark_once("event") is True
    first.close()
    second = StateStore(path)
    assert second.mark_once("event") is False
    second.close()
