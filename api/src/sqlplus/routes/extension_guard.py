"""Core extension admission. The outbound NL adapter belongs to optional X1."""

from typing import Annotated

from fastapi import Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from sqlplus.app import access_denied, api_error, error_envelope
from sqlplus.connection_acl import require_connection_use
from sqlplus.db import assist_connection
from sqlplus.routes.base import BIGINT_REGEX, SLUG_REGEX
from sqlplus.sessions import Principal
from sqlplus.strict_json import read_strict_body


class ExtAskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    extension_name: str = Field(min_length=1, max_length=256)
    question: str = Field(min_length=1)
    connection_id: str = Field(pattern=f"^(?:{BIGINT_REGEX})$")
    report_slug: str | None = Field(default=None, pattern=f"^(?:{SLUG_REGEX})$")
    draft_version: int | None = Field(default=None, ge=1)

    @field_validator("question")
    @classmethod
    def question_bytes(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 65536:
            raise ValueError("question exceeds byte limit")
        return value

    @model_validator(mode="after")
    def paired_context(self):
        if ("report_slug" in self.model_fields_set) != (
            "draft_version" in self.model_fields_set
        ) or (self.report_slug is None) != (self.draft_version is None):
            raise ValueError("incomplete draft context")
        return self


async def _request_and_report_stage(request: Request, principal: Principal) -> None:
    body = await read_strict_body(request, ExtAskRequest)
    request.state.ext_ask = body
    if body.report_slug is None:
        return
    # Admission needs only identity/version and effective ACL, never draft SQL.
    async with assist_connection(request.app.state.assist_pool) as conn:
        result = await conn.execute(
            "SELECT r.connection_id, d.version, EXISTS ("
            "SELECT 1 FROM report_acl a WHERE a.report_id=r.id AND a.can_edit "
            "AND (a.user_id=%(user_id)s OR a.role=%(role)s)) "
            "FROM report r JOIN report_draft d ON d.report_id=r.id "
            "WHERE lower(r.slug)=lower(%(slug)s)",
            {
                "slug": body.report_slug,
                "user_id": principal.user_id,
                "role": principal.role,
            },
        )
        row = await result.fetchone()
    if row is None:
        raise api_error(404)
    if not row[2]:
        raise access_denied()
    if row[1] != body.draft_version or str(row[0]) != body.connection_id:
        raise api_error(400)


_ASK_GUARD = require_connection_use(
    lambda request: int(request.state.ext_ask.connection_id),
    "author",
    "admin",
    resource_stages=(_request_and_report_stage,),
)


async def ask(
    request: Request,
    principal: Annotated[Principal, Depends(_ASK_GUARD)],
) -> Response:
    del principal
    body: ExtAskRequest = request.state.ext_ask
    async with assist_connection(request.app.state.assist_pool) as conn:
        result = await conn.execute(
            "SELECT enabled FROM extension WHERE kind=%s AND lower(name)=lower(%s)",
            (request.path_params["kind"], body.extension_name),
        )
        row = await result.fetchone()
    if row is None:
        reason, key = "not_configured", "extension.not_configured"
    elif not row[0]:
        reason, key = "disabled", "extension.disabled"
    else:
        # Core ships without the optional X1 transport. Do not probe provider,
        # decrypt credentials, query target metadata or create an unaudited run.
        reason, key = "unreachable", "extension.adapter_unavailable"
    return error_envelope(
        request,
        status_code=503,
        error_class="extension_unavailable",
        message="Расширение недоступно",
        details={"message_key": key, "reason": reason},
    )
