from __future__ import annotations

from app.config import Settings


def test_dotenv_is_loaded_automatically(tmp_path, monkeypatch) -> None:
    (tmp_path / ".env").write_text("DRY_RUN=false\nPOLL_INTERVAL_SECONDS=7\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("POLL_INTERVAL_SECONDS", raising=False)
    settings = Settings.from_env(validate=False)
    assert settings.dry_run is False
    assert settings.poll_interval_seconds == 7


def test_local_dotenv_overrides_stale_export(tmp_path, monkeypatch) -> None:
    (tmp_path / ".env").write_text("DRY_RUN=true\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DRY_RUN", "false")
    assert Settings.from_env(validate=False).dry_run is True


def test_railway_environment_overrides_dotenv(tmp_path, monkeypatch) -> None:
    (tmp_path / ".env").write_text("DRY_RUN=true\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RAILWAY_ENVIRONMENT", "production")
    monkeypatch.setenv("DRY_RUN", "false")
    assert Settings.from_env(validate=False).dry_run is False
