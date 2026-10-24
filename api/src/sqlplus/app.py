"""ASGI application: health/live, health/ready, trace_id, allowlisted access log."""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import anyio
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import HTTPException as FastAPIHTTPException
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from sqlplus import __version__
from sqlplus.clock import utc_now
from sqlplus.config import Settings, load_settings
from sqlplus.db import (
    ASSIST_OK,
    MIGRATIONS_OK,
    application_head_revision,
    create_assist_pool,
    emit_ready_change,
    probe_ready,
    silence_psycopg_loggers,
)
from sqlplus.log import bind_trace_id, configure_logging, emit, reset_trace_id
from sqlplus.loop import install_windows_selector_event_loop_policy
from sqlplus.passwords import Passwords
from sqlplus.schemas import error_responses

TRACE_HEADER = "X-SQLplus-Trace-Id"
JSON_MEDIA_TYPE = "application/json; charset=utf-8"

# Explicit HTTPException map (orchestrator 2026-09-18 D, repair-2 correction),
# not "one class per status": API.md has two 400 classes; this table uses
# invalid_request. 401→unauthenticated, 404/405→not_found. Anything else →
# 500 internal; 423 locked left the contract in S12-AUTH-01 (a lock answers
# 401). invalid_parameter is only report-parameter validation, never this
# mapping.
_UNIQUE_STATUS: dict[int, tuple[int, str, str, str]] = {
    400: (400, "invalid_request", "Некорректный запрос", "request.invalid"),
    401: (401, "unauthenticated", "Требуется аутентификация", "auth.unauthenticated"),
    404: (404, "not_found", "Ресурс не найден", "http.not_found"),
    405: (404, "not_found", "Ресурс не найден", "http.not_found"),
}
_INTERNAL = (500, "internal", "Непредвиденная ошибка сервера", "server.internal")
_SERVICE_UNAVAILABLE = (
    503,
    "service_unavailable",
    "Сервис временно недоступен",
    "service.unavailable",
)
# 403 has two error classes (csrf, denied), so like 503 they get factories
# instead of a row in _UNIQUE_STATUS.
_CSRF = (403, "csrf", "CSRF-проверка не пройдена", "auth.csrf")
_DENIED = (403, "denied", "Недостаточно прав", "auth.denied")
# Argon2id hash/verify slots off the event loop (64 MiB each with defaults).
ARGON2_CONCURRENCY = 2


class ApiError(Exception):
    """A handled error answered with the four-field envelope, no input echo."""

    def __init__(
        self, status_code: int, error_class: str, message: str, message_key: str
    ) -> None:
        super().__init__(error_class)
        self.status_code = status_code
        self.error_class = error_class
        self.message = message
        self.message_key = message_key


def api_error(status_code: int) -> ApiError:
    """ApiError for a status with one error class (400/401/404)."""
    return ApiError(*map_http_status(status_code))


def service_unavailable() -> ApiError:
    return ApiError(*_SERVICE_UNAVAILABLE)


def csrf_rejected() -> ApiError:
    return ApiError(*_CSRF)


def access_denied() -> ApiError:
    return ApiError(*_DENIED)


class UTF8JSONResponse(JSONResponse):
    media_type = JSON_MEDIA_TYPE


def new_trace_id() -> str:
    return str(uuid.uuid4())


def request_trace_id(request: Request) -> str:
    trace_id = getattr(request.state, "trace_id", None)
    if not isinstance(trace_id, str) or not trace_id:
        trace_id = new_trace_id()
        request.state.trace_id = trace_id
    return trace_id


def route_template(request: Request) -> str | None:
    route = request.scope.get("route")
    # path_format drops path convertors: "/reports/{slug}", not "{slug:...}".
    path = getattr(route, "path_format", None) or getattr(route, "path", None)
    if not isinstance(path, str) or not path:
        return None
    return path.split("?", 1)[0]


def error_envelope(
    request: Request,
    *,
    status_code: int,
    error_class: str,
    message: str,
    details: dict[str, object] | None = None,
) -> UTF8JSONResponse:
    trace_id = request_trace_id(request)
    return UTF8JSONResponse(
        {
            "error_class": error_class,
            "message": message,
            "details": {} if details is None else details,
            "trace_id": trace_id,
        },
        status_code=status_code,
    )


def map_http_status(status_code: int) -> tuple[int, str, str, str]:
    mapped = _UNIQUE_STATUS.get(status_code)
    if mapped is None:
        return _INTERNAL
    return mapped


def internal_envelope(request: Request) -> UTF8JSONResponse:
    status_code, error_class, message, message_key = _INTERNAL
    return error_envelope(
        request,
        status_code=status_code,
        error_class=error_class,
        message=message,
        details={"message_key": message_key},
    )


class TraceAccessMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp) -> None:
        super().__init__(app)

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        trace_id = new_trace_id()
        request.state.trace_id = trace_id
        bind_trace_id(trace_id)
        started = time.perf_counter()
        unhandled = False
        try:
            response = await call_next(request)
        except Exception:
            unhandled = True
            response = internal_envelope(request)
        duration_ms = int((time.perf_counter() - started) * 1000)
        extra: dict[str, object] = {}
        if unhandled:
            extra["error_class"] = "internal"
        emit(
            severity="error" if unhandled else "info",
            message_key="http.unhandled" if unhandled else "http.access",
            trace_id=trace_id,
            route=route_template(request),
            method=request.method,
            status=response.status_code,
            duration=duration_ms,
            **extra,
        )
        response.headers[TRACE_HEADER] = trace_id
        # Data-only API policy; the separately served HTML shell needs its own CSP.
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        # S12-WEB-01: every response is per-user data or state; no cache keeps it.
        response.headers["Cache-Control"] = "no-store"
        # Trust configured public origin, never client-controlled proxy headers.
        origin = request.app.state.settings.public_origin
        if origin and origin.startswith("https://"):
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        reset_trace_id()
        return response


