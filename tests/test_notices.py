"""S14a3c: tools/notices.py, the third-party notices of the delivery."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "notices.py"
WEB_NOTICES = "web/public/THIRD-PARTY-NOTICES.txt"
API_NOTICES = "api/THIRD-PARTY-NOTICES.txt"

WEB_PACKAGES = {
    "node_modules/lib-a": "1.0.0",
    "node_modules/@s/lib-b": "2.0.0",
    "node_modules/shaken": "3.0.0",
    "node_modules/styled": "4.0.0",
    "node_modules/fonts": "5.0.0",
    "node_modules/tw": "6.0.0",
    "node_modules/bundler": "7.0.0",
    "node_modules/lib-a/node_modules/nested": "8.0.0",
    "node_modules/ag-grid-community": "9.0.0",
    "node_modules/commented": "10.0.0",
}
MODULES = [
    ["\0bundler/runtime.js", 10],
    ["index.html", 0],
    ["node_modules/@s/lib-b/index.js", 5],
    ["node_modules/lib-a/index.js", 7],
    ["node_modules/lib-a/node_modules/nested/x.js", 3],
    ["node_modules/shaken/index.js", 0],
    ["node_modules/styled/style.css", 0],
    ["src/main.tsx", 100],
    ["src/styles.css", 0],
]
ASSETS = [
    {"file": "assets/f-1.woff2", "sources": ["node_modules/fonts/f.woff2"]},
    {"file": "assets/q-2.woff2", "sources": ["src/assets/ag-grid-quartz.woff2"]},
    {"file": "index.html", "sources": ["index.html"]},
]

UV_LOCK = """\
version = 1
requires-python = ">=3.13"

[[package]]
name = "sqlplus"
version = "0.1.0"
source = { editable = "." }
dependencies = [
    { name = "alpha" },
    { name = "beta", extra = ["fast"] },
    { name = "winonly", marker = "sys_platform == 'win32'" },
]

[package.dev-dependencies]
dev = [{ name = "devtool" }]

[[package]]
name = "alpha"
version = "1.0"
source = { registry = "https://pypi.org/simple" }
dependencies = [{ name = "gamma" }]

[[package]]
name = "beta"
version = "2.0"
source = { registry = "https://pypi.org/simple" }

[package.optional-dependencies]
fast = [{ name = "beta-speedups", marker = "implementation_name != 'pypy'" }]

