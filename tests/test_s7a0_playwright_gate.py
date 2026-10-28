"""S7a0: screenshot destinations and API startup allowance for the web gate."""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "web_gate_tests", ROOT / "tools/web_gate.py"
)
assert spec is not None and spec.loader is not None
web_gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(web_gate)


def test_gate_helper_is_loaded_from_repository():
    assert Path(web_gate.__file__).resolve() == ROOT / "tools/web_gate.py"


def test_performance_committed_evidence_requires_explicit_opt_in():
    source = (ROOT / "web/tests/report-performance.spec.ts").read_text("utf-8")
    assert re.search(
        r"^const updateEvidence = process\.env\.SQLPLUS_UPDATE_EVIDENCE === '1'$",
        source,
        re.M,
    )
    guarded = list(
        re.finditer(
            r"if \(updateEvidence\) \{"
            r"\s*await mkdir\(evidenceDirectory,\s*\{\s*recursive: true\s*\}\)"
            r"\s*await writeFile\(\s*new URL\(`([^`]+)`, evidenceDirectory\),"
            r"\s*text,?\s*\)\s*\}",
            source,
        )
    )
    assert [match.group(1) for match in guarded] == [
        "s6b-m-first-${machine}-100k.json",
        "s13-m-first-${machine}-1m.json",
    ], "committed evidence must be written only with opt-in"
    rest = source
    for match in reversed(guarded):
        rest = rest[: match.start()] + rest[match.end() :]
    # Outside the opt-in blocks one write goes to the test artifact, and the
    # committed records are only read: S13 compares with the S6b record.
    assert re.findall(r"writeFile\([^)]*\)", rest) == ["writeFile(artifact, text)"]
    assert "mkdir(" not in rest
    assert [
        line.strip() for line in rest.splitlines() if "evidenceDirectory" in line
    ] == [
        "const evidenceDirectory = new URL('../../docs/evidence/', import.meta.url)",
        "new URL(recordName, evidenceDirectory),",
    ]
    assert "await writeFile(artifact, text)" in source[: guarded[0].start()]


def node_json(module: str, expression: str, env: dict[str, str]):
    local = sorted((ROOT / ".tools").glob("node-v24.*"))
    executable = "node.exe" if os.name == "nt" else "bin/node"
    node = str(local[-1] / executable) if local else shutil.which("node")
    assert node is not None, "Node is required for the Playwright gate"
    script = (
        f"const module = await import({json.dumps((ROOT / module).as_uri())});"
        f"console.log(JSON.stringify({expression}));"
    )
    result = subprocess.run(
        [node, "--input-type=module", "--eval", script],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize("value", [None, "", "0", "true", "1"])
def test_screenshots_only_update_committed_captures_with_explicit_opt_in(value):
    env = dict(os.environ)
    env.pop("SQLPLUS_UPDATE_SCREENSHOTS", None)
    if value is not None:
        env["SQLPLUS_UPDATE_SCREENSHOTS"] = value
    paths = node_json(
        "web/tests/screenshots.ts",
        "['s5b-catalog-light.png', 's6a-report-dark.png', 's6b-report-mobile.png']"
        ".map(name => module.screenshotPath(name))",
        env,
    )
    destination = "docs/img" if value == "1" else "web/test-results/screenshots"
    assert [Path(path) for path in paths] == [
        ROOT / destination / filename
        for filename in (
            "s5b-catalog-light.png",
            "s6a-report-dark.png",
            "s6b-report-mobile.png",
        )
    ]


def test_api_fixture_has_three_minutes_to_start_under_load():
    servers = node_json(
        "web/playwright.config.ts", "module.default.webServer", dict(os.environ)
    )
    api = next(server for server in servers if "/health/ready" in server["url"])
    assert api["timeout"] == 180_000


def test_browser_timeouts_cover_loaded_machine_login_and_test_execution():
    config = node_json("web/playwright.config.ts", "module.default", dict(os.environ))
    assert config["timeout"] == 90_000
    assert config["expect"]["timeout"] == 15_000


def test_queue_run_is_held_until_the_target_slot_is_occupied():
    source = (ROOT / "web/tests/report-results.spec.ts").read_text("utf-8")
    queue = source[source.index("test('S6b state: queue_timeout differs") :]
    # The browser must finish loading before the four-second occupying run starts.
    assert queue.index("await page.route(") < queue.index("await page.goto(")
    assert queue.index("await page.goto(") < queue.index("page.request.post(")
    assert queue.index("page.waitForResponse(") < queue.index("await page.goto(")
    assert re.search(r"await heldRequest\s+await route\.continue\(\)", queue)
    assert queue.index("await observeSlot()") < queue.index("page.request.post(")
    assert queue.index("await observer.occupied") < queue.index("releaseRequest()")
    assert queue.index(".toBeLessThan(1500)") < queue.index("releaseRequest()")
    assert "await observer.close()" in queue
    assert "delay: '4'" in queue
    assert "route.fulfill" not in queue
    assert "await page.unrouteAll({ behavior: 'ignoreErrors' })" in queue
    assert "finally {" in queue and "const first = await pending" in queue


def test_queue_occupier_reuses_held_browser_csrf_and_releases_before_cleanup():
    source = (ROOT / "web/tests/report-results.spec.ts").read_text("utf-8")
    queue = source[source.index("test('S6b state: queue_timeout differs") :]
    assert "/api/v1/auth/csrf" not in queue, "a new CSRF fetch rotates the held token"
    assert "new Promise<Request>" in queue
    assert "markRequestHeld(route.request())" in queue
    assert (
        queue.index("const request = await requestHeld")
        < queue.index("const csrf = request.headers()['x-csrf-token']!")
        < queue.index("page.request.post(")
    )
    assert "headers: { 'X-CSRF-Token': csrf }" in queue
    cleanup = queue[queue.rindex("} finally {") :]
    assert cleanup.index("releaseRequest()") < cleanup.index(
        "await page.unrouteAll({ behavior: 'ignoreErrors' })"
    )


def test_pool_success_leases_allow_fresh_connects_without_relaxing_failure_budgets():
    tree = ast.parse((ROOT / "api/tests/test_targets_s2c2.py").read_text("utf-8"))
    budget = next(
        (
            node.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "SUCCESS_LEASE_S"
                for target in node.targets
            )
        ),
        None,
    )
    assert budget is not None, "success leases need a shared load-tolerant budget"
    assert ast.literal_eval(budget) == 10.0
    pool_test = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "test_pool_is_lazy_bounded_retires_and_stops_failed_connects"
    )
    leases = sorted(
        (
            node
            for node in ast.walk(pool_test)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "lease"
        ),
        key=lambda node: node.lineno,
    )
    budgets = [
        next(keyword.value for keyword in lease.keywords if keyword.arg == "timeout_s")
        for lease in leases
    ]
    assert len(budgets) == 10
    for index in (0, 1, 3, 7, 8):
        assert isinstance(budgets[index], ast.Name)
        assert budgets[index].id == "SUCCESS_LEASE_S"
    assert [ast.literal_eval(budgets[index]) for index in (2, 4, 5, 6, 9)] == [
        0.2,
        5.0,
        8.0,
        0.2,
        0.2,
    ]


