"""M-FIRST ±15 %, owner decision 2026-11-07: S6b code and HEAD in one window.

Two clones (S6b record commit and HEAD) each start their own e2e API fixture
(web/tests/api_fixture.py, the port patched to 8765 and 8766). The first page
of order_lines_100k is requested from both in turn, A B then B A, so every
sample pair sees the same load of the machine. Server time is
run.duration_ms of GET /api/v1/runs/{trace_id}, as in ACCEPTANCE.md §7.6.
3 warm-ups and 20 measured runs per side, p95 nearest-rank (the 19th);
pass when |p95_head - p95_s6b| / p95_s6b <= 0.15 and p95_head <= 300 ms.

    python web/tests/mfirst_ab.py --s6b bce9c5f --head HEAD

Clones go to .tmp/mfirst_ab/; each fixture drops its sqlplus_test_* databases
with --cleanup at the end. Writes docs/evidence/s13-m-first-ab-windows-100k.json.
Stdlib only, Python 3.12+ to run.
"""

from __future__ import annotations

import argparse
import http.client
import json
import math
import os
import platform
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
WORK = REPO / ".tmp" / "mfirst_ab"
PASSWORD = "SQLplus-browser-fixture-2026"
TRACE = "X-SQLplus-Trace-Id"
SLUG = "order_lines_100k"
WARMUPS, REPEATS, LIMIT, SERVER_MS = 3, 20, 0.15, 300
PORT_LINE = 'run_serve(host="127.0.0.1", port=8765)'


