"""Adversarial CLI checks for the offline S12 supply snapshot verifier."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "tools" / "supply_check.py"


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def snapshot(tmp_path: Path) -> tuple[Path, Path]:
    (tmp_path / "web").mkdir()
    (tmp_path / "api").mkdir()
    output = tmp_path / "snapshot"
    output.mkdir()
    write_json(
        tmp_path / "web/package-lock.json",
        {
            "lockfileVersion": 3,
            "packages": {
                "": {"name": "app", "version": "1"},
                "node_modules/web-lib": {"version": "1.2.3"},
            },
        },
    )
    (tmp_path / "api/uv.lock").write_text(
        'version = 1\n[[package]]\nname = "api-lib"\nversion = "2.3.4"\n'
        'source = { registry = "https://pypi.org/simple" }\n',
        encoding="utf-8",
    )
    write_json(
        output / "verification.json",
        {
            "lock_sha256": {
                name: hashlib.sha256((tmp_path / name).read_bytes()).hexdigest()
                for name in ("web/package-lock.json", "api/uv.lock")
            }
        },
    )
    write_json(
        output / "npm-audit.json",
        {
            "auditReportVersion": 2,
            "vulnerabilities": {},
            "metadata": {
                "vulnerabilities": dict.fromkeys(
                    ("info", "low", "moderate", "high", "critical", "total"), 0
                )
            },
        },
    )
    for name, package, version in (
        ("web", "web-lib", "1.2.3"),
        ("api", "api-lib", "2.3.4"),
    ):
        write_json(
            output / f"{name}.cdx.json",
            {
                "bomFormat": "CycloneDX",
                "specVersion": "1.4",
                "components": [
                    {
                        "name": package,
                        "version": version,
                        "licenses": [{"license": {"id": "MIT"}}],
                    }
                ],
            },
        )
    write_json(
        output / "python-licenses.json",
        [{"name": "api-lib", "version": "2.3.4", "license_expression": "MIT"}],
    )
    return tmp_path, output


def run(snapshot: tuple[Path, Path], *args: str) -> subprocess.CompletedProcess[str]:
    root, output = snapshot
    return subprocess.run(
        [
            sys.executable,
            str(TOOL),
            "--root",
            str(root),
            "--snapshot",
            str(output),
            *args,
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def mutate(snapshot: tuple[Path, Path], name: str, change) -> None:
    path = snapshot[1] / name
    value = json.loads(path.read_text(encoding="utf-8"))
    change(value)
    write_json(path, value)


def test_clean_snapshot_exits_zero(snapshot) -> None:
    result = run(snapshot)
    assert result.returncode == 0, result.stderr
    assert "supply-check: PASS web=1 api=1" in result.stdout


@pytest.mark.parametrize("version", ["true", "1.0"])
def test_uv_version_requires_integer_even_with_current_hash(snapshot, version) -> None:
    root, _output = snapshot
    path = root / "api/uv.lock"
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            "version = 1\n", f"version = {version}\n", 1
        ),
        encoding="utf-8",
    )
    mutate(
        snapshot,
        "verification.json",
        lambda v: v["lock_sha256"].update(
            {"api/uv.lock": hashlib.sha256(path.read_bytes()).hexdigest()}
        ),
    )
    result = run(snapshot)
    assert result.returncode == 1
    assert "supply-check: FAIL" in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize(
    "case",
    [
        "npm-advisory",
        "npm-error",
        "npm-count",
        "npm-missing-counts",
        "api-advisory",
        "web-missing",
        "api-extra",
        "api-duplicate",
        "wrong-format",
        "missing-license",
        "empty-web-license",
        "missing-file",
        "malformed-json",
        "duplicate-key",
        "stale-lock",
    ],
)
def test_bad_snapshot_fails_closed_without_echo(snapshot, case: str) -> None:
    if case == "npm-advisory":
        mutate(
            snapshot,
            "npm-audit.json",
            lambda v: v.update(
                vulnerabilities={"private-sentinel": {"severity": "high"}}
            ),
        )
    elif case == "npm-error":
        mutate(
            snapshot,
            "npm-audit.json",
            lambda v: v.update(error={"message": "private-sentinel"}),
        )
    elif case == "npm-count":
        mutate(
            snapshot,
            "npm-audit.json",
            lambda v: v["metadata"]["vulnerabilities"].update(high=1),
        )
    elif case == "npm-missing-counts":
        mutate(snapshot, "npm-audit.json", lambda v: v.pop("metadata"))
    elif case == "api-advisory":
        mutate(
            snapshot,
            "api.cdx.json",
            lambda v: v.update(vulnerabilities=[{"id": "private-sentinel"}]),
        )
    elif case == "web-missing":
        mutate(snapshot, "web.cdx.json", lambda v: v.update(components=[]))
    elif case == "api-extra":
        mutate(
            snapshot,
            "api.cdx.json",
            lambda v: v["components"].append({"name": "extra", "version": "1"}),
        )
    elif case == "api-duplicate":
        mutate(
            snapshot,
            "api.cdx.json",
            lambda v: v["components"].append(v["components"][0]),
        )
    elif case == "wrong-format":
        mutate(
            snapshot, "api.cdx.json", lambda v: v.update(bomFormat="private-sentinel")
        )
    elif case == "missing-license":
        write_json(snapshot[1] / "python-licenses.json", [])
    elif case == "empty-web-license":
        mutate(
            snapshot, "web.cdx.json", lambda v: v["components"][0].update(licenses=[{}])
        )
    elif case == "missing-file":
        (snapshot[1] / "npm-audit.json").unlink()
    elif case == "malformed-json":
        (snapshot[1] / "npm-audit.json").write_text(
            "private-sentinel", encoding="utf-8"
        )
    elif case == "duplicate-key":
        (snapshot[1] / "npm-audit.json").write_text(
            '{"vulnerabilities":{"private-sentinel":1},"vulnerabilities":{}}',
            encoding="utf-8",
        )
    elif case == "stale-lock":
        with (snapshot[0] / "api/uv.lock").open("a", encoding="utf-8") as stream:
            stream.write("\n# changed\n")
    result = run(snapshot)
    assert result.returncode == 1
    assert "supply-check: FAIL" in result.stderr
    assert "private-sentinel" not in result.stdout + result.stderr


@pytest.mark.parametrize(
    "name,value",
    [
        ("npm-audit.json", []),
        (
            "api.cdx.json",
            {"bomFormat": "CycloneDX", "specVersion": "1.4", "components": None},
        ),
        (
            "python-licenses.json",
            [
                {
                    "name": "api-lib",
                    "version": "2.3.4",
                    "license_classifiers": "private-sentinel",
                }
            ],
        ),
    ],
)
def test_malformed_types_are_sanitized(snapshot, name, value) -> None:
    write_json(snapshot[1] / name, value)
    result = run(snapshot)
    assert result.returncode == 1
    assert "supply-check: FAIL" in result.stderr
    assert "Traceback" not in result.stderr
    assert "private-sentinel" not in result.stderr


@pytest.fixture
def license_policy(snapshot) -> Path:
    path = snapshot[0] / "policy.json"
    write_json(path, {"version": 1, "web": ["MIT"], "api": ["MIT"]})
    return path


def test_license_policy_clean_control(snapshot, license_policy) -> None:
    result = run(snapshot, "--license-policy", str(license_policy))
    assert result.returncode == 0, result.stderr
    assert "license-policy=PASS" in result.stdout


@pytest.mark.parametrize(
    "declaration,allowed,accepted",
    [
        ({"license": {"id": "MIT"}}, "MIT", True),
        ({"expression": "MIT OR Apache-2.0"}, "MIT OR Apache-2.0", True),
        ({"expression": "MIT OR Apache-2.0"}, "MIT", False),
        ({"expression": "MIT AND private-sentinel"}, "MIT", False),
        ({"license": {"id": "private-sentinel"}}, "MIT", False),
        ({"license": {"name": "MIT"}}, "MIT", False),
        ({"expression": "MIT", "license": {"id": "private-sentinel"}}, "MIT", False),
        ({"license": {"id": "MIT", "name": "private-sentinel"}}, "MIT", False),
    ],
)
def test_web_license_policy(snapshot, license_policy, declaration, allowed, accepted):
    write_json(license_policy, {"version": 1, "web": [allowed], "api": ["MIT"]})
    mutate(
        snapshot,
        "web.cdx.json",
        lambda v: v["components"][0].update(licenses=[declaration]),
    )
    result = run(snapshot, "--license-policy", str(license_policy))
    assert result.returncode == (0 if accepted else 1), result.stderr
    assert "private-sentinel" not in result.stdout + result.stderr
    assert "Traceback" not in result.stderr


def test_every_web_license_must_be_allowed(snapshot, license_policy):
    mutate(
        snapshot,
        "web.cdx.json",
        lambda v: v["components"][0]["licenses"].append(
            {"license": {"id": "private-sentinel"}}
        ),
    )
    result = run(snapshot, "--license-policy", str(license_policy))
    assert result.returncode == 1
    assert "private-sentinel" not in result.stderr


@pytest.mark.parametrize("expression", ["private-sentinel", None, "", 17])
def test_python_license_policy_requires_allowed_expression(
    snapshot, license_policy, expression
):
    mutate(
        snapshot,
        "python-licenses.json",
        lambda v: v[0].update(
            license_expression=expression,
            license="MIT",
            license_classifiers=["License :: OSI Approved :: MIT License"],
        ),
    )
    result = run(snapshot, "--license-policy", str(license_policy))
    assert result.returncode == 1
    assert "private-sentinel" not in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize(
    "policy",
    [
        [],
        {},
        {"version": True, "web": ["MIT"], "api": ["MIT"]},
        {"version": 1, "web": "MIT", "api": ["MIT"]},
        {"version": 1, "web": ["MIT"], "api": [None]},
        {"version": 1, "web": ["MIT"], "api": ["MIT"], "allow_unknown": True},
    ],
)
def test_invalid_license_policy_is_sanitized(snapshot, license_policy, policy):
    write_json(license_policy, policy)
    result = run(snapshot, "--license-policy", str(license_policy))
    assert result.returncode == 1
    assert "supply-check: FAIL" in result.stderr
    assert "Traceback" not in result.stderr


def test_license_policy_does_not_bypass_advisory_check(snapshot, license_policy):
    mutate(snapshot, "npm-audit.json", lambda v: v.update(vulnerabilities={"bad": {}}))
    result = run(snapshot, "--license-policy", str(license_policy))
    assert result.returncode == 1
    assert "license-policy=PASS" not in result.stdout


@pytest.mark.parametrize(
    "content",
    [
        None,
        "private-sentinel",
        '{"version":1,"web":["private-sentinel"],"web":["MIT"],"api":["MIT"]}',
        '{"version":1,"web":[],"api":["MIT"]}',
    ],
)
def test_unusable_license_policy_fails_closed(snapshot, license_policy, content):
    if content is None:
        license_policy.unlink()
    else:
        license_policy.write_text(content, encoding="utf-8")
    result = run(snapshot, "--license-policy", str(license_policy))
    assert result.returncode == 1
    assert "supply-check: FAIL" in result.stderr
    assert "private-sentinel" not in result.stdout + result.stderr
    assert "Traceback" not in result.stderr


def test_unsupported_python_source_fails_even_with_current_hash(snapshot) -> None:
    root, _output = snapshot
    path = root / "api/uv.lock"
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            'registry = "https://pypi.org/simple"',
            'git = "https://private-sentinel/repo"',
        ),
        encoding="utf-8",
    )
    mutate(
        snapshot,
        "verification.json",
        lambda v: v["lock_sha256"].update(
            {"api/uv.lock": hashlib.sha256(path.read_bytes()).hexdigest()}
        ),
    )
    result = run(snapshot)
    assert result.returncode == 1
    assert "supply-check: FAIL" in result.stderr
    assert "private-sentinel" not in result.stderr
