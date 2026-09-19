"""Console entrypoint: `sqlplus serve --host --port`."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence

import uvicorn

from sqlplus.app import create_app
from sqlplus.config import SettingsError, load_settings
from sqlplus.db import silence_psycopg_loggers
from sqlplus.loop import install_windows_selector_event_loop_policy, loop_factory

# Access log is application-owned JSON on stdout. uvicorn/uvicorn.error stay
# on stderr so bind/lifespan failures remain visible.
UVICORN_LOG_CONFIG: dict[str, object] = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "default": {
            "()": "uvicorn.logging.DefaultFormatter",
            "fmt": "%(levelprefix)s %(message)s",
            "use_colors": False,
        },
    },
    "handlers": {
        "default": {
            "formatter": "default",
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stderr",
        },
        "access_null": {"class": "logging.NullHandler"},
    },
    "loggers": {
        "uvicorn": {
            "handlers": ["default"],
            "level": "WARNING",
            "propagate": False,
        },
        "uvicorn.error": {"level": "WARNING"},
        "uvicorn.access": {
            "handlers": ["access_null"],
            "level": "CRITICAL",
            "propagate": False,
        },
    },
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sqlplus")
    sub = parser.add_subparsers(dest="command", required=True)
    serve_p = sub.add_parser("serve", help="Run the HTTP API")
    serve_p.add_argument("--host", default="127.0.0.1")
    serve_p.add_argument("--port", type=int, default=8000)
    return parser


def run_serve(*, host: str, port: int) -> None:
    install_windows_selector_event_loop_policy()
    silence_psycopg_loggers()
    settings = load_settings()
    app = create_app(settings)
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        access_log=False,
        log_config=UVICORN_LOG_CONFIG,
        loop="none",
        lifespan="on",
    )
    server = uvicorn.Server(config)
    asyncio.run(server.serve(), loop_factory=loop_factory)


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command != "serve":
        return 2
    try:
        run_serve(host=args.host, port=args.port)
    except SettingsError:
        return 1
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
