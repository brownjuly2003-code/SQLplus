from __future__ import annotations

import hashlib
import os
import socket
import subprocess
import sys
from pathlib import Path


SPIKE_DIR = Path(__file__).resolve().parent
REPOSITORY_ROOT = SPIKE_DIR.parents[1]
BROWSERS_DIR = SPIKE_DIR / ".playwright-browsers"


def portable_toolchain() -> tuple[Path, Path]:
    candidates = sorted(
        (REPOSITORY_ROOT / ".tools").glob("node-v24*-win-x64/node.exe"),
        reverse=True,
    )
    if not candidates:
        raise RuntimeError("portable Node 24 was not found under .tools")
    node = candidates[0]
    npm = node.with_name("npm.cmd")
    if not npm.is_file():
        raise RuntimeError(f"portable npm is missing next to {node}")
    version = subprocess.run(
        [node, "--version"],
        check=True,
        cwd=SPIKE_DIR,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if not version.startswith("v24."):
        raise RuntimeError(f"expected portable Node 24, found {version}")
    return node, npm


def dependency_lock_hash() -> str:
    return hashlib.sha256((SPIKE_DIR / "package-lock.json").read_bytes()).hexdigest()


def install_dependencies(npm: Path, environment: dict[str, str]) -> None:
    marker = SPIKE_DIR / "node_modules" / ".sqlplus-lock.sha256"
    expected = dependency_lock_hash()
    if marker.is_file() and marker.read_text(encoding="ascii").strip() == expected:
        return
    subprocess.run(
        [npm, "ci", "--no-audit", "--no-fund"],
        check=True,
        cwd=SPIKE_DIR,
        env=environment,
    )
    marker.write_text(expected + "\n", encoding="ascii", newline="\n")


def install_chromium(node: Path, environment: dict[str, str]) -> None:
    probe = (
        "const fs=require('node:fs');"
        "const {chromium}=require('playwright');"
        "process.exit(fs.existsSync(chromium.executablePath())?0:1)"
    )
    result = subprocess.run(
        [node, "-e", probe],
        cwd=SPIKE_DIR,
        env=environment,
        check=False,
    )
    if result.returncode == 0:
        return
    subprocess.run(
        [
            node,
            SPIKE_DIR / "node_modules" / "playwright" / "cli.js",
            "install",
            "chromium",
        ],
        check=True,
        cwd=SPIKE_DIR,
        env=environment,
    )


def free_ports() -> tuple[int, int]:
    sockets: list[socket.socket] = []
    try:
        for _ in range(2):
            reservation = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            reservation.bind(("127.0.0.1", 0))
            sockets.append(reservation)
        return sockets[0].getsockname()[1], sockets[1].getsockname()[1]
    finally:
        for reservation in sockets:
            reservation.close()


def stop_process(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def main() -> int:
    if sys.version_info[:2] != (3, 13):
        raise RuntimeError(f"Python 3.13 is required, found {sys.version.split()[0]}")
    node, npm = portable_toolchain()
    environment = os.environ.copy()
    environment["PATH"] = str(node.parent) + os.pathsep + environment.get("PATH", "")
    environment["PLAYWRIGHT_BROWSERS_PATH"] = str(BROWSERS_DIR)
    install_dependencies(npm, environment)
    install_chromium(node, environment)

    backend_port, app_port = free_ports()
    environment["SQLPLUS_AGGRID_BACKEND_PORT"] = str(backend_port)
    environment["SQLPLUS_AGGRID_APP_PORT"] = str(app_port)
    backend = subprocess.Popen(
        [
            sys.executable,
            "-u",
            SPIKE_DIR / "backend.py",
            "--host",
            "127.0.0.1",
            "--port",
            str(backend_port),
        ],
        cwd=SPIKE_DIR,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
    )
    try:
        ready_line = backend.stdout.readline() if backend.stdout is not None else ""
        expected_ready = f"READY http://127.0.0.1:{backend_port}"
        if ready_line.strip() != expected_ready:
            raise RuntimeError(f"backend did not start: {ready_line.strip()}")

        build = subprocess.run(
            [
                node,
                SPIKE_DIR / "node_modules" / "typescript" / "bin" / "tsc",
                "--noEmit",
            ],
            cwd=SPIKE_DIR,
            env=environment,
            check=False,
        )
        if build.returncode != 0:
            return build.returncode
        tests = subprocess.run(
            [
                node,
                SPIKE_DIR / "node_modules" / "@playwright" / "test" / "cli.js",
                "test",
            ],
            cwd=SPIKE_DIR,
            env=environment,
            check=False,
        )
        return tests.returncode
    finally:
        stop_process(backend)


if __name__ == "__main__":
    raise SystemExit(main())
