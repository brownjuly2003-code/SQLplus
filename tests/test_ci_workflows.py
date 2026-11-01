"""S14b2: the workflows ci_local.py runs; ci.yml as the gate on Linux.

Workflows are read as text, as tests/test_s14a_deploy.py reads them: the
root tests run without PyYAML.
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
CI = WORKFLOWS / "ci.yml"
SUPPLY = WORKFLOWS / "supply-snapshot.yml"
WEB_E2E = ROOT / "tools" / "ci" / "web_e2e.sh"

RUN_RE = re.compile(r"^(?P<lead> *(?:- )?)run: ?(?P<value>.*)$")
ROOT_TEST_RE = re.compile(r"(?<![\w./-])tests/(test_\w+\.py)\b")
ROOT_TESTS_DIR_RE = re.compile(r"(?<![\w./-])tests/?(?=\s|$)")
JOB_RE = re.compile(r"^  ([\w-]+):\s*$")
JOB_KEY_RE = re.compile(r"^    ([\w-]+):", re.M)
PINNED_RE = re.compile(r"^[\w.-]+/[\w.-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+$")
API_PYTEST = "uv run --directory api --frozen pytest -q -rs"
IGNORE_RE = re.compile(r" --ignore=(tests/test_\w+\.py)")
PYTEST_ARGS_RE = re.compile(r"\bpytest\b(?!==)(.*)", re.S)
SELECT_RE = re.compile(r"--lf\b|--last-failed|--ignore|--deselect|\s-[km]\s")


def _workflows() -> list[Path]:
    return sorted([*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")])


def run_blocks(text: str) -> list[str]:
    """The command of every `run:`, a block scalar as its lines."""
    lines = text.splitlines()
    blocks = []
    index = 0
    while index < len(lines):
        match = RUN_RE.match(lines[index])
        index += 1
        if not match:
            continue
        value = match["value"].strip()
        if not value or value[0] not in "|>":
            blocks.append(value)
            continue
        key_column = len(match["lead"])
        body = []
        while index < len(lines):
            line = lines[index]
            if line.strip() and len(line) - len(line.lstrip()) <= key_column:
                break
            body.append(line.strip())
            index += 1
        blocks.append("\n".join(body).strip())
    return blocks


def root_pytest_runs(text: str) -> list[str]:
    """`run:` commands that start pytest in the repository root."""
    return [
        block
        for block in run_blocks(text)
        if "pytest" in block and "--directory" not in block
    ]


def jobs(text: str) -> dict[str, str]:
    body = text.split("\njobs:\n", 1)[1]
    found: dict[str, list[str]] = {}
    current = None
    for line in body.splitlines():
        match = JOB_RE.match(line)
        if match:
            current = match[1]
            found[current] = []
        elif current is not None:
            found[current].append(line)
    return {name: "\n".join(lines) + "\n" for name, lines in found.items()}


def _ci_jobs() -> dict[str, str]:
    return jobs(CI.read_text(encoding="utf-8"))


def test_run_blocks_reads_inline_literal_and_folded_commands() -> None:
    text = (
        "jobs:\n"
        "  a:\n"
        "    steps:\n"
        "      - run: python -m pytest -q tests/test_one.py\n"
        "      - name: two\n"
        "        run: >-\n"
        "          python -m pytest -q\n"
        "          tests/test_two.py\n"
        "\n"
        "          tests/test_three.py\n"
        "      - run: |\n"
        "          uv run --directory api pytest -q tests/test_api.py\n"
        "        env:\n"
        "          X: tests/test_four.py\n"
    )
    assert run_blocks(text) == [
        "python -m pytest -q tests/test_one.py",
        "python -m pytest -q\ntests/test_two.py\n\ntests/test_three.py",
        "uv run --directory api pytest -q tests/test_api.py",
    ]
    names = [n for b in root_pytest_runs(text) for n in ROOT_TEST_RE.findall(b)]
    assert names == ["test_one.py", "test_two.py", "test_three.py"]
    assert ROOT_TEST_RE.findall("pytest api/tests/test_x.py ./tests/test_y.py") == []
    assert PYTEST_ARGS_RE.search("python -m pip install pytest==9.1.1") is None
    for flags in ("-k slow", "-m 'not load'", "--lf", "--deselect t.py::a"):
        args = PYTEST_ARGS_RE.search(f"python -m pytest -q {flags} tests/test_x.py")
        assert args and SELECT_RE.search(args[1]), flags


def test_every_root_test_file_runs_in_exactly_one_workflow() -> None:
    files = sorted(path.name for path in (ROOT / "tests").glob("test_*.py"))
    runs: dict[str, list[str]] = defaultdict(list)
    for workflow in _workflows():
        for block in root_pytest_runs(workflow.read_text(encoding="utf-8")):
            for name in ROOT_TEST_RE.findall(block):
                runs[name].append(workflow.name)
    missing = [name for name in files if name not in runs]
    assert not missing, (
        f"no workflow runs {missing}: add each to the root-tests job of ci.yml"
    )
    twice = {name: where for name, where in runs.items() if len(where) > 1}
    assert not twice, f"run more than once: {twice}"
    stale = sorted(set(runs) - set(files))
    assert not stale, f"workflows run files that do not exist: {stale}"


def test_no_workflow_runs_the_root_tests_directory_whole() -> None:
    for workflow in _workflows():
        for block in root_pytest_runs(workflow.read_text(encoding="utf-8")):
            assert not ROOT_TESTS_DIR_RE.search(block), (
                f"{workflow.name}: name the files, so each runs in one workflow"
            )


def test_every_job_runs_on_ubuntu_with_its_own_timeout() -> None:
    # ci_local.py skips windows and macos jobs, and the gate would be
    # INCOMPLETE (S14b DoD: a full --runner linux run PASS).
    for workflow in _workflows():
        for name, block in jobs(workflow.read_text(encoding="utf-8")).items():
            assert re.search(r"^    runs-on: ubuntu-[\w.]+$", block, re.M), (
                f"{workflow.name} {name}"
            )
            assert re.search(r"^    timeout-minutes: \d+$", block, re.M), (
                f"{workflow.name} {name}"
            )


def test_no_workflow_repeats_a_job_or_a_job_key() -> None:
    # The checks here read the text and find the first `runs-on:`; YAML keeps
    # the last of two, and GitHub refuses the file.
    for workflow in _workflows():
        text = workflow.read_text(encoding="utf-8")
        body = text.split("\njobs:\n", 1)[1]
        ids = [match[1] for line in body.splitlines() if (match := JOB_RE.match(line))]
        assert len(ids) == len(set(ids)), f"{workflow.name}: {ids}"
        for name, block in jobs(text).items():
            keys = JOB_KEY_RE.findall(block)
            repeated = sorted({key for key in keys if keys.count(key) > 1})
            assert not repeated, f"{workflow.name} {name}: {repeated}"


def test_every_action_is_pinned_by_commit() -> None:
    for workflow in _workflows():
        for line in workflow.read_text(encoding="utf-8").splitlines():
            if line.lstrip().startswith(("- uses:", "uses:")):
                ref = line.split("uses:", 1)[1].strip()
                assert PINNED_RE.fullmatch(ref), f"{workflow.name}: {ref}"


def test_ci_triggers_permissions_and_concurrency() -> None:
    text = CI.read_text(encoding="utf-8")
    assert (
        "on:\n"
        "  pull_request:\n"
        "    paths-ignore: ['**.md']\n"
        "  push:\n"
        "    branches: [main]\n"
        "    paths-ignore: ['**.md']\n"
        "  workflow_dispatch:\n"
    ) in text
    assert "\npermissions:\n  contents: read\n" in text
    assert "\nconcurrency:\n  group: ci-${{ github.ref }}\n" in text
    assert "  cancel-in-progress: true\n" in text
    assert "secrets." not in text


def test_ci_has_the_five_jobs_on_ubuntu_2404() -> None:
    found = _ci_jobs()
    assert list(found) == ["lint", "api-tests", "api-load", "root-tests", "web-e2e"]
    for name, block in found.items():
        assert "\n    runs-on: ubuntu-24.04\n" in block, name


def _steps(block: str) -> list[str]:
    return run_blocks("jobs:\n" + block)


def test_lint_runs_the_pinned_gate_ruff_over_the_whole_tree() -> None:
    steps = _steps(_ci_jobs()["lint"])
    install = next(step for step in steps if "pip install" in step)
    assert re.search(r"\bruff==\d+\.\d+\.\d+\b", install), install
    assert "python -m ruff format --check ." in steps
    assert "python -m ruff check ." in steps
    assert steps.index("python -m ruff format --check .") < steps.index(
        "python -m ruff check ."
    )


def test_tool_pins_are_the_same_in_every_workflow() -> None:
    pins: dict[str, set[str]] = defaultdict(set)
    for workflow in _workflows():
        text = workflow.read_text(encoding="utf-8")
        for tool, version in re.findall(r"\b(uv|pytest)==([\w.]+)", text):
            pins[tool].add(version)
        for key in ("python-version", "node-version"):
            for version in re.findall(rf"{key}: '([^']+)'", text):
                pins[key].add(version)
    assert {tool: len(versions) for tool, versions in pins.items()} == {
        "uv": 1,
        "pytest": 1,
        "python-version": 1,
        "node-version": 1,
    }, pins


def test_lint_runs_the_ratchet_and_the_web_checks() -> None:
    steps = _steps(_ci_jobs()["lint"])
    assert "python tools/mypy_ratchet.py" in steps
    assert "--update" not in CI.read_text(encoding="utf-8")
    order = [
        "uv sync --directory api --locked",
        "python tools/mypy_ratchet.py",
        "npm ci --no-audit --no-fund",
        "npm run format:check",
        "npm run api:check",
        "npm run build",
    ]
    assert [step for step in steps if step in order] == order


def test_postgres_service_is_16_without_a_password() -> None:
    for name in ("api-tests", "api-load", "web-e2e"):
        block = _ci_jobs()[name]
        assert "\n        image: postgres:16\n" in block, name
        assert "\n          POSTGRES_HOST_AUTH_METHOD: trust\n" in block, name
        assert "PASSWORD" not in block.replace("AUTH_METHOD", ""), name
        assert (
            "\n      SQLPLUS_TEST_ADMIN_URL: "
            "postgresql://postgres@localhost:5432/postgres\n"
        ) in block, name
        assert "\n      SQLPLUS_TEST_PG_MAJOR: '16'\n" in block, name
        steps = _steps(block)
        client = next(i for i, s in enumerate(steps) if "postgresql-client-16" in s)
        service = steps.index("python tools/ci/pg_service.py")
        tests = next(i for i, s in enumerate(steps) if "pytest" in s or "web_e2e" in s)
        assert client < service < tests, name


def _load_files() -> list[str]:
    """The API test files job api-tests leaves to job api-load."""
    return IGNORE_RE.findall(_steps(_ci_jobs()["api-tests"])[-1])


def test_api_tests_run_the_api_suite_but_the_load_tests() -> None:
    steps = _steps(_ci_jobs()["api-tests"])
    files = _load_files()
    assert "tests/test_load_s13.py" in files
    assert steps[-1] == API_PYTEST + "".join(f" --ignore={name}" for name in files)
    for name in files:
        assert (ROOT / "api" / name).is_file(), name
    assert steps.index("npm run build") < len(steps) - 1


def test_api_load_runs_those_files_and_retries_only_the_failed_ones() -> None:
    # Admission bounds of 2 s break under foreign load on a shared host: one
    # retry of the failed tests, a second failure is red (s14b-ci.md).
    files = " ".join(_load_files())
    first, warning, retry = _steps(_ci_jobs()["api-load"])[-1].splitlines()
    assert first == f"{API_PYTEST} {files} && exit 0"
    assert warning.startswith('echo "::warning::') and warning.endswith('"')
    assert retry == f"{API_PYTEST} --lf {files}"


def test_no_other_step_retries_or_leaves_out_tests() -> None:
    found = _ci_jobs()
    split = {_steps(found[name])[-1] for name in ("api-tests", "api-load")}
    for workflow in _workflows():
        for block in run_blocks(workflow.read_text(encoding="utf-8")):
            args = PYTEST_ARGS_RE.search(block)
            if args and block not in split:
                assert not SELECT_RE.search(args[1]), f"{workflow.name}: {block}"


def test_web_e2e_runs_the_harness_steps_under_xvfb() -> None:
    assert _steps(_ci_jobs()["web-e2e"])[-1] == "bash tools/ci/web_e2e.sh"
    script = WEB_E2E.read_text(encoding="utf-8")
    commands = [
        line.strip()
        for line in script.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert commands[0] == "set -euo pipefail"
    expected = [
        "npm ci --no-audit --no-fund",
        "npx playwright install --with-deps chromium",
        'uv sync --directory "$root/api" --frozen',
        "npm run build",
        "node scripts/e2e-api.mjs --cleanup",
    ]
    assert [line for line in commands if line in expected] == expected
    assert commands[-1].startswith("exec xvfb-run --auto-servernum ")
    assert commands[-1].endswith(' npx playwright test "$@"')
    # The API fixture generates the key for each run.
    assert not [line for line in commands if "SQLPLUS_SECRET_KEY" in line]


def test_fresh_audit_runs_on_linux_with_the_same_commands() -> None:
    block = jobs(SUPPLY.read_text(encoding="utf-8"))["fresh-audit"]
    assert "\n    runs-on: ubuntu-24.04\n" in block
    assert "powershell" not in block and "npm.cmd" not in block
    steps = _steps(block)
    assert (
        "npm audit --package-lock-only --json > ../.tmp/fresh-supply/npm-audit.json"
        in steps
    )
    assert (
        "npm sbom --package-lock-only --sbom-format cyclonedx"
        " > ../.tmp/fresh-supply/web.cdx.json"
    ) in steps
    audit = next(step for step in steps if step.startswith("pip-audit "))
    for flag in ("--no-deps", "--disable-pip", "--strict"):
        assert flag in audit
    assert steps[-1].endswith(
        "python tools/supply_check.py --snapshot .tmp/fresh-supply "
        "--license-policy docs/security/s12-licenses/policy.json"
    )
