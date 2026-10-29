"""S14b2: tools/mypy_ratchet.py, the per (file, error code) mypy ratchet."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "mypy_ratchet.py"
BASELINE = ROOT / "tools" / "mypy_baseline.json"


def _module():
    spec = importlib.util.spec_from_file_location("mypy_ratchet_s14b2", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _error(file: str, code: str | None, line: int = 1, severity: str = "error") -> str:
    record = {
        "file": file,
        "line": line,
        "column": 1,
        "message": f"message {line}",
        "hint": None,
        "code": code,
        "severity": severity,
    }
    return json.dumps(record)


def _baseline(tmp_path: Path, errors: dict[str, dict[str, int]]) -> Path:
    path = tmp_path / "baseline.json"
    path.write_text(json.dumps({"mypy": "2.4.1", "errors": errors}), encoding="utf-8")
    return path


def _run(
    tmp_path: Path, baseline: Path, lines: list[str], *extra: str
) -> subprocess.CompletedProcess[str]:
    output = tmp_path / "mypy.jsonl"
    output.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--baseline",
            str(baseline),
            "--mypy-output",
            str(output),
            *extra,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


BASE = {"api/src/sqlplus/a.py": {"arg-type": 2, "index": 1}}
SAME = [
    _error("src/sqlplus/a.py", "arg-type", 1),
    _error("src/sqlplus/a.py", "arg-type", 2),
    _error("src/sqlplus/a.py", "index", 3),
]


def test_equal_counts_pass(tmp_path: Path) -> None:
    proc = _run(tmp_path, _baseline(tmp_path, BASE), SAME)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.startswith(
        "PASS mypy ratchet (mypy==2.4.1): 3 errors in 2 pairs"
    )
    assert "can shrink" not in proc.stdout


def test_a_new_pair_fails_and_prints_its_errors(tmp_path: Path) -> None:
    lines = [*SAME, _error("src/sqlplus/b.py", "attr-defined", 7)]
    proc = _run(tmp_path, _baseline(tmp_path, BASE), lines)
    assert proc.returncode == 1
    assert "api/src/sqlplus/b.py [attr-defined]: 1 (baseline 0)" in proc.stdout
    assert "api/src/sqlplus/b.py:7: message 7 [attr-defined]" in proc.stdout
    assert "api/src/sqlplus/a.py" not in proc.stdout


def test_a_new_code_in_a_known_file_fails(tmp_path: Path) -> None:
    lines = [*SAME, _error("src/sqlplus/a.py", "misc", 9)]
    proc = _run(tmp_path, _baseline(tmp_path, BASE), lines)
    assert proc.returncode == 1
    assert "api/src/sqlplus/a.py [misc]: 1 (baseline 0)" in proc.stdout


def test_one_more_error_of_a_pair_fails(tmp_path: Path) -> None:
    lines = [*SAME, _error("src/sqlplus/a.py", "arg-type", 4)]
    proc = _run(tmp_path, _baseline(tmp_path, BASE), lines)
    assert proc.returncode == 1
    assert "api/src/sqlplus/a.py [arg-type]: 3 (baseline 2)" in proc.stdout


def test_a_fall_in_one_pair_does_not_hide_a_rise_in_another(tmp_path: Path) -> None:
    lines = [
        _error("src/sqlplus/a.py", "index", 3),
        _error("src/sqlplus/a.py", "index", 5),
    ]
    proc = _run(tmp_path, _baseline(tmp_path, BASE), lines)
    assert proc.returncode == 1
    assert "api/src/sqlplus/a.py [index]: 2 (baseline 1)" in proc.stdout


def test_fewer_errors_pass_and_name_the_pairs_to_shrink(tmp_path: Path) -> None:
    proc = _run(tmp_path, _baseline(tmp_path, BASE), SAME[:1])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (
        "the baseline can shrink (python tools/mypy_ratchet.py --update):"
        in proc.stdout
    )
    assert "api/src/sqlplus/a.py [arg-type]: 1 (baseline 2)" in proc.stdout
    assert "api/src/sqlplus/a.py [index]: 0 (baseline 1)" in proc.stdout


def test_notes_do_not_count(tmp_path: Path) -> None:
    lines = [*SAME, _error("src/sqlplus/a.py", "misc", 8, severity="note")]
    proc = _run(tmp_path, _baseline(tmp_path, BASE), lines)
    assert proc.returncode == 0, proc.stdout


def test_windows_paths_are_the_same_pairs(tmp_path: Path) -> None:
    lines = [line.replace("src/sqlplus/", "src\\\\sqlplus\\\\") for line in SAME]
    assert all("\\\\" in line for line in lines)
    proc = _run(tmp_path, _baseline(tmp_path, BASE), lines)
    assert proc.returncode == 0, proc.stdout


def test_an_error_without_a_code_is_its_own_pair(tmp_path: Path) -> None:
    lines = [*SAME, _error("src/sqlplus/a.py", None, 6)]
    proc = _run(tmp_path, _baseline(tmp_path, BASE), lines)
    assert proc.returncode == 1
    assert "api/src/sqlplus/a.py [none]: 1 (baseline 0)" in proc.stdout


def test_update_lowers_the_baseline_and_drops_empty_pairs(tmp_path: Path) -> None:
    base = {**BASE, "api/src/sqlplus/b.py": {"misc": 1}}
    baseline = _baseline(tmp_path, base)
    proc = _run(tmp_path, baseline, SAME[:1], "--update")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "baseline updated: 4 -> 1 errors" in proc.stdout
    raw = baseline.read_bytes()
    assert b"\r" not in raw and raw.endswith(b"}\n")
    data = json.loads(raw)
    assert data == {
        "mypy": "2.4.1",
        "errors": {"api/src/sqlplus/a.py": {"arg-type": 1}},
    }
    again = _run(tmp_path, baseline, SAME[:1])
    assert again.returncode == 0 and "can shrink" not in again.stdout


def test_update_never_raises_a_count(tmp_path: Path) -> None:
    baseline = _baseline(tmp_path, BASE)
    before = baseline.read_bytes()
    lines = [SAME[0], _error("src/sqlplus/b.py", "misc", 2)]
    proc = _run(tmp_path, baseline, lines, "--update")
    assert proc.returncode == 1
    assert "the baseline is not changed" in proc.stdout
    assert baseline.read_bytes() == before


def test_update_without_a_change_keeps_the_file(tmp_path: Path) -> None:
    baseline = _baseline(tmp_path, BASE)
    before = baseline.read_bytes()
    proc = _run(tmp_path, baseline, SAME, "--update")
    assert proc.returncode == 0
    assert "baseline unchanged: 3 errors" in proc.stdout
    assert baseline.read_bytes() == before


@pytest.mark.parametrize(
    "line",
    [
        "Found 3 errors in 1 file",
        "[]",
        json.dumps({"file": "src/a.py", "line": 1}),
        json.dumps({"file": "src/a.py", "severity": "error", "code": 3}),
    ],
)
def test_output_that_is_not_mypy_json_is_an_error(tmp_path: Path, line: str) -> None:
    proc = _run(tmp_path, _baseline(tmp_path, BASE), [*SAME, line])
    assert proc.returncode == 2
    assert proc.stderr.startswith("ERROR mypy ratchet: mypy output line 4")


@pytest.mark.parametrize(
    "data",
    [
        {"mypy": "2.4", "errors": {}},
        {"mypy": ">=2.4.1", "errors": {}},
        {"mypy": "2.4.1"},
        {"mypy": "2.4.1", "errors": {}, "extra": 1},
        {"mypy": "2.4.1", "errors": []},
        {"mypy": "2.4.1", "errors": {"src/sqlplus/a.py": {"misc": 1}}},
        {"mypy": "2.4.1", "errors": {"api/src/sqlplus/a.py": {}}},
        {"mypy": "2.4.1", "errors": {"api/src/sqlplus/a.py": {"misc": 0}}},
        {"mypy": "2.4.1", "errors": {"api/src/sqlplus/a.py": {"misc": -1}}},
        {"mypy": "2.4.1", "errors": {"api/src/sqlplus/a.py": {"misc": True}}},
        {"mypy": "2.4.1", "errors": {"api/src/sqlplus/a.py": {"misc": 1.0}}},
        {"mypy": "2.4.1", "errors": {"api/src/sqlplus/a.py": {"Bad Code": 1}}},
    ],
)
def test_a_bad_baseline_is_an_error(tmp_path: Path, data: object) -> None:
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps(data), encoding="utf-8")
    proc = _run(tmp_path, baseline, SAME)
    assert proc.returncode == 2
    assert proc.stderr.startswith("ERROR mypy ratchet:")


def test_a_missing_baseline_is_an_error(tmp_path: Path) -> None:
    proc = _run(tmp_path, tmp_path / "absent.json", SAME)
    assert proc.returncode == 2


def test_mypy_runs_pinned_in_the_locked_api_environment() -> None:
    command = _module().mypy_command("2.4.1")
    assert command[:8] == [
        "uv",
        "run",
        "--directory",
        str(ROOT / "api"),
        "--frozen",
        "--with",
        "mypy==2.4.1",
        "mypy",
    ]
    assert command[8:] == [
        "--output",
        "json",
        "--platform",
        "linux",
        "--python-version",
        "3.13",
        "src",
    ]


@pytest.mark.parametrize(
    ("returncode", "stdout"),
    [(1, ""), (0, _error("src/sqlplus/a.py", "misc"))],
)
def test_an_exit_code_that_contradicts_the_output_is_an_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    returncode: int,
    stdout: str,
) -> None:
    module = _module()
    monkeypatch.setattr(module, "run_mypy", lambda version: (returncode, stdout))
    assert module.main(["--baseline", str(_baseline(tmp_path, BASE))]) == 2
    assert f"mypy exited {returncode}" in capsys.readouterr().err


def test_a_mypy_crash_is_an_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    module = _module()

    def crashed(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            [], 2, "", "Traceback\nAssertionError: boom\n"
        )

    monkeypatch.setattr(module.subprocess, "run", crashed)
    assert module.main(["--baseline", str(_baseline(tmp_path, BASE))]) == 2
    assert "mypy exited 2: Traceback | AssertionError: boom" in capsys.readouterr().err


def test_the_checked_in_baseline_is_valid_and_names_existing_files() -> None:
    module = _module()
    version, counts = module.load_baseline(BASELINE)
    assert re.fullmatch(r"\d+\.\d+\.\d+", version)
    assert counts, "an empty baseline: drop the ratchet or keep a pair"
    for file, _code in counts:
        assert (ROOT / file).is_file(), file
        assert file.startswith("api/src/sqlplus/")
    text = BASELINE.read_text(encoding="utf-8")
    assert text == module.dump_baseline(version, counts)