async def http_exception_handler(
    request: Request, exc: StarletteHTTPException
) -> Response:
    status_code, error_class, message, message_key = map_http_status(exc.status_code)
    return error_envelope(
        request,
        status_code=status_code,
        error_class=error_class,
        message=message,
        details={"message_key": message_key},
    )


async def api_error_handler(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, ApiError)
    return error_envelope(
        request,
        status_code=exc.status_code,
        error_class=exc.error_class,
        message=exc.message,
        details={"message_key": exc.message_key},
    )


class TrailingNewlineGuard:
    """A path ending in a newline is an unknown route (404 not_found).

    Starlette anchors route regexes with `$`, which also matches before a
    final newline, so `/health/live\\n` or `/api/v1/admin/users/1\\n` would
    reach a handler. FastAPI 0.141 recompiles the regex of included routes,
    so the check sits in front of the router instead of in a route class;
    `$` differs from `\\Z` only for a final newline.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].endswith("\n"):
            request = Request(scope, receive)
            response = await http_exception_handler(
                request, StarletteHTTPException(404)
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Deferred import avoids the existing strict_json -> app dependency while
    # keeping target secrets available before any pool can lease.
    from sqlplus.execution import AdmissionQueue
    from sqlplus.execution.watch import RunSupervisor
    from sqlplus.secrets import Keyring
    from sqlplus.targets import TargetPoolRegistry

    silence_psycopg_loggers()
    settings: Settings = app.state.settings
    pool = create_assist_pool(settings)
    target_pools = TargetPoolRegistry(
        Keyring.from_settings(settings), sslrootcert=settings.target_sslrootcert
    )
    app.state.assist_pool = pool
    app.state.target_pools = target_pools
    app.state.admission = AdmissionQueue()
    app.state.run_supervisor = RunSupervisor()
    app.state.ready_checks = None
    app.state.argon2_limiter = anyio.CapacityLimiter(ARGON2_CONCURRENCY)
    await pool.open(wait=False)
    try:
        yield
    finally:
        await app.state.run_supervisor.drain(0)
        await target_pools.close()
        app.state.target_pools = None
        app.state.admission = None
        app.state.run_supervisor = None
        await pool.close(timeout=1.0)
        app.state.assist_pool = None


def create_app(settings: Settings | None = None) -> FastAPI:
    install_windows_selector_event_loop_policy()
    if settings is None:
        settings = load_settings()
    silence_psycopg_loggers()
    configure_logging()
    app = FastAPI(
        title="SQLplus",
        version=__version__,
        default_response_class=UTF8JSONResponse,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        # A trailing "/" is not an index path: unknown route, no 307.
        redirect_slashes=False,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.assist_pool = None
    app.state.target_pools = None
    app.state.admission = None
    app.state.run_supervisor = None
    app.state.ready_checks = None
    app.state.argon2_limiter = None
    # Auth seams (decision D1, SI-09): tests replace them, never via env.
    app.state.clock = utc_now
    app.state.passwords = Passwords()
    # Added first, so it runs inside TraceAccessMiddleware (trace_id, access).
    app.add_middleware(TrailingNewlineGuard)
    app.add_middleware(TraceAccessMiddleware)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(FastAPIHTTPException, http_exception_handler)
    app.add_exception_handler(404, http_exception_handler)
    app.add_exception_handler(ApiError, api_error_handler)

    @app.get("/health/live")
    def health_live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready", responses=error_responses((503,)))
    async def health_ready(request: Request) -> Response:
        settings = request.app.state.settings
        pool = getattr(request.app.state, "assist_pool", None)
        if pool is None:
            checks = {"assist": "unavailable", "migrations": "unknown"}
        else:
            assist, migrations = await probe_ready(
                pool, settings.ready_timeout_s, application_head_revision()
            )
            checks = {"assist": assist, "migrations": migrations}
        previous = getattr(request.app.state, "ready_checks", None)
        request.app.state.ready_checks = checks
        emit_ready_change(previous, checks)
        if checks["assist"] == ASSIST_OK and checks["migrations"] == MIGRATIONS_OK:
            return UTF8JSONResponse({"status": "ready", "checks": checks})
        return error_envelope(
            request,
            status_code=503,
            error_class="service_unavailable",
            message="Сервис временно недоступен",
            details={"message_key": "health.not_ready", "checks": checks},
        )

    # Imported here: the stub routers use error_envelope from this module.
    from sqlplus.routes import include_routers

    include_routers(app)
    default_openapi = app.openapi

    def contract_openapi() -> dict[str, Any]:
        document = default_openapi()
        for path in document["paths"].values():
            for operation in path.values():
                for media in (
                    operation.get("requestBody", {}).get("content", {}).values()
                ):
                    document["components"]["schemas"].update(
                        media["schema"].pop("$defs", {})
                    )
        return document

    app.openapi = contract_openapi
    return app
