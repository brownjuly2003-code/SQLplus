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


def add_component(snapshot, ecosystem: str, name: str, license_value) -> None:
    """Lock one more component in both inventories and refresh the lock hash."""
    root, _output = snapshot
    if ecosystem == "web":
        lock_name = "web/package-lock.json"
        lock = json.loads((root / lock_name).read_text(encoding="utf-8"))
        lock["packages"][f"node_modules/{name}"] = {"version": "1.0.0"}
        write_json(root / lock_name, lock)
        mutate(
            snapshot,
            "web.cdx.json",
            lambda v: v["components"].append(
                {"name": name, "version": "1.0.0", "licenses": [license_value]}
            ),
        )
    else:
        lock_name = "api/uv.lock"
        with (root / lock_name).open("a", encoding="utf-8") as stream:
            stream.write(
                f'[[package]]\nname = "{name}"\nversion = "1.0.0"\n'
                'source = { registry = "https://pypi.org/simple" }\n'
            )
        mutate(
            snapshot,
            "api.cdx.json",
            lambda v: v["components"].append(
                {
                    "name": name,
                    "version": "1.0.0",
                    "licenses": [{"license": {"id": "MIT"}}],
                }
            ),
        )
        mutate(
            snapshot,
            "python-licenses.json",
            lambda v: v.append(
                {"name": name, "version": "1.0.0", "license_expression": license_value}
            ),
        )
    digest = hashlib.sha256((root / lock_name).read_bytes()).hexdigest()
    mutate(
        snapshot,
        "verification.json",
        lambda v: v["lock_sha256"].update({lock_name: digest}),
    )


def web_license(snapshot, *declarations: dict) -> None:
    mutate(
        snapshot,
        "web.cdx.json",
        lambda v: v["components"][0].update(licenses=list(declarations)),
    )


def api_license(snapshot, expression) -> None:
    mutate(
        snapshot,
        "python-licenses.json",
        lambda v: v[0].update(
            license_expression=expression,
            license="MIT",
            license_classifiers=["License :: OSI Approved :: MIT License"],
        ),
    )


def policy_v2(**changes) -> dict:
    policy = {
        "version": 2,
        "web": ["MIT"],
        "api": ["MIT"],
        "packages": [],
        "reviewed": [],
    }
    policy.update(changes)
    return policy


def package(ecosystem: str, name: str, expression: str) -> dict:
    return {
        "ecosystem": ecosystem,
        "name": name,
        "expression": expression,
        "reason": "copyleft reviewed for this package",
    }


def reviewed(name: str, version: str, expression: str) -> dict:
    return {
        "name": name,
        "version": version,
        "expression": expression,
        "reason": "LICENSE file of the distribution",
    }


MPL = {"license": {"id": "MPL-2.0"}}


def check_policy(snapshot, license_policy, policy) -> int:
    write_json(license_policy, policy)
    result = run(snapshot, "--license-policy", str(license_policy))
    assert "Traceback" not in result.stderr
    assert "private-sentinel" not in result.stdout + result.stderr
    if result.returncode == 0:
        assert "license-policy=PASS" in result.stdout
    else:
        assert "supply-check: FAIL" in result.stderr
        assert "license-policy=PASS" not in result.stdout
    return result.returncode


def test_policy_v2_clean_control(snapshot, license_policy) -> None:
    assert check_policy(snapshot, license_policy, policy_v2()) == 0


@pytest.mark.parametrize("ecosystem", ["web", "api"])
def test_package_entry_admits_only_named_component(snapshot, license_policy, ecosystem):
    if ecosystem == "web":
        web_license(snapshot, MPL)
        entry = package("web", "web-lib", "MPL-2.0")
    else:
        api_license(snapshot, "GPL-3.0-or-later")
        entry = package("api", "api-lib", "GPL-3.0-or-later")
    assert check_policy(snapshot, license_policy, policy_v2()) == 1
    assert check_policy(snapshot, license_policy, policy_v2(packages=[entry])) == 0


@pytest.mark.parametrize("admit_other", [True, False])
def test_package_entry_is_scoped_to_name(snapshot, license_policy, admit_other):
    web_license(snapshot, MPL)
    add_component(snapshot, "web", "other-lib", MPL)
    entries = [package("web", "web-lib", "MPL-2.0")]
    if admit_other:
        entries.append(package("web", "other-lib", "MPL-2.0"))
    expected = 0 if admit_other else 1
    assert (
        check_policy(snapshot, license_policy, policy_v2(packages=entries)) == expected
    )


@pytest.mark.parametrize("admit_api", [True, False])
def test_package_entry_is_scoped_to_ecosystem(snapshot, license_policy, admit_api):
    web_license(snapshot, MPL)
    add_component(snapshot, "api", "web-lib", "MPL-2.0")
    entries = [package("web", "web-lib", "MPL-2.0")]
    if admit_api:
        entries.append(package("api", "web-lib", "MPL-2.0"))
    expected = 0 if admit_api else 1
    assert (
        check_policy(snapshot, license_policy, policy_v2(packages=entries)) == expected
    )


