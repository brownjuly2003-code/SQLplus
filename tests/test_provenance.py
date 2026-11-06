"""S14a3c: tools/provenance.py records a release build and blocks drift."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "tools" / "provenance.py"
GIT = shutil.which("git")
pytestmark = pytest.mark.skipif(GIT is None, reason="needs git")
WHEEL = "sqlplus-0.1.0-py3-none-any.whl"
SDIST = "sqlplus-0.1.0.tar.gz"
PYPROJECT = """\
[project]
requires-python = ">=3.13,<3.14"

[build-system]
requires = ["hatchling==1.33.0"]
"""


def write(path: Path, data: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        data = data.encode("utf-8")
    path.write_bytes(data)


def fake_tool(bin_dir: Path, name: str, output: str) -> None:
    if os.name == "nt":
        write(bin_dir / f"{name}.cmd", f"@echo {output}\r\n")
    else:
        write(bin_dir / name, f"#!/bin/sh\necho '{output}'\n")
        (bin_dir / name).chmod(0o755)


def make_wheel(path: Path, generator: str) -> None:
    path.unlink(missing_ok=True)
    with zipfile.ZipFile(path, "w") as wheel:
        wheel.writestr(
            "sqlplus-0.1.0.dist-info/WHEEL",
            f"Wheel-Version: 1.0\nGenerator: {generator}\n",
        )


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        [GIT, "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def build(tmp_path: Path) -> dict:
    repo = tmp_path / "repo"
    write(repo / "api/pyproject.toml", PYPROJECT)
    write(repo / "web/package.json", json.dumps({"engines": {"node": ">=24.21.0 <25"}}))
    write(repo / "api/uv.lock", "version = 1\n")
    write(repo / "web/package-lock.json", "{}\n")
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "release")
    dist = tmp_path / "dist"
    dist.mkdir()
    make_wheel(dist / WHEEL, "hatchling 1.33.0")
    write(dist / SDIST, b"sdist bytes")
    write(dist / ".gitignore", "*\n")
    web = tmp_path / "web"
    write(web / "index.html", "<!doctype html>")
    write(web / "assets/index-AbC123.js", "console.log(1)")
    tools = tmp_path / "bin"
    fake_tool(tools, "node", "v24.21.0")
    fake_tool(tools, "npm", "11.19.0")
    fake_tool(tools, "uv", "uv 0.8.23 (fake 2025-10-04)")
    env = dict(os.environ, PATH=str(tools) + os.pathsep + os.environ["PATH"])
    return {"repo": repo, "dist": dist, "web": web, "tools": tools, "env": env}


def call(build: dict, command: str, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOL), "--root", str(build["repo"]), command]
        + ["--manifest", str(build["repo"].parent / "manifest.json")]
        + ["--dist", str(build["dist"]), "--web-dist", str(build["web"]), *extra],
        env=build["env"],
        capture_output=True,
        text=True,
        timeout=120,
    )


def manifest(build: dict) -> dict:
    return json.loads((build["repo"].parent / "manifest.json").read_text("utf-8"))


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_record_names_source_toolchain_locks_and_every_file(build: dict) -> None:
    recorded = call(build, "record")
    assert recorded.returncode == 0, recorded.stderr
    data = manifest(build)
    assert data["source"] == {
        "commit": git(build["repo"], "rev-parse", "HEAD"),
        "clean": True,
        "changed": [],
    }
    assert data["toolchain"] == {
        "python": platform.python_version(),
        "uv": "0.8.23",
        "node": "24.21.0",
        "npm": "11.19.0",
        "build_backend": "hatchling 1.33.0",
        "platform": f"{sys.platform}-{platform.machine()}",
    }
    repo = build["repo"]
    assert data["locks"] == {
        "api/uv.lock": digest(repo / "api/uv.lock"),
        "web/package-lock.json": digest(repo / "web/package-lock.json"),
    }
    assert data["api"] == {
        WHEEL: digest(build["dist"] / WHEEL),
        SDIST: digest(build["dist"] / SDIST),
    }
    assert data["web"] == {
        "assets/index-AbC123.js": digest(build["web"] / "assets/index-AbC123.js"),
        "index.html": digest(build["web"] / "index.html"),
    }
    verified = call(build, "verify")
    assert verified.returncode == 0, verified.stderr
    assert "provenance: PASS" in verified.stdout


@pytest.mark.parametrize("change", ["tracked", "untracked"])
def test_a_dirty_tree_blocks_the_release(build: dict, change: str) -> None:
    name = "api/uv.lock" if change == "tracked" else "web/stray.txt"
    write(build["repo"] / name, "changed\n")
    blocked = call(build, "record")
    assert blocked.returncode == 1
    assert "release blocked" in blocked.stderr and name in blocked.stderr
    assert not (build["repo"].parent / "manifest.json").exists()
    assert call(build, "record", "--allow-dirty").returncode == 0
    assert manifest(build)["source"]["clean"] is False
    refused = call(build, "verify")
    assert refused.returncode == 1 and "dirty tree" in refused.stderr


def test_a_toolchain_outside_the_contract_blocks_the_release(build: dict) -> None:
    fake_tool(build["tools"], "node", "v22.12.0")
    blocked = call(build, "record")
    assert blocked.returncode == 1 and "outside engines" in blocked.stderr
    fake_tool(build["tools"], "node", "v24.21.0")
    write(
        build["repo"] / "api/pyproject.toml", '[project]\nrequires-python = ">=3.99"\n'
    )
    git(build["repo"], "commit", "-q", "-am", "python 3.99")
    blocked = call(build, "record")
    assert blocked.returncode == 1 and "outside requires-python" in blocked.stderr


def test_a_build_backend_other_than_the_pinned_one_blocks_the_release(
    build: dict,
) -> None:
    make_wheel(build["dist"] / WHEEL, "hatchling 1.27.0")
    blocked = call(build, "record")
    assert blocked.returncode == 1
    assert "build backend hatchling 1.27.0 is not hatchling 1.33.0" in blocked.stderr


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("no toolchain", "the manifest names no toolchain"),
        ("no node", "the manifest: invalid toolchain"),
        ("malformed", "the manifest: invalid toolchain"),
        ("python", "the manifest: Python 3.11.9 is outside requires-python"),
        ("node", "the manifest: Node 22.12.0 is outside engines"),
        ("backend", "the manifest: build backend hatchling 1.27.0 is not"),
    ],
)
def test_verify_blocks_a_manifest_toolchain_outside_the_contract(
    build: dict, change: str, message: str
) -> None:
    assert call(build, "record").returncode == 0
    data = manifest(build)
    tools = data["toolchain"]
    if change == "no toolchain":
        del data["toolchain"]
    elif change == "no node":
        del tools["node"]
    elif change == "malformed":
        tools["node"] = "twenty-four"
    elif change == "python":
        tools["python"] = "3.11.9"
    elif change == "node":
        tools["node"] = "22.12.0"
    else:
        tools["build_backend"] = "hatchling 1.27.0"
    write(build["repo"].parent / "manifest.json", json.dumps(data))
    refused = call(build, "verify")
    assert refused.returncode == 1
    assert "release blocked" in refused.stderr and message in refused.stderr


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("node", "this build: Node 22.12.0 is outside engines"),
        ("backend", "this build: build backend hatchling 1.27.0 is not"),
    ],
)
def test_verify_blocks_a_second_build_outside_the_contract(
    build: dict, change: str, message: str
) -> None:
    assert call(build, "record").returncode == 0
    if change == "node":
        fake_tool(build["tools"], "node", "v22.12.0")
    else:
        make_wheel(build["dist"] / WHEEL, "hatchling 1.27.0")
    refused = call(build, "verify")
    assert refused.returncode == 1 and message in refused.stderr


def test_verify_takes_another_uv_or_npm_the_contract_does_not_pin(
    build: dict,
) -> None:
    assert call(build, "record").returncode == 0
    fake_tool(build["tools"], "npm", "11.20.0")
    fake_tool(build["tools"], "uv", "uv 0.9.0 (fake 2026-01-01)")
    verified = call(build, "verify")
    assert verified.returncode == 0, verified.stderr


@pytest.mark.parametrize("change", ["second wheel", "no sdist", "no index.html"])
def test_an_incomplete_artifact_set_blocks_the_release(
    build: dict, change: str
) -> None:
    if change == "second wheel":
        shutil.copy(build["dist"] / WHEEL, build["dist"] / "other-1.0-py3-none-any.whl")
    elif change == "no sdist":
        (build["dist"] / SDIST).unlink()
    else:
        (build["web"] / "index.html").unlink()
    blocked = call(build, "record")
    assert blocked.returncode == 1 and "release blocked" in blocked.stderr


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("web file", "web/dist assets/index-AbC123.js: differs"),
        ("web missing", "web/dist assets/index-AbC123.js: missing"),
        ("web extra", "web/dist assets/extra-Zz9.js: extra"),
        ("sdist", f"api {SDIST}: differs"),
        ("commit", "another commit"),
    ],
)
def test_verify_blocks_any_other_build(build: dict, change: str, message: str) -> None:
    assert call(build, "record").returncode == 0
    if change == "web file":
        write(build["web"] / "assets/index-AbC123.js", "console.log(2)")
    elif change == "web missing":
        (build["web"] / "assets/index-AbC123.js").unlink()
    elif change == "web extra":
        write(build["web"] / "assets/extra-Zz9.js", "")
    elif change == "sdist":
        write(build["dist"] / SDIST, b"other sdist bytes")
    else:
        git(build["repo"], "commit", "-q", "--allow-empty", "-m", "next")
    refused = call(build, "verify")
    assert refused.returncode == 1 and message in refused.stderr
