"""Process settings from the environment. Values are never printed."""

from __future__ import annotations

import math
import os
import sys

from pydantic import BaseModel, ConfigDict, SecretStr

DATABASE_URL_VAR = "SQLPLUS_DATABASE_URL"
SECRET_KEY_VAR = "SQLPLUS_SECRET_KEY"
READY_TIMEOUT_VAR = "SQLPLUS_READY_TIMEOUT_S"
DEFAULT_READY_TIMEOUT_S = 3.0


class SettingsError(Exception):
    """Startup failure that names a variable and never includes a value."""

    def __init__(self, variable: str, message: str | None = None) -> None:
        self.variable = variable
        super().__init__(message or f"{variable} is missing or empty")


class Settings(BaseModel):
    """Runtime settings. `repr`/`str` never include the DSN password or the key."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    database_url: SecretStr
    secret_key: SecretStr
    ready_timeout_s: float = DEFAULT_READY_TIMEOUT_S

    def __repr__(self) -> str:
        return (
            "Settings(database_url=***, secret_key=***, "
            f"ready_timeout_s={self.ready_timeout_s})"
        )

    def __str__(self) -> str:
        return repr(self)


def _require(variable: str) -> str:
    value = os.environ.get(variable)
    if value is None or value == "":
        message = f"{variable} is missing or empty"
        print(message, file=sys.stderr)
        raise SettingsError(variable)
    return value


def _ready_timeout_s() -> float:
    raw = os.environ.get(READY_TIMEOUT_VAR)
    if raw is None or raw == "":
        return DEFAULT_READY_TIMEOUT_S
    try:
        value = float(raw)
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or value <= 0:
        message = f"{READY_TIMEOUT_VAR} must be a positive finite number of seconds"
        print(message, file=sys.stderr)
        raise SettingsError(READY_TIMEOUT_VAR, message)
    return value


def load_settings() -> Settings:
    """Read required env vars. Missing or empty names the variable on stderr."""
    database_url = _require(DATABASE_URL_VAR)
    secret_key = _require(SECRET_KEY_VAR)
    return Settings(
        database_url=SecretStr(database_url),
        secret_key=SecretStr(secret_key),
        ready_timeout_s=_ready_timeout_s(),
    )