def sh(*args: str, cwd: Path | None = None) -> str:
    return subprocess.run(
        args, cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def prepare(side: str, commit: str, port: int) -> Path:
    tree = WORK / side
    if tree.exists():
        # git objects are read-only on Windows.
        shutil.rmtree(tree, onexc=lambda f, p, _: (os.chmod(p, 0o700), f(p)))
    sh(
        "git",
        "-c",
        "core.autocrlf=false",
        "clone",
        "-q",
        "--no-checkout",
        str(REPO),
        str(tree),
    )
    sh(
        "git",
        "-c",
        "core.autocrlf=false",
        "-c",
        "advice.detachedHead=false",
        "checkout",
        "-q",
        commit,
        cwd=tree,
    )
    fixture = tree / "web" / "tests" / "api_fixture.py"
    text = fixture.read_text(encoding="utf-8")
    assert text.count(PORT_LINE) == 1, f"{side}: port line not found"
    fixture.write_text(
        text.replace(PORT_LINE, f'run_serve(host="127.0.0.1", port={port})'),
        encoding="utf-8",
        newline="\n",
    )
    # The fixture keeps its state and reset links in the ignored .tmp/.
    (tree / ".tmp").mkdir(exist_ok=True)
    sh("uv", "sync", "--frozen", "--directory", str(tree / "api"))
    return tree


def python_of(tree: Path) -> Path:
    if os.name == "nt":
        return tree / "api" / ".venv" / "Scripts" / "python.exe"
    return tree / "api" / ".venv" / "bin" / "python"


def request(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    payload = None if body is None else json.dumps(body)
    hdrs = dict(headers or {})
    if payload is not None:
        hdrs["Content-Type"] = "application/json"
    conn.request(method, path, payload, hdrs)
    response = conn.getresponse()
    data = response.read()
    conn.close()
    return response, data


def wait_ready(port: int, process: subprocess.Popen, seconds: int = 300) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"fixture on {port} exited with {process.returncode}")
        try:
            response, _ = request(port, "GET", "/health/ready")
            if response.status == 200:
                return
        except OSError:
            pass
        time.sleep(1)
    raise RuntimeError(f"fixture on {port} not ready in {seconds} s")


def login(port: int) -> dict[str, str]:
    response, data = request(
        port,
        "POST",
        "/api/v1/auth/login",
        {"login": "acc_viewer", "password": PASSWORD},
    )
    assert response.status == 200, data
    cookie = next(
        value.split(";", 1)[0]
        for key, value in response.getheaders()
        # S6b and HEAD name the session cookie differently.
        if key.lower() == "set-cookie" and "session" in value.split("=", 1)[0]
    )
    return {"Cookie": cookie, "X-CSRF-Token": json.loads(data)["csrf_token"]}


def first_page(port: int, headers: dict[str, str]) -> dict[str, object]:
    body = {"parameters": {"order_id": None}, "offset": 0, "page_size": 100}
    start = time.perf_counter()
    response, data = request(port, "POST", f"/api/v1/reports/{SLUG}/run", body, headers)
    http_ms = (time.perf_counter() - start) * 1000
    assert response.status == 200, data[:300]
    records = [json.loads(line) for line in data.splitlines() if line.strip()]
    trailer = records[-1]
    assert trailer["type"] == "trailer" and trailer["error"] is None, trailer
    rows = sum(1 for r in records if r.get("type") == "row")
    assert rows == body["page_size"], rows
    trace = response.getheader(TRACE)
    status, run = request(port, "GET", f"/api/v1/runs/{trace}", headers=headers)
    assert status.status == 200, run[:300]
    view = json.loads(run)
    return {
        "server_ms": view["duration_ms"],
        "http_ms": round(http_ms, 1),
        "trace_id": trace,
        "rows": rows,
    }


def p95(values: list[float]) -> float:
    return sorted(values)[math.ceil(0.95 * len(values)) - 1]


def verdict(old: float, new: float) -> tuple[float, bool]:
    change = (new - old) / old
    return change, abs(change) <= LIMIT and new <= SERVER_MS


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--s6b", default="bce9c5f")
    parser.add_argument("--head", default="HEAD")
    args = parser.parse_args()
    commits = {
        "s6b": sh("git", "rev-parse", args.s6b, cwd=REPO),
        "head": sh("git", "rev-parse", args.head, cwd=REPO),
    }
    ports = {"s6b": 8765, "head": 8766}
    trees = {side: prepare(side, commits[side], ports[side]) for side in commits}
    processes: dict[str, subprocess.Popen] = {}
    logs = {side: open(WORK / f"{side}.log", "w", encoding="utf-8") for side in trees}
    try:
        for side, tree in trees.items():
            processes[side] = subprocess.Popen(
                [str(python_of(tree)), "web/tests/api_fixture.py"],
                cwd=tree,
                stdout=logs[side],
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
            wait_ready(ports[side], processes[side])
        sessions = {side: login(ports[side]) for side in trees}
        samples: dict[str, list[dict[str, object]]] = {side: [] for side in trees}
        measured_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        for iteration in range(WARMUPS + REPEATS):
            order = ("s6b", "head") if iteration % 2 == 0 else ("head", "s6b")
            for side in order:
                sample = first_page(ports[side], sessions[side])
                sample["iteration"] = iteration + 1
                sample["first_in_pair"] = side == order[0]
                samples[side].append(sample)
                print(
                    side,
                    iteration + 1,
                    sample["server_ms"],
                    sample["http_ms"],
                    flush=True,
                )
    finally:
        for side, process in processes.items():
            process.terminate()
            process.wait(30)
            logs[side].close()
            subprocess.run(
                [str(python_of(trees[side])), "web/tests/api_fixture.py", "--cleanup"],
                cwd=trees[side],
                check=False,
            )
    result: dict[str, object] = {}
    for side in trees:
        kept = samples[side][WARMUPS:]
        result[side] = {
            "commit": commits[side],
            "warmups_discarded": samples[side][:WARMUPS],
            "samples": kept,
            "p95": {
                "server_ms": p95([s["server_ms"] for s in kept]),
                "http_ms": p95([s["http_ms"] for s in kept]),
            },
            "median_server_ms": sorted(s["server_ms"] for s in kept)[
                REPEATS // 2 - 1 : REPEATS // 2 + 1
            ],
        }
    old = result["s6b"]["p95"]["server_ms"]
    new = result["head"]["p95"]["server_ms"]
    change, passed = verdict(old, new)
    evidence = {
        "protocol": "M-FIRST A/B",
        "slice": "S13",
        "decision": "owner 2026-11-07: S6b code and HEAD in one window, compared to each other",
        "measured_at": measured_at,
        "machine": {
            "platform": sys.platform,
            "release": platform.release(),
            "cpu": platform.processor(),
            "logical_cpus": os.cpu_count(),
        },
        "volume": "northwind_100k",
        "report": SLUG,
        "actor": "acc_viewer",
        "request": {"parameters": {"order_id": None}, "offset": 0, "page_size": 100},
        "server_interval": "GET /api/v1/runs/{trace_id}: run.duration_ms",
        "order": "pairs, S6b first on odd iterations, HEAD first on even",
        "p95_method": "nearest-rank: ceil(0.95 * 20) = 19; warmups excluded",
        "sides": result,
        "change_server": change,
        "limit": LIMIT,
        "server_limit_ms": SERVER_MS,
        "passed": passed,
    }
    out = REPO / "docs" / "evidence" / "s13-m-first-ab-windows-100k.json"
    out.write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"s6b p95 {old} ms, head p95 {new} ms, change {change:+.1%}, passed={passed}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
