"""OpenAPI schemas shared by all routes."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel


class ErrorEnvelope(BaseModel):
    """Four-field error envelope (docs/API.md «Error envelope»)."""

    error_class: str
    message: str
    details: dict[str, Any]
    trace_id: str


class UserSelf(BaseModel):
    user_id: str
    login: str
    display_name: str
    role: Literal["admin", "author", "viewer"]


class AuthSession(BaseModel):
    user: UserSelf
    csrf_token: str
    session_expires_at: datetime
    idle_expires_at: datetime


class CsrfToken(BaseModel):
    csrf_token: str


class ReportCapabilities(BaseModel):
    can_view: bool
    can_view_pii: bool
    can_export: bool
    can_edit: bool
    can_publish: bool
    can_manage_acl: bool


class ReportCard(BaseModel):
    report_id: str
    slug: str
    title: str
    description: str
    folder: str
    owner_id: str
    status: Literal["published", "draft", "retired"]
    published_revision_id: str | None
    schema_drift: bool
    capabilities: ReportCapabilities
    created_at: datetime


class ReportPage(BaseModel):
    items: list[ReportCard]
    next_cursor: str | None


class ReportView(BaseModel):
    report: ReportCard
    revision: dict[str, Any] | None


def error_responses(statuses: Iterable[int]) -> dict[int | str, dict[str, Any]]:
    """OpenAPI `responses` entries: every error status uses ErrorEnvelope."""
    return {
        status: {"model": ErrorEnvelope, "description": "Error envelope"}
        for status in sorted(set(statuses))
    }
