"""Startup settings: missing/empty env names the variable, never the value."""

from __future__ import annotations

import asyncio

import pytest

from sqlplus.cli import main
from sqlplus.config import SettingsError, load_settings

SENTINEL_DSN_PASSWORD = "s2a1-sentinel-dsn"
SENTINEL_SECRET_KEY = "s2a1-sentinel-key"


@pytest.mark.parametrize(
    ("variable", "mode"),
    [
        ("SQLPLUS_DATABASE_URL", "missing"),
        ("SQLPLUS_DATABASE_URL", "empty"),
        ("SQLPLUS_SECRET_KEY", "missing"),
        ("SQLPLUS_SECRET_KEY", "empty"),
    ],
)
def test_missing_or_empty_settings_names_variable(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    variable: str,
    mode: str,
) -> None:
    if mode == "missing":
        monkeypatch.delenv(variable, raising=False)
    else:
        monkeypatch.setenv(variable, "")
    with pytest.raises(SettingsError, match=variable):
        load_settings()
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert variable in captured.err
    assert SENTINEL_DSN_PASSWORD not in text
    assert SENTINEL_SECRET_KEY not in text
    assert captured.out.strip() == ""


def test_settings_repr_hides_dsn_password_and_key() -> None:
    settings = load_settings()
    text = f"{settings!r}{settings!s}{settings.database_url!r}{settings.secret_key!r}"
    assert SENTINEL_DSN_PASSWORD not in text
    assert SENTINEL_SECRET_KEY not in text
    assert "***" in repr(settings)


def test_cli_serve_missing_env_is_stderr_not_json(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("SQLPLUS_DATABASE_URL", raising=False)
    previous = asyncio.get_event_loop_policy()
    try:
        assert main(["serve", "--host", "127.0.0.1", "--port", "9"]) == 1
    finally:
        asyncio.set_event_loop_policy(previous)
    captured = capsys.readouterr()
    assert "SQLPLUS_DATABASE_URL" in captured.err
    assert SENTINEL_DSN_PASSWORD not in captured.err + captured.out
    assert SENTINEL_SECRET_KEY not in captured.err + captured.out
    assert captured.out.strip() == ""
