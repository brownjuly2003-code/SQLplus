"""Export the app contract offline, without a lifespan or database connection."""

from __future__ import annotations

import json
import sys

from pydantic import SecretStr
from sqlplus.app import create_app
from sqlplus.config import Settings

settings = Settings(
    database_url=SecretStr("postgresql://placeholder.invalid/placeholder"),
    secret_key=SecretStr("placeholder"),
)
sys.stdout.reconfigure(encoding="utf-8")
print(json.dumps(create_app(settings).openapi(), ensure_ascii=False))