[[package]]
name = "beta-speedups"
version = "2.0"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "gamma"
version = "3.0"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "winonly"
version = "4.0"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "devtool"
version = "5.0"
source = { registry = "https://pypi.org/simple" }
"""
PY_LICENSES = {
    "alpha": "MIT",
    "beta": None,
    "beta-speedups": "BSD-3-Clause",
    "gamma": "Apache-2.0",
    "winonly": "MIT",
    "devtool": "MIT",
}


def write(path: Path, text: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text, encoding="utf-8", newline="\n")


def dist_info(site: Path, name: str, version: str, files: dict, declared=()) -> None:
    directory = site / f"{name.replace('-', '_')}-{version}.dist-info"
    lines = ["Metadata-Version: 2.4", f"Name: {name}", f"Version: {version}"]
    lines += [f"License-File: {entry}" for entry in declared]
    write(directory / "METADATA", "\n".join(lines) + "\n\n")
    for relative, text in files.items():
        write(directory / relative, text)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    web = tmp_path / "web"
    packages = {"": {"name": "app", "version": "0.0.0"}}
    components = []
    for key, version in WEB_PACKAGES.items():
        packages[key] = {"version": version, "license": "MIT"}
        name = key.rpartition("node_modules/")[2]
        components.append(
            {"name": name, "version": version, "licenses": [{"license": {"id": "MIT"}}]}
        )
        write(web / key / "LICENSE", f"Copyright {name} \r\nPermission granted.\t\r\n")
        write(web / key / "README.md", "not a licence")
    write(web / "node_modules/styled/LICENSE", "Copyright styled\rOld line ends.\r")
    packages["node_modules/bundler"]["dev"] = True
    write(
        web / "package-lock.json",
        json.dumps({"lockfileVersion": 3, "packages": packages}),
    )
    write(
        web / "src/styles.css",
        "/* @import 'commented'; */\n@import 'tw';\n@import './local.css';\n",
    )
    snapshot = tmp_path / "docs/security/s12-supply"
    write(snapshot / "web.cdx.json", json.dumps({"components": components}))
    write(
        tmp_path / "inventory.json",
        json.dumps(
            {
                "format": 1,
                "chunks": [{"file": "a.js", "modules": MODULES}],
                "assets": ASSETS,
            }
        ),
    )
    (web / "public").mkdir()

    write(tmp_path / "api/uv.lock", UV_LOCK)
    with (tmp_path / "api/uv.lock").open("rb") as stream:
        lock = tomllib.load(stream)
    versions = {p["name"]: p["version"] for p in lock["package"]}
    write(
        snapshot / "python-licenses.json",
        json.dumps(
            [
                {"name": n, "version": versions[n], "license_expression": e}
                for n, e in PY_LICENSES.items()
            ]
        ),
    )
    write(
        tmp_path / "docs/security/s12-licenses/policy.json",
        json.dumps(
            {
                "reviewed": [
                    {"name": "beta", "version": "2.0", "expression": "BSD-2-Clause"}
                ]
            }
        ),
    )
    site = tmp_path / "site"
    dist_info(site, "alpha", "1.0", {"licenses/LICENSE": "alpha licence"}, ["LICENSE"])
    dist_info(site, "beta", "2.0", {"LICENSE.txt": "beta licence"}, ["LICENSE.txt"])
    dist_info(site, "beta-speedups", "2.0", {"COPYING": "speedups licence"})
    dist_info(site, "gamma", "3.0", {})
    dist_info(site, "winonly", "4.0", {"licenses/LICENSE": "win licence"}, ["LICENSE"])
    dist_info(site, "devtool", "5.0", {"licenses/LICENSE": "dev licence"}, ["LICENSE"])
    return tmp_path


def run(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOL), "--root", str(root), *args],
        capture_output=True,
        text=True,
        timeout=60,
    )


def web(root: Path, *extra: str) -> subprocess.CompletedProcess:
    return run(root, "web", "--inventory", str(root / "inventory.json"), *extra)


def api(root: Path, *extra: str) -> subprocess.CompletedProcess:
    return run(root, "api", "--site-packages", str(root / "site"), *extra)


def table(path: Path) -> dict[str, list[str]]:
    head = path.read_text(encoding="utf-8").split("\n" + "=" * 79 + "\n", 1)[0]
    rows = head.split("\nPackages: ", 1)[1].splitlines()[1:]
    return {row.split()[0]: row.split()[1:] for row in rows if row}


def section(path: Path, name: str) -> str:
    parts = path.read_text(encoding="utf-8").split("\n" + "=" * 79 + "\n")
    return next(part for part in parts[1:] if part.startswith(name + " "))


def test_web_lists_what_the_bundle_renders_styles_or_copies(tree: Path) -> None:
    result = web(tree)
    assert result.returncode == 0, result.stderr
    notices = tree / WEB_NOTICES
    assert set(table(notices)) == {
        "lib-a",
        "@s/lib-b",
        "nested",
        "styled",
        "fonts",
        "tw",
        "bundler",
        "ag-grid-community",
    }
    assert b"\r" not in notices.read_bytes()
    lines = notices.read_text(encoding="utf-8").split("\n")
    assert [line for line in lines if line != line.rstrip()] == []
    assert "In web/dist: assets/f-1.woff2" in section(notices, "fonts")
    assert "In web/dist: assets/q-2.woff2" in section(notices, "ag-grid-community")
    lib = section(notices, "lib-a")
    assert "LICENSE\n\nCopyright lib-a\nPermission granted." in lib
    assert "not a licence" not in lib
    assert "LICENSE\n\nCopyright styled\nOld line ends." in section(notices, "styled")


def test_web_check_fails_when_a_text_or_a_lock_version_drifts(tree: Path) -> None:
    assert web(tree).returncode == 0
    assert web(tree, "--check").returncode == 0
    licence = tree / "web/node_modules/lib-a/LICENSE"
    original = licence.read_bytes()
    write(licence, original + b"changed")
    failed = web(tree, "--check")
    assert failed.returncode == 1 and "differs from the build" in failed.stderr
    write(licence, original)
    lock_path = tree / "web/package-lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    lock["packages"]["node_modules/tw"]["version"] = "6.0.1"
    write(lock_path, json.dumps(lock))
    sbom_path = tree / "docs/security/s12-supply/web.cdx.json"
    sbom = json.loads(sbom_path.read_text(encoding="utf-8"))
    next(c for c in sbom["components"] if c["name"] == "tw")["version"] = "6.0.1"
    write(sbom_path, json.dumps(sbom))
    assert web(tree, "--check").returncode == 1


@pytest.mark.parametrize(
    "module",
    [
        ["../outside/x.js", 4],
        ["node_modules/unlocked/index.js", 4],
        ["\0mystery/helper.js", 4],
    ],
)
def test_web_refuses_a_module_it_cannot_attribute(tree: Path, module: list) -> None:
    inventory = json.loads((tree / "inventory.json").read_text(encoding="utf-8"))
    inventory["chunks"][0]["modules"].append(module)
    write(tree / "inventory.json", json.dumps(inventory))
    result = web(tree)
    assert result.returncode == 1 and "notices: FAIL" in result.stderr
    assert not (tree / WEB_NOTICES).exists()


def test_api_lists_the_runtime_closure_with_markers_and_without_dev(tree: Path) -> None:
    result = api(tree)
    assert result.returncode == 0, result.stderr
    notices = tree / API_NOTICES
    assert table(notices) == {
        "alpha": ["1.0", "MIT"],
        "beta": ["2.0", "BSD-2-Clause"],
        "beta-speedups": ["2.0", "BSD-3-Clause"],
        "gamma": ["3.0", "Apache-2.0"],
        "winonly": ["4.0", "MIT"],
    }
    assert "Installed only where: implementation_name != 'pypy'" in section(
        notices, "beta-speedups"
    )
    assert "licenses/LICENSE\n\nalpha licence" in section(notices, "alpha")
    assert "LICENSE.txt\n\nbeta licence" in section(notices, "beta")
    assert "COPYING\n\nspeedups licence" in section(notices, "beta-speedups")
    assert "ships no licence file" in section(notices, "gamma")


def test_api_keeps_only_the_text_of_a_package_its_marker_excludes(tree: Path) -> None:
    assert api(tree).returncode == 0
    written = (tree / API_NOTICES).read_bytes()
    shutil.rmtree(tree / "site/winonly-4.0.dist-info")
    kept = api(tree, "--check")
    assert kept.returncode == 0 and "kept=winonly" in kept.stdout
    assert (tree / API_NOTICES).read_bytes() == written
    shutil.rmtree(tree / "site/gamma-3.0.dist-info")
    missing = api(tree, "--check")
    assert missing.returncode == 1 and "gamma 3.0 is not installed" in missing.stderr
    (tree / API_NOTICES).unlink()
    dist_info(tree / "site", "gamma", "3.0", {})
    assert "winonly 4.0 has no text to keep" in api(tree).stderr


def test_api_check_fails_on_another_version_or_text(tree: Path) -> None:
    assert api(tree).returncode == 0
    licence = tree / "site/alpha-1.0.dist-info/licenses/LICENSE"
    write(licence, "alpha licence, edited")
    assert api(tree, "--check").returncode == 1
    write(licence, "alpha licence")
    assert api(tree, "--check").returncode == 0
    shutil.rmtree(tree / "site/alpha-1.0.dist-info")
    dist_info(tree / "site", "alpha", "1.1", {"licenses/LICENSE": "x"}, ["LICENSE"])
    result = api(tree, "--check")
    assert result.returncode == 1 and "alpha 1.1 is installed" in result.stderr


def test_locks_fail_when_a_lock_or_a_package_line_drifts(tree: Path) -> None:
    assert web(tree).returncode == 0 and api(tree).returncode == 0
    passed = run(tree, "locks")
    assert (
        passed.returncode == 0 and f"{WEB_NOTICES}=8 {API_NOTICES}=5" in passed.stdout
    )
    lock = tree / "api/uv.lock"
    original = lock.read_bytes()
    write(lock, original + b"\n# edited\n")
    assert run(tree, "locks").returncode == 1
    write(lock, original)
    notices = tree / WEB_NOTICES
    text = notices.read_text(encoding="utf-8")
    write(notices, text.replace("  tw  ", "  tx  ", 1))
    assert run(tree, "locks").returncode == 1
    write(notices, text)
    assert run(tree, "locks").returncode == 0


def test_the_committed_notices_match_the_current_locks() -> None:
    result = run(ROOT, "locks")
    assert result.returncode == 0, result.stderr


def test_an_ofl_font_ships_with_its_licence_text_next_to_it() -> None:
    # OFL-1.1 wants the licence with every copy of the font. The committed
    # notices list the web/dist files of each package; `notices.py web --check`
    # in workflow delivery.yml keeps that list equal to the build.
    text = (ROOT / WEB_NOTICES).read_text(encoding="utf-8")
    sections = text.split("\n" + "=" * 79 + "\n")[1:]
    fonts = [s for s in sections if s.split("\n", 1)[0].endswith("(OFL-1.1)")]
    assert fonts
    for section in fonts:
        line = next(x for x in section.splitlines() if x.startswith("In web/dist: "))
        files = line.removeprefix("In web/dist: ").split(", ")
        woff2 = {Path(f).parent for f in files if f.endswith(".woff2")}
        licences = {Path(f).parent for f in files if f.endswith(".txt")}
        assert woff2 and licences == woff2, section.split("\n", 1)[0]


@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv")
def test_the_api_closure_is_what_uv_export_installs() -> None:
    spec = importlib.util.spec_from_file_location("notices", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with (ROOT / "api/uv.lock").open("rb") as stream:
        closure = module.api_closure(tomllib.load(stream))
    exported = subprocess.run(
        [shutil.which("uv"), "export", "--directory", str(ROOT / "api"), "--frozen"]
        + ["--no-dev", "--no-emit-project", "--no-hashes", "--no-header"],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    ).stdout
    pins = set()
    for line in exported.splitlines():
        requirement = line.split(";", 1)[0].strip()
        if requirement and not requirement.startswith(("#", "-")):
            name, version = requirement.split("==")
            pins.add((name, version))
    assert set(closure) == pins
