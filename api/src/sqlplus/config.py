"""Process settings from the environment. Values are never printed."""

from __future__ import annotations

import os
import sys

from pydantic import BaseModel, ConfigDict, SecretStr

DATABASE_URL_VAR = "SQLPLUS_DATABASE_URL"
SECRET_KEY_VAR = "SQLPLUS_SECRET_KEY"


class SettingsError(Exception):
    """Startup failure that names a variable and never includes a value."""

    def __init__(self, variable: str) -> None:
        self.variable = variable
        super().__init__(f"{variable} is missing or empty")


class Settings(BaseModel):
    """Runtime settings. `repr`/`str` never include the DSN password or the key."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    database_url: SecretStr
    secret_key: SecretStr

    def __repr__(self) -> str:
        return "Settings(database_url=***, secret_key=***)"

    def __str__(self) -> str:
        return "Settings(database_url=***, secret_key=***)"


def _require(variable: str) -> str:
    value = os.environ.get(variable)
    if value is None or value == "":
        message = f"{variable} is missing or empty"
        print(message, file=sys.stderr)
        raise SettingsError(variable)
    return value


def load_settings() -> Settings:
    """Read required env vars. Missing or empty names the variable on stderr."""
    database_url = _require(DATABASE_URL_VAR)
    secret_key = _require(SECRET_KEY_VAR)
    return Settings(
        database_url=SecretStr(database_url),
        secret_key=SecretStr(secret_key),
    )
