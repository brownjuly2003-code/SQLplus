"""SQLPLUS_READY_TIMEOUT_S: invalid values name the variable, never the value (G9)."""

from __future__ import annotations

import pytest

from sqlplus.config import SettingsError, load_settings

VARIABLE = "SQLPLUS_READY_TIMEOUT_S"
INVALID_MESSAGE = f"{VARIABLE} must be a positive finite number of seconds"


@pytest.mark.parametrize(
    "raw",
    ["abc", "0", "-1", "nan", "inf", "-inf", "s2a2-bad-timeout"],
)
def test_invalid_ready_timeout_names_variable_not_value(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    raw: str,
) -> None:
    monkeypatch.setenv(VARIABLE, raw)
    with pytest.raises(SettingsError) as info:
        load_settings()
    assert str(info.value) == INVALID_MESSAGE
    assert info.value.variable == VARIABLE
    captured = capsys.readouterr()
    assert captured.err.count(INVALID_MESSAGE) == 1
    assert "missing or empty" not in captured.err
    text = captured.out + captured.err
    if raw == "s2a2-bad-timeout":
        assert raw not in text
        assert raw not in str(info.value)


def test_unset_ready_timeout_defaults_to_three(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FALSE-REJECT CONTROL: unset still accepted."""
    monkeypatch.delenv(VARIABLE, raising=False)
    assert load_settings().ready_timeout_s == 3.0


def test_empty_ready_timeout_defaults_to_three(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FALSE-REJECT CONTROL: empty still accepted."""
    monkeypatch.setenv(VARIABLE, "")
    assert load_settings().ready_timeout_s == 3.0


def test_valid_ready_timeout_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    """FALSE-REJECT CONTROL: a valid positive value is accepted."""
    monkeypatch.setenv(VARIABLE, "2.5")
    assert load_settings().ready_timeout_s == 2.5


def test_missing_required_variable_message_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SQLPLUS_SECRET_KEY", raising=False)
    with pytest.raises(SettingsError) as info:
        load_settings()
    assert str(info.value) == "SQLPLUS_SECRET_KEY is missing or empty"