def test_package_entry_is_scoped_to_expression(snapshot, license_policy):
    web_license(snapshot, MPL, {"license": {"id": "private-sentinel"}})
    policy = policy_v2(packages=[package("web", "web-lib", "MPL-2.0")])
    assert check_policy(snapshot, license_policy, policy) == 1


@pytest.mark.parametrize(
    "entry",
    [
        package("web", "missing-lib", "MPL-2.0"),
        package("web", "web-lib", "MPL-2.0"),
        package("web", "web-lib", "MIT"),
        package("api", "web-lib", "MIT"),
    ],
    ids=["unknown-name", "other-expression", "globally-allowed", "other-ecosystem"],
)
def test_unused_package_entry_fails(snapshot, license_policy, entry):
    assert check_policy(snapshot, license_policy, policy_v2(packages=[entry])) == 1


def test_reviewed_entry_supplies_missing_python_expression(snapshot, license_policy):
    api_license(snapshot, None)
    assert check_policy(snapshot, license_policy, policy_v2()) == 1
    policy = policy_v2(reviewed=[reviewed("api-lib", "2.3.4", "MIT")])
    assert check_policy(snapshot, license_policy, policy) == 0


def test_reviewed_copyleft_still_needs_package_entry(snapshot, license_policy):
    api_license(snapshot, None)
    policy = policy_v2(reviewed=[reviewed("api-lib", "2.3.4", "LGPL-3.0-only")])
    assert check_policy(snapshot, license_policy, policy) == 1
    policy["packages"] = [package("api", "api-lib", "LGPL-3.0-only")]
    assert check_policy(snapshot, license_policy, policy) == 0


@pytest.mark.parametrize(
    "upstream,entry",
    [
        (None, reviewed("api-lib", "2.3.5", "MIT")),
        (None, reviewed("other-lib", "2.3.4", "MIT")),
        (None, reviewed("api-lib", "2.3.4", "private-sentinel")),
        ("private-sentinel", reviewed("api-lib", "2.3.4", "MIT")),
        ("MIT", reviewed("api-lib", "2.3.4", "MIT")),
        ("", reviewed("api-lib", "2.3.4", "MIT")),
    ],
    ids=[
        "other-version",
        "other-name",
        "not-allowed",
        "overrides-metadata",
        "redundant",
        "empty-metadata",
    ],
)
def test_reviewed_entry_never_widens_policy(snapshot, license_policy, upstream, entry):
    api_license(snapshot, upstream)
    assert check_policy(snapshot, license_policy, policy_v2(reviewed=[entry])) == 1


def without(entry: dict, key: str) -> dict:
    return {name: value for name, value in entry.items() if name != key}


V2_BASE = policy_v2(
    packages=[package("web", "web-lib", "MPL-2.0")],
    reviewed=[reviewed("api-lib", "2.3.4", "MIT")],
)
V2_PACKAGE = V2_BASE["packages"][0]
V2_REVIEWED = V2_BASE["reviewed"][0]


@pytest.mark.parametrize(
    "policy",
    [
        without(V2_BASE, "packages"),
        without(V2_BASE, "reviewed"),
        {**V2_BASE, "allow_unknown": True},
        {**V2_BASE, "version": 1},
        {**V2_BASE, "version": 3},
        {**V2_BASE, "version": "2"},
        {**V2_BASE, "web": ["MIT", None]},
        {**V2_BASE, "packages": {"web-lib": "MPL-2.0"}},
        {**V2_BASE, "packages": [["web", "web-lib", "MPL-2.0", "reason"]]},
        {**V2_BASE, "packages": [without(V2_PACKAGE, "reason")]},
        {**V2_BASE, "packages": [{**V2_PACKAGE, "reason": "  "}]},
        {**V2_BASE, "packages": [{**V2_PACKAGE, "scope": "private-sentinel"}]},
        {**V2_BASE, "packages": [{**V2_PACKAGE, "ecosystem": "private-sentinel"}]},
        {**V2_BASE, "packages": [{**V2_PACKAGE, "name": ""}]},
        {**V2_BASE, "packages": [{**V2_PACKAGE, "expression": 17}]},
        {**V2_BASE, "packages": [V2_PACKAGE, {**V2_PACKAGE, "reason": "again"}]},
        {**V2_BASE, "reviewed": "api-lib"},
        {**V2_BASE, "reviewed": [without(V2_REVIEWED, "version")]},
        {**V2_BASE, "reviewed": [{**V2_REVIEWED, "version": 2}]},
        {**V2_BASE, "reviewed": [{**V2_REVIEWED, "reason": ""}]},
        {**V2_BASE, "reviewed": [{**V2_REVIEWED, "ecosystem": "api"}]},
        {**V2_BASE, "reviewed": [V2_REVIEWED, {**V2_REVIEWED, "reason": "again"}]},
    ],
)
def test_invalid_v2_policy_fails_closed(snapshot, license_policy, policy):
    web_license(snapshot, MPL)
    api_license(snapshot, None)
    assert check_policy(snapshot, license_policy, V2_BASE) == 0
    assert check_policy(snapshot, license_policy, policy) == 1


@pytest.mark.parametrize("key", ["packages", "reviewed"])
def test_v2_entries_are_lists_even_when_empty(snapshot, license_policy, key):
    assert check_policy(snapshot, license_policy, policy_v2(**{key: {}})) == 1
