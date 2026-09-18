"""Uvicorn access log off; error logger on stderr (busy port diagnostic)."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys

from sqlplus.cli import UVICORN_LOG_CONFIG

_LEVEL_AT_MOST_WARNING = {"DEBUG", "INFO", "WARNING"}


def test_uvicorn_log_config_access_off_error_on_stderr() -> None:
    dumped = json.dumps(UVICORN_LOG_CONFIG)
    assert "ext://sys.stdout" not in dumped
    default = UVICORN_LOG_CONFIG["handlers"]["default"]
    assert isinstance(default, dict)
    assert default["stream"] == "ext://sys.stderr"
    uvicorn = UVICORN_LOG_CONFIG["loggers"]["uvicorn"]
    error = UVICORN_LOG_CONFIG["loggers"]["uvicorn.error"]
    access = UVICORN_LOG_CONFIG["loggers"]["uvicorn.access"]
    assert isinstance(uvicorn, dict)
    assert isinstance(error, dict)
    assert isinstance(access, dict)
    assert uvicorn["level"] in _LEVEL_AT_MOST_WARNING
    assert error["level"] in _LEVEL_AT_MOST_WARNING
    assert uvicorn.get("propagate") is False
    assert access.get("propagate") is False
    assert str(access["level"]).upper() in {"CRITICAL", "FATAL"}


def test_occupied_port_prints_uvicorn_diagnostic_on_stderr() -> None:
    host = "127.0.0.1"
    occupier = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":
            occupier.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        occupier.bind((host, 0))
        occupier.listen(1)
        port = occupier.getsockname()[1]
        env = os.environ.copy()
        completed = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import sys; from sqlplus.cli import main; "
                    "raise SystemExit(main(sys.argv[1:]))"
                ),
                "serve",
                "--host",
                host,
                "--port",
                str(port),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=90,
            check=False,
        )
    finally:
        occupier.close()
    stderr = completed.stderr
    stdout = completed.stdout
    assert completed.returncode == 3
    assert stderr.strip() != ""
    lowered = stderr.lower()
    assert "error" in lowered or "bind" in lowered or str(port) in stderr
    assert "ext://sys.stdout" not in stderr
    for line in stdout.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        json.loads(stripped)
    assert env["SQLPLUS_SECRET_KEY"] not in stdout + stderr
    assert env["SQLPLUS_DATABASE_URL"] not in stdout + stderr
