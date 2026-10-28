"""S13: load and budgets on northwind_1m through a real api process.

One api process (`sqlplus.cli.run_serve`, one worker) serves the module, as
ACCEPTANCE §7.1 asks; M-POOL (§7.4) needs the same process for the timeouts
and the control. A memory test starts a fresh one over the same database: RSS
is the RSS of that process from before its first export (§7.2). The reports
come through the S4b API (§4.5). With SQLPLUS_UPDATE_EVIDENCE=1 a measurement
runs 3 warm-ups and 20 repeats (§7) and writes
docs/evidence/s13-*-<machine>-1m.json; without it one warm-up and one repeat
check the behaviour and the bounds.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import platform
import secrets
import socket
import statistics
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from time import monotonic, sleep

import httpx2 as httpx
import psutil
import psycopg
import pytest
from pgutil import (
    REPO_ROOT,
    require_postgres,
    target_host_port,
    throwaway_database,
    upgrade_head,
)
from psycopg.types.json import Jsonb
from test_targets_s2c2 import _northwind_password

from sqlplus.app import TRACE_HEADER
from sqlplus.passwords import Passwords

PASSWORD = "s13-load-password"
PASSWORD_VAR = "SQLPLUS_TARGET_PASSWORD_S13"
SESSION_COOKIE = "__Host-sqlplus_session"
MIB = 1024 * 1024
EVIDENCE = os.environ.get("SQLPLUS_UPDATE_EVIDENCE") == "1"
MACHINE = {"darwin": "imac", "win32": "windows"}.get(sys.platform, sys.platform)
# §7: three warm-ups are discarded, p95 comes from twenty repeats.
WARMUPS, REPEATS = (3, 20) if EVIDENCE else (1, 1)
# The M-FIRST server bound of §7.6 for the machine, held here by the slowest
# of five simultaneous first pages (docs/PERF.md).
SERVER_P95_MS = {"imac": 600, "windows": 300}
TARGET = "northwind_1m"
TARGET_ROWS = 1_002_075
AUTHOR = "s13_author"
VIEWERS = tuple(f"s13_user_{number}" for number in range(1, 6))
ALL_ORDERS = 2_147_483_647
# The first original order; its three lines in the order of the REF-3 keys.
CONTROL_ORDER = 10248
CONTROL_ROWS = [[10248, 11], [10248, 42], [10248, 72]]
# conn_nw_1m of §4.5; the queue of §7.7 with max_concurrency=2 and a queue
# budget of 7 s, which the requests below outlast; a connection of its own
# for the fairness test.
CONNECTIONS = (
    ("conn_nw_1m", 4, {}),
    ("conn_nw_1m_queue", 2, {"queue_timeout_ms": 7000}),
    ("conn_nw_1m_fair", 4, {}),
)
# REF-3 (§4.3), the text of web/tests/report_fixture.py.
LINES = """SELECT od.order_id AS order_id, od.product_id AS product_id,
p.product_name AS product_name, c.category_name AS category_name,
od.unit_price AS unit_price, od.quantity AS quantity, od.discount AS discount,
(od.unit_price * od.quantity * (1 - od.discount))::numeric(14,2) AS line_amount
FROM order_details AS od JOIN products AS p ON p.product_id = od.product_id
JOIN categories AS c ON c.category_id = p.category_id
WHERE od.order_id = COALESCE(:order_id, od.order_id)"""
# The heavy join of plan.md S13: a self-join on two columns without an index
# (the fixture checks). Every line meets the 465 copies of its original, so
# the join has at least 465 x 1 002 075 rows, and its at most 77 groups are
# fewer than one page: the first FETCH needs the whole join. The preview at
# publish time (max_order_id = 10248) joins three lines with three.
HEAVY = """SELECT a.product_id AS product_id, count(*)::bigint AS matches
FROM order_details AS a JOIN order_details AS b
ON b.unit_price = a.unit_price AND b.quantity = a.quantity
WHERE a.order_id <= :max_order_id AND b.order_id <= :max_order_id
GROUP BY a.product_id"""
# What a measurement depends on; its hashes go into the evidence.
SOURCES = (
    "api/tests/test_load_s13.py",
    "api/src/sqlplus/execution/admission.py",
    "api/src/sqlplus/execution/budget.py",
    "api/src/sqlplus/execution/stream.py",
    "api/src/sqlplus/execution/target.py",
    "api/src/sqlplus/routes/export.py",
    "api/src/sqlplus/routes/run.py",
    "api/src/sqlplus/targets.py",
)


@dataclass(frozen=True)
class _Stack:
    url: str
    base_url: str
    api: psutil.Process
    connections: dict[str, str]
    sessions: dict[str, dict[str, str]]
    target: dict[str, object]


@dataclass(frozen=True)
class _Run:
    trace_id: str
    http_status: int
    sent: float
    # Response headers: the header record of the stream, or the error.
    admitted: float
    ended: float
    error_class: str | None
    trailer: dict[str, object] | None
    rows: list[list[object]]


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[_Stack]:
    if EVIDENCE and MACHINE not in SERVER_P95_MS:
        pytest.fail(f"evidence comes from the protocol machines of §6, not {MACHINE}")
    admin_url = require_postgres()
    host, port = target_host_port()
    password = _northwind_password()
    target = _target_facts(host, port, password)
    with throwaway_database(admin_url) as url:
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("SQLPLUS_DATABASE_URL", url)
            upgrade_head()
        users, connections = _seed(url, host, port)
        directory = tmp_path_factory.mktemp("s13")
        with _api_process(url, password, directory) as (base_url, api):
            with httpx.Client(base_url=base_url, timeout=120) as client:
                _publish_all(client, _login(client, AUTHOR), users, connections)
                sessions = {login: _login(client, login) for login in VIEWERS}
            yield _Stack(url, base_url, api, connections, sessions, target)


def _target_facts(host: str, port: int, password: str) -> dict[str, object]:
    """The ×1M database of §4.1; a missing one fails the module, not skips it."""
    try:
        conn = psycopg.connect(
            host=host,
            port=port,
            dbname=TARGET,
            user="northwind_ro",
            password=password,
            connect_timeout=10,
        )
    except psycopg.OperationalError:
        pytest.fail(f"{TARGET} is unreachable as northwind_ro (env/README.md)")
    with conn:
        rows = conn.execute("SELECT count(*) FROM order_details").fetchone()
        version = conn.execute("SHOW server_version").fetchone()
        read_only = conn.execute("SHOW default_transaction_read_only").fetchone()
        indexes = [
            str(row[0])
            for row in conn.execute(
                "SELECT indexdef FROM pg_indexes WHERE schemaname = 'public' "
                "AND tablename = 'order_details' ORDER BY indexname"
            )
        ]
    assert rows == (TARGET_ROWS,), f"{TARGET} order_details: {rows}"
    # plan.md S13: the heavy join has no index on its columns.
    assert not [
        index for index in indexes if "unit_price" in index or "quantity" in index
    ], indexes
    assert version is not None and read_only is not None
    return {
        "database": TARGET,
        "role": "northwind_ro",
        "rows": TARGET_ROWS,
        "postgres_version": version[0],
        "read_only": read_only[0],
        "order_details_indexes": indexes,
        "python_version": platform.python_version(),
    }


def _seed(url: str, host: str, port: int) -> tuple[dict[str, int], dict[str, str]]:
    """The users and the connections to northwind_1m, by SQL as in §4.5."""
    password_hash = Passwords().hash(PASSWORD)
    with psycopg.connect(url) as conn:
        conn.cursor().executemany(
            "INSERT INTO app_user (login, display_name, role, password_hash) "
            "VALUES (%s, %s, %s, %s)",
            [(AUTHOR, AUTHOR, "author", password_hash)]
            + [(login, login, "viewer", password_hash) for login in VIEWERS],
        )
        users = {
            str(login): int(user_id)
            for login, user_id in conn.execute("SELECT login, id FROM app_user")
        }
        connections = {}
        for name, max_concurrency, budget in CONNECTIONS:
            row = conn.execute(
                "INSERT INTO connection (name, host, port, dbname, username, "
                "secret_provider, secret_payload, default_budget, max_concurrency) "
                "VALUES (%s, %s, %s, %s, 'northwind_ro', 'env', %s, %s, %s) "
                "RETURNING id",
                (
                    name,
                    host,
                    port,
                    TARGET,
                    Jsonb({"env_var": PASSWORD_VAR}),
                    Jsonb(budget),
                    max_concurrency,
                ),
            ).fetchone()
            assert row is not None
            connections[name] = str(row[0])
            conn.execute(
                "INSERT INTO connection_acl (connection_id, user_id, can_use) "
                "VALUES (%s, %s, true)",
                (row[0], users[AUTHOR]),
            )
    return users, connections


@contextmanager
def _api_process(
    url: str, password: str, directory: Path
) -> Iterator[tuple[str, psutil.Process]]:
    """`run_serve` in a process of its own, which reports its own pid.

    On Windows the venv python is a launcher that starts the interpreter as a
    child: RSS and "no restart" belong to the interpreter, not the launcher.
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    pid_file = directory / "api.pid"
    log_file = directory / "api.log"
    env = dict(os.environ, SQLPLUS_DATABASE_URL=url)
    env["SQLPLUS_SECRET_KEY"] = secrets.token_urlsafe(32)
    env[PASSWORD_VAR] = password
    code = (
        "import os, pathlib, sys; "
        "pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); "
        "from sqlplus.cli import run_serve; "
        "run_serve(host='127.0.0.1', port=int(sys.argv[2]))"
    )
    with log_file.open("wb") as log:
        launcher = subprocess.Popen(
            [sys.executable, "-c", code, str(pid_file), str(port)],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    base_url = f"http://127.0.0.1:{port}"
    api = None
    try:
        deadline = monotonic() + 60
        while True:
            if launcher.poll() is not None:
                pytest.fail(f"api exited ({launcher.returncode}): {_tail(log_file)}")
            with contextlib.suppress(httpx.TransportError):
                if httpx.get(base_url + "/health/ready", timeout=5).status_code == 200:
                    break
            if monotonic() > deadline:
                pytest.fail(f"api is not ready after 60 s: {_tail(log_file)}")
            sleep(0.25)
        api = psutil.Process(int(pid_file.read_text()))
        yield base_url, api
    finally:
        if api is not None and api.pid != launcher.pid:
            with contextlib.suppress(psutil.NoSuchProcess):
                api.terminate()
        launcher.terminate()
        try:
            launcher.wait(40)
        except subprocess.TimeoutExpired:
            launcher.kill()
            launcher.wait()


def _tail(path: Path) -> str:
    return path.read_bytes()[-3000:].decode("utf-8", "replace")


def _login(client: httpx.Client, login: str) -> dict[str, str]:
    """Session headers; over plain HTTP the __Host- cookie goes by hand."""
    response = client.post(
        "/api/v1/auth/login", json={"login": login, "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    cookie = response.cookies.get(SESSION_COOKIE)
    assert cookie is not None
    return {
        "X-CSRF-Token": response.json()["csrf_token"],
        "Cookie": f"{SESSION_COOKIE}={cookie}",
    }


def _publish_all(
    client: httpx.Client,
    headers: Mapping[str, str],
    users: Mapping[str, int],
    connections: Mapping[str, str],
) -> None:
    lines = {
        "name": "order_id",
        "pg_type": "integer",
        "ui_type": "number",
        "required": False,
        "default_value": None,
    }
    heavy = {
        "name": "max_order_id",
        "pg_type": "integer",
        "ui_type": "number",
        "required": True,
        "default_value": CONTROL_ORDER,
    }
    viewers = [str(users[login]) for login in VIEWERS]
    for slug, connection, sql, parameter, keys, export in (
        (
            "order_lines_1m",
            "conn_nw_1m",
            LINES,
            lines,
            ("order_id", "product_id"),
            True,
        ),
        ("heavy_join_1m", "conn_nw_1m", HEAVY, heavy, ("product_id",), False),
        ("heavy_join_queue", "conn_nw_1m_queue", HEAVY, heavy, ("product_id",), False),
        ("heavy_join_fair", "conn_nw_1m_fair", HEAVY, heavy, ("product_id",), False),
        (
            "order_lines_fair",
            "conn_nw_1m_fair",
            LINES,
            lines,
            ("order_id", "product_id"),
            False,
        ),
    ):
        _publish(
            client,
            headers,
            connections[connection],
            slug,
            sql,
            parameter,
            keys,
            export=export,
            viewers=viewers,
        )


def _publish(
    client: httpx.Client,
    headers: Mapping[str, str],
    connection_id: str,
    slug: str,
    sql: str,
    parameter: Mapping[str, object],
    keys: Sequence[str],
    *,
    export: bool,
    viewers: Sequence[str],
) -> None:
    """The S4b flow of web/tests/report_fixture.py: draft, preview, seal,
    publish, ACL."""
    created = client.post(
        "/api/v1/reports",
        json={
            "connection_id": connection_id,
            "slug": slug,
            "title": slug,
            "folder": "Нагрузка",
            "description": "S13",
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    path = f"/api/v1/reports/{slug}"
    body = {
        "version": client.get(path + "/draft", headers=headers).json()["version"],
        "sql_text": sql,
        "visualization": "table",
        "chart_config": None,
        "sort_contract": None,
        "budget": {},
        # §4.5: REF-3 on ×1M exports at most 200 000 rows.
        "export_budget": {"row_cap": 200_000} if export else {},
        "export_allowed": export,
        "parameters": [
            dict(parameter, allowed_values=None, sensitivity="none", position=0)
        ],
        "columns": [],
        "links": [],
    }
    saved = client.put(path + "/draft", json=body, headers=headers)
    assert saved.status_code == 200, saved.text
    preview = client.post(
        path + "/preview",
        json={
            "version": saved.json()["version"],
            "parameters": {parameter["name"]: CONTROL_ORDER},
        },
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    assert json.loads(preview.text.splitlines()[-1])["error"] is None, preview.text
    captured = client.get(path + "/draft", headers=headers).json()
    body["version"] = captured["version"]
    body["columns"] = [
        dict(column, sortable=True, is_key=column["name"] in keys)
        for column in captured["columns"]
    ]
    body["sort_contract"] = [
        {"column": key, "direction": "asc", "nulls": "last", "tie_breaker": True}
        for key in keys
    ]
    saved = client.put(path + "/draft", json=body, headers=headers)
    assert saved.status_code == 200, saved.text
    sealed = client.post(
        path + "/seal",
        json={"version": saved.json()["version"]},
        headers={**headers, "Idempotency-Key": f"seal-{slug}"},
    )
    assert sealed.status_code == 201, sealed.text
    published = client.post(
        path + "/publish",
        json={"revision_id": sealed.json()["revision_id"]},
        headers={**headers, "Idempotency-Key": f"publish-{slug}"},
    )
    assert published.status_code == 200, published.text
    entries = client.get(path + "/acl", headers=headers).json()["entries"]
    entries += [
        {
            "role": None,
            "user_id": user_id,
            "can_view": True,
            "can_view_pii": False,
            "can_export": export,
            "can_edit": False,
            "can_publish": False,
            "can_manage_acl": False,
        }
        for user_id in viewers
    ]
    granted = client.put(path + "/acl", json={"entries": entries}, headers=headers)
    assert granted.status_code == 200, granted.text


def _wait_until(at: float | None) -> None:
    if at is not None:
        sleep(max(0.0, at - monotonic()))


def _view(
    stack: _Stack,
    login: str,
    slug: str,
    parameters: Mapping[str, object],
    *,
    timeout_ms: int | None = None,
    at: float | None = None,
) -> _Run:
    """One view run, read to its end; `at` is the monotonic start."""
    body: dict[str, object] = {"parameters": dict(parameters)}
    if timeout_ms is not None:
        body["timeout_ms"] = timeout_ms
    with httpx.Client(base_url=stack.base_url, timeout=120) as client:
        _wait_until(at)
        sent = monotonic()
        with client.stream(
            "POST",
            f"/api/v1/reports/{slug}/run",
            json=body,
            headers=stack.sessions[login],
        ) as response:
            admitted = monotonic()
            if response.status_code == 200:
                records = [json.loads(line) for line in response.iter_lines() if line]
            else:
                records = [json.loads(response.read())]
        ended = monotonic()
    trailer = None
    if response.status_code == 200:
        assert records[0]["type"] == "header", records[0]
        trailer = records[-1]
        assert trailer["type"] == "trailer", trailer
        error = trailer["error"]
        error_class = None if error is None else error["error_class"]
    else:
        error_class = records[0]["error_class"]
    return _Run(
        trace_id=response.headers[TRACE_HEADER],
        http_status=response.status_code,
        sent=sent,
        admitted=admitted,
        ended=ended,
        error_class=error_class,
        trailer=trailer,
        rows=[record["values"] for record in records if record.get("type") == "row"],
    )


def _export(stack: _Stack, login: str, at: float | None = None) -> tuple[str, int, int]:
    """REF-3 on ×1M as CSV: trace_id, lines and bytes; the body is not kept."""
    lines = size = 0
    with httpx.Client(base_url=stack.base_url, timeout=300) as client:
        _wait_until(at)
        with client.stream(
            "POST",
            "/api/v1/reports/order_lines_1m/export",
            json={"parameters": {"order_id": None}},
            headers=stack.sessions[login],
        ) as response:
            assert response.status_code == 200, response.read()
            for chunk in response.iter_bytes():
                lines += chunk.count(b"\n")
                size += len(chunk)
    return response.headers[TRACE_HEADER], lines, size


def _status(stack: _Stack, login: str, trace_id: str) -> dict[str, object]:
    response = httpx.get(
        f"{stack.base_url}/api/v1/runs/{trace_id}",
        headers=stack.sessions[login],
        timeout=30,
    )
    assert response.status_code == 200, response.text
    outcome = response.json()
    assert outcome["status"] != "running", outcome
    return outcome


def _together[T](calls: Sequence[Callable[[], T]]) -> list[T]:
    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        futures = [pool.submit(call) for call in calls]
        return [future.result() for future in futures]


def _instant(value: object) -> datetime:
    return datetime.fromisoformat(str(value))


def _p95(values: Sequence[float]) -> float:
    """Nearest rank (§7.6): the 19th of 20 sorted values."""
    return sorted(values)[math.ceil(0.95 * len(values)) - 1]


@contextmanager
def _busy_backends() -> Iterator[list[int]]:
    """Target backends of northwind_ro that are not idle, every 50 ms."""
    samples: list[int] = []
    done = threading.Event()
    with psycopg.connect(require_postgres(), autocommit=True) as conn:

        def sample() -> None:
            while not done.wait(0.05):
                row = conn.execute(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = %s "
                    "AND usename = 'northwind_ro' AND state <> 'idle'",
                    (TARGET,),
                ).fetchone()
                assert row is not None
                samples.append(int(row[0]))

        thread = threading.Thread(target=sample)
        thread.start()
        try:
            yield samples
        finally:
            done.set()
            thread.join()


def _baseline(stack: _Stack) -> float:
    """§7.2 steps 1-2: ready, no running run, the median of five samples."""
    assert httpx.get(stack.base_url + "/health/ready", timeout=10).status_code == 200
    with psycopg.connect(stack.url) as conn:
        running = conn.execute(
            "SELECT count(*) FROM run WHERE status = 'running'"
        ).fetchone()
    assert running == (0,)
    samples = []
    for index in range(5):
        if index:
            sleep(1)
        samples.append(stack.api.memory_info().rss)
    return statistics.median(samples)


@contextmanager
def _sampled(stack: _Stack) -> Iterator[list[int]]:
    """§7.2 steps 4-5: RSS every 0.25 s, then three samples after the load."""
    samples = [stack.api.memory_info().rss]
    done = threading.Event()

    def sample() -> None:
        while not done.wait(0.25):
            samples.append(stack.api.memory_info().rss)

    thread = threading.Thread(target=sample)
    thread.start()
    try:
        yield samples
    finally:
        done.set()
        thread.join()
    for _ in range(3):
        sleep(0.5)
        samples.append(stack.api.memory_info().rss)


def _machine() -> dict[str, object]:
    cpu = platform.processor()
    if sys.platform == "darwin":
        brand = subprocess.run(
            ["sysctl", "-n", "machdep.cpu.brand_string"],
            capture_output=True,
            text=True,
            check=False,
        )
        cpu = brand.stdout.strip() or cpu
    return {
        "name": MACHINE,
        "platform": sys.platform,
        "release": platform.release(),
        "arch": platform.machine(),
        "cpu": cpu,
        "logical_cpus": psutil.cpu_count(),
        "ram_bytes": psutil.virtual_memory().total,
        # What else ran on the machine (docs/PERF.md: conditions of a run).
        "load_average": [round(value, 2) for value in psutil.getloadavg()],
        "swap_used_bytes": psutil.swap_memory().used,
    }


def _evidence(
    stack: _Stack, name: str, protocol: str, record: Mapping[str, object]
) -> None:
    """docs/evidence/s13-<name>-<machine>-1m.json, only for an evidence run."""
    if not EVIDENCE:
        return
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    payload = {
        "protocol": protocol,
        "measured_at": datetime.now(UTC).isoformat(timespec="milliseconds"),
        "source_commit": commit,
        "source_sha256": {
            source: hashlib.sha256((REPO_ROOT / source).read_bytes()).hexdigest()
            for source in SOURCES
        },
        "machine": _machine(),
        "baseline": stack.target,
        **record,
    }
    path = REPO_ROOT / "docs" / "evidence" / f"s13-{name}-{MACHINE}-1m.json"
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _timeline(runs: Mapping[str, _Run], start: float) -> dict[str, object]:
    return {
        name: {
            "sent_s": round(run.sent - start, 4),
            "waited_s": round(run.admitted - run.sent, 4),
            "ended_s": round(run.ended - start, 4),
            "http_status": run.http_status,
            "error_class": run.error_class,
        }
        for name, run in runs.items()
    }


def test_ref3_text_is_the_one_of_the_acceptance_fixture() -> None:
    fixture = REPO_ROOT / "web" / "tests" / "report_fixture.py"
    assert f'LINES = """{LINES}"""' in fixture.read_text(encoding="utf-8")


def test_m_pool_ten_timeouts_then_the_control_through_the_same_connection(
    stack: _Stack,
) -> None:
    """§7.4: ten timeouts on C, then REF-3 through C succeeds within 10 s."""
    login = VIEWERS[0]
    created = stack.api.create_time()
    recoveries = []
    for _ in range(WARMUPS + REPEATS):
        runs = [
            _view(
                stack,
                login,
                "heavy_join_1m",
                {"max_order_id": ALL_ORDERS},
                timeout_ms=100,
            )
            for _ in range(10)
        ]
        # Step 3: the control right after the terminal status of the tenth.
        tenth = _status(stack, login, runs[-1].trace_id)
        control = _view(stack, login, "order_lines_1m", {"order_id": CONTROL_ORDER})
        outcomes = [_status(stack, login, run.trace_id) for run in runs[:-1]]
        outcomes += [tenth, _status(stack, login, control.trace_id)]
        assert [run.error_class for run in runs] == ["timeout"] * 10
        assert [(item["status"], item["error_class"]) for item in outcomes] == [
            ("failed", "timeout")
        ] * 10 + [("succeeded", None)]
        assert {item["connection_id"] for item in outcomes} == {
            stack.connections["conn_nw_1m"]
        }
        assert [row[:2] for row in control.rows] == CONTROL_ROWS
        recover_s = _instant(outcomes[-1]["finished_at"]) - _instant(
            tenth["finished_at"]
        )
        recoveries.append(recover_s.total_seconds())
    # §7.4 Fail: the api was not restarted between the timeouts and controls.
    assert stack.api.is_running() and stack.api.create_time() == created
    measured = recoveries[WARMUPS:]
    _evidence(
        stack,
        "m-pool",
        "M-POOL",
        {
            "connection": "conn_nw_1m",
            "report": "heavy_join_1m",
            "timeout_ms": 100,
            "control": {"report": "order_lines_1m", "order_id": CONTROL_ORDER},
            "warmups_discarded": WARMUPS,
            "samples_s": measured,
            "p95_s": _p95(measured),
            "limit_s": 10,
            "passed": max(measured) <= 10,
        },
    )
    assert max(measured) <= 10


def test_two_slots_run_two_queue_two_and_time_out_the_fifth(stack: _Stack) -> None:
    """§7.7: max_concurrency=2 and five requests in 1.2 s.

    The first two take the slots for their 5 s statement budget, the next two
    get them inside their 7 s queue budget, the fifth leaves the queue after
    7 s with queue_timeout (503 before any byte).
    """
    start = monotonic() + 0.5
    with _busy_backends() as busy:
        runs = _together(
            [
                partial(
                    _view,
                    stack,
                    login,
                    "heavy_join_queue",
                    {"max_order_id": ALL_ORDERS},
                    at=start + 0.3 * index,
                )
                for index, login in enumerate(VIEWERS)
            ]
        )
    outcomes = [
        _status(stack, login, run.trace_id)
        for login, run in zip(VIEWERS, runs, strict=True)
    ]
    waited = [run.admitted - run.sent for run in runs]
    _evidence(
        stack,
        "queue",
        "S13-QUEUE",
        {
            "connection": "conn_nw_1m_queue",
            "max_concurrency": 2,
            "queue_timeout_ms": 7000,
            "report": "heavy_join_queue",
            "requests": _timeline(dict(zip(VIEWERS, runs, strict=True)), start),
            "busy_backends_peak": max(busy),
        },
    )
    assert [run.error_class for run in runs] == ["timeout"] * 4 + ["queue_timeout"]
    assert [run.http_status for run in runs] == [200] * 4 + [503]
    assert [(item["status"], item["error_class"]) for item in outcomes] == [
        ("failed", "timeout")
    ] * 4 + [("failed", "queue_timeout")]
    assert {item["connection_id"] for item in outcomes} == {
        stack.connections["conn_nw_1m_queue"]
    }
    assert max(busy) == 2
    assert max(waited[:2]) < 2
    assert 3 < min(waited[2:4]) and max(waited[2:4]) < 7
    assert 7 <= runs[4].ended - runs[4].sent < 9


def test_one_user_does_not_block_the_others(stack: _Stack) -> None:
    """EXEC_PIPELINE §7.1: a user slot first, then the FIFO of the connection.

    A sends eight heavy runs to F (max_concurrency 4): four fill F, four wait
    for A's own slots (max_concurrent_runs 4) outside the FIFO. B then waits
    for the first slot A frees, not behind A's backlog (a FIFO of requests
    would admit B about 3 s later), and C on another connection does not wait.
    """
    start = monotonic() + 0.5
    heavy = [
        partial(
            _view,
            stack,
            VIEWERS[0],
            "heavy_join_fair",
            {"max_order_id": ALL_ORDERS},
            timeout_ms=3000,
            at=start + 0.05 * index,
        )
        for index in range(8)
    ]
    b_run = partial(
        _view,
        stack,
        VIEWERS[1],
        "order_lines_fair",
        {"order_id": CONTROL_ORDER},
        at=start + 0.6,
    )
    c_run = partial(
        _view,
        stack,
        VIEWERS[2],
        "order_lines_1m",
        {"order_id": CONTROL_ORDER},
        at=start + 1.0,
    )
    *a, b, c = _together([*heavy, b_run, c_run])
    first_end = min(run.ended for run in a[:4])
    _evidence(
        stack,
        "fairness",
        "S13-FAIRNESS",
        {
            "connection": "conn_nw_1m_fair",
            "max_concurrency": 4,
            "max_concurrent_runs": 4,
            "requests": _timeline(
                {
                    **{f"A{index}": run for index, run in enumerate(a, start=1)},
                    "B": b,
                    "C": c,
                },
                start,
            ),
        },
    )
    assert [run.error_class for run in a] == ["timeout"] * 8
    assert max(run.admitted - run.sent for run in a[:4]) < 2
    assert min(run.admitted for run in a[4:]) - start > 2.5
    assert (b.error_class, [row[:2] for row in b.rows]) == (None, CONTROL_ROWS)
    assert b.admitted - b.sent > 1
    assert b.admitted - first_end < 1.5
    assert (c.error_class, [row[:2] for row in c.rows]) == (None, CONTROL_ROWS)
    assert c.admitted - c.sent < 2
    owners = [VIEWERS[0]] * 8 + [VIEWERS[1], VIEWERS[2]]
    outcomes = [
        _status(stack, login, run.trace_id)
        for login, run in zip(owners, [*a, b, c], strict=True)
    ]
    assert [item["connection_id"] for item in outcomes] == [
        stack.connections["conn_nw_1m_fair"]
    ] * 9 + [stack.connections["conn_nw_1m"]]


def test_five_simultaneous_users_get_their_first_pages(stack: _Stack) -> None:
    """plan.md S13: five users open REF-3 on ×1M at once (four slots of C)."""
    rounds = []
    for _ in range(WARMUPS + REPEATS):
        start = monotonic() + 0.5
        runs = _together(
            [
                partial(
                    _view, stack, login, "order_lines_1m", {"order_id": None}, at=start
                )
                for login in VIEWERS
            ]
        )
        outcomes = [
            _status(stack, login, run.trace_id)
            for login, run in zip(VIEWERS, runs, strict=True)
        ]
        for run, outcome in zip(runs, outcomes, strict=True):
            assert (run.http_status, run.error_class, len(run.rows)) == (200, None, 100)
            assert run.rows[0][:2] == CONTROL_ROWS[0]
            assert run.trailer is not None
            assert run.trailer["truncation_reasons"] == ["page_size"]
            assert (
                outcome["status"],
                outcome["completeness"],
                outcome["row_count"],
                outcome["connection_id"],
            ) == ("succeeded", "truncated", 100, stack.connections["conn_nw_1m"])
        rounds.append([int(outcome["duration_ms"]) for outcome in outcomes])
    worst = [max(durations) for durations in rounds[WARMUPS:]]
    p95 = _p95(worst)
    limit = SERVER_P95_MS.get(MACHINE)
    _evidence(
        stack,
        "five-users",
        "S13-FIVE-USERS",
        {
            "report": "order_lines_1m",
            "parameters": {"order_id": None},
            "users": len(VIEWERS),
            "max_concurrency": 4,
            "warmups_discarded": WARMUPS,
            "rounds_ms": rounds[WARMUPS:],
            "samples_ms": worst,
            "p95_ms": p95,
            "limit_ms": limit,
            "passed": limit is not None and p95 <= limit,
        },
    )
    # A time bound holds on a protocol machine at rest (§6): the evidence run
    # checks it, the regular suite checks the pages.
    if EVIDENCE:
        assert limit is not None and p95 <= limit


def _memory(stack: _Stack, name: str, logins: Sequence[str], directory: Path) -> float:
    """§7.2 in a fresh api process: one baseline before any load, then the
    warm-ups and the repeats, one export per login at once, each peak against
    that baseline; the p95 of the deltas goes into the evidence.

    A baseline per repeat sits on the high-water mark of the repeats before
    it, since freed memory stays in the process: an export that kept every
    row it fetched measured 4 MiB over such a baseline (S13 mutation), and a
    leak across exports would not show at all.
    """
    with _api_process(stack.url, _northwind_password(), directory) as (base, api):
        with httpx.Client(base_url=base, timeout=120) as client:
            sessions = {login: _login(client, login) for login in logins}
        fresh = replace(stack, base_url=base, api=api, sessions=sessions)
        baseline = _baseline(fresh)
        repeats = []
        for _ in range(WARMUPS + REPEATS):
            start = monotonic() + 0.5
            with _sampled(fresh) as samples:
                exports = _together(
                    [partial(_export, fresh, login, start) for login in logins]
                )
                outcomes = [
                    _status(fresh, login, trace_id)
                    for login, (trace_id, _, _) in zip(logins, exports, strict=True)
                ]
            for (_, lines, size), outcome in zip(exports, outcomes, strict=True):
                # The CSV header and 200 000 rows.
                assert lines == 200_001
                assert (
                    outcome["kind"],
                    outcome["status"],
                    outcome["completeness"],
                    outcome["row_count"],
                    outcome["byte_count"],
                ) == ("export", "succeeded", "truncated", 200_000, size)
            peak = max(samples)
            # `after`: the last of the three samples after the load (step 5).
            repeats.append(
                {"peak": peak, "delta": peak - baseline, "after": samples[-1]}
            )
        assert api.is_running()
    measured = repeats[WARMUPS:]
    p95 = _p95([repeat["delta"] for repeat in measured])
    _evidence(
        stack,
        name,
        "M-MEM-EXPORT",
        {
            "report": "order_lines_1m",
            "parameters": {"order_id": None},
            "row_cap": 200_000,
            "exports_at_once": len(logins),
            "rss_interval_s": 0.25,
            "baseline_bytes": baseline,
            "warmups_bytes": repeats[:WARMUPS],
            "repeats_bytes": measured,
            "p95_delta_bytes": p95,
            "limit_delta_bytes": 100 * MIB,
            "passed": p95 <= 100 * MIB,
        },
    )
    return p95


def test_m_mem_export_of_ref3_on_1m(stack: _Stack, tmp_path: Path) -> None:
    """§7.2: peak RSS of the api ≤ baseline + 100 MiB for 200 000 rows."""
    assert _memory(stack, "m-mem-export", VIEWERS[:1], tmp_path) <= 100 * MIB


def test_three_parallel_exports_stay_within_the_same_bound(
    stack: _Stack, tmp_path: Path
) -> None:
    """plan.md S13: three exports at once hold the bound of one (§7.2)."""
    assert _memory(stack, "m-mem-export-x3", VIEWERS[:3], tmp_path) <= 100 * MIB