def test_short_queue_budget_is_applied_only_after_report_seeding():
    tree = ast.parse((ROOT / "web/tests/report_fixture.py").read_text("utf-8"))
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    publications = [
        node
        for node in calls
        if isinstance(node.func, ast.Name) and node.func.id == "publish"
    ]
    short_budgets = [
        node
        for node in calls
        if isinstance(node.func, ast.Name)
        and node.func.id == "Jsonb"
        and node.args
        and isinstance(node.args[0], ast.Dict)
        and ast.literal_eval(node.args[0]) == {"queue_timeout_ms": 1500}
    ]
    assert len(short_budgets) == 1
    assert short_budgets[0].lineno > max(node.end_lineno for node in publications)


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (
            ["static"],
            [
                ["uv", "sync", "--directory", "api", "--frozen", "--inexact"],
                ["npm", "run", "typecheck"],
                ["npm", "run", "format:check"],
                ["npm", "run", "api:check"],
            ],
        ),
        (
            ["e2e", "--runner=npx", "web/tests/foundation.spec.ts", "--runner=other"],
            [
                ["uv", "sync", "--directory", "api", "--frozen", "--inexact"],
                ["npm", "run", "build"],
                ["npx", "playwright", "test", "tests/foundation.spec.ts"],
            ],
        ),
        (
            ["e2e", "--runner=npx"],
            [
                ["uv", "sync", "--directory", "api", "--frozen", "--inexact"],
                ["npm", "run", "build"],
                ["npx", "playwright", "test"],
            ],
        ),
        (
            ["e2e"],
            [
                ["uv", "sync", "--directory", "api", "--frozen", "--inexact"],
                ["npm", "run", "build"],
                ["npx", "playwright", "test"],
            ],
        ),
        (["e2e", "--runner=npx", "web/tests/api_fixture.py"], []),
        (["e2e", "web/tests/api_fixture.py"], []),
        (["build"], [["npm", "run", "build"]]),
    ],
)
def test_gate_commands_sync_api_and_filter_runner_markers(
    monkeypatch, capsys, argv, expected
):
    calls = []

    def record_run(cmd, cwd, env=None):
        calls.append((cmd, cwd))
        return 0

    monkeypatch.setattr(web_gate, "run", record_run)

    assert web_gate.main(argv) == 0
    assert calls == [
        (cmd, web_gate.ROOT if cmd[0] == "uv" else web_gate.WEB) for cmd in expected
    ]
    if not expected:
        assert "nothing to run" in capsys.readouterr().out


def test_e2e_stops_before_playwright_when_the_build_fails(monkeypatch):
    calls = []

    def failed_build(cmd, cwd, env=None):
        calls.append(cmd)
        return 9 if cmd == ["npm", "run", "build"] else 0

    monkeypatch.setattr(web_gate, "run", failed_build)

    assert web_gate.main(["e2e", "web/tests/foundation.spec.ts"]) == 9
    assert calls == [
        ["uv", "sync", "--directory", "api", "--frozen", "--inexact"],
        ["npm", "run", "build"],
    ]


@pytest.mark.parametrize("command", ["static", "e2e"])
def test_gate_fails_fast_with_api_sync_exit_code(monkeypatch, command):
    calls = []

    def failed_sync(cmd, cwd, env=None):
        calls.append((cmd, cwd))
        return 23

    monkeypatch.setattr(web_gate, "run", failed_sync)

    assert web_gate.main([command]) == 23
    assert calls == [
        (
            ["uv", "sync", "--directory", "api", "--frozen", "--inexact"],
            web_gate.ROOT,
        )
    ]
