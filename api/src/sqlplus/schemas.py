"""OpenAPI schemas shared by all routes."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel


class ErrorEnvelope(BaseModel):
    """Four-field error envelope (docs/API.md «Error envelope»)."""

    error_class: str
    message: str
    details: dict[str, Any]
    trace_id: str


def error_responses(statuses: Iterable[int]) -> dict[int | str, dict[str, Any]]:
    """OpenAPI `responses` entries: every error status uses ErrorEnvelope."""
    return {
        status: {"model": ErrorEnvelope, "description": "Error envelope"}
        for status in sorted(set(statuses))
    }
