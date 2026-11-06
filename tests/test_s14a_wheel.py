"""S14a3c: what `uv build --directory api` puts into the wheel and the sdist,
and that the install of S14a4 (`uv sync --frozen --no-dev --no-editable`)
finds the migrations through api/alembic.ini.

System Python, no sqlplus: the archives are read as files. Needs uv and git;
without them the module is skipped.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tarfile
import tomllib
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
API = ROOT / "api"
UV = shutil.which("uv")
GIT = shutil.which("git")
NOTICES = "THIRD-PARTY-NOTICES.txt"
CONSTRAINTS = "build-constraints.txt"
DELIVERY = ROOT / ".github" / "workflows" / "delivery.yml"
HASH = r"--hash=sha256:[0-9a-f]{64}"
# What the wheel, the sdist and web/dist copy byte for byte. Without eol=lf a
# Windows checkout (core.autocrlf) gives these files CRLF, and a build there
# differs from a build of the same commit on Linux.
COPIED = (
    "api/src/sqlplus",
    "api/pyproject.toml",
    "api/uv.lock",
    f"api/{NOTICES}",
    "." + "gitignore",
    "web/index.html",
    "web/public",
)

pytestmark = pytest.mark.skipif(UV is None or GIT is None, reason="needs uv and git")


def tracked(prefix: str) -> set[str]:
    out = subprocess.run(
        [GIT, "ls-files", "-z", "--", prefix],
        cwd=ROOT,
        check=True,
        capture_output=True,
    ).stdout
    return {path for path in out.decode("utf-8").split("\0") if path}


def project() -> tuple[str, str]:
    with (API / "pyproject.toml").open("rb") as stream:
        meta = tomllib.load(stream)["project"]
    return meta["name"], meta["version"]


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    out = tmp_path_factory.mktemp("dist")
    subprocess.run(
        [UV, "build", "--directory", str(API), "--out-dir", str(out), "--quiet"]
        + ["--build-constraints", str(API / CONSTRAINTS), "--require-hashes"],
        check=True,
        capture_output=True,
        timeout=600,
    )
    wheels, sdists = sorted(out.glob("*.whl")), sorted(out.glob("*.tar.gz"))
    assert len(wheels) == 1 and len(sdists) == 1
    return wheels[0], sdists[0]


def package_files() -> set[str]:
    files = {path.removeprefix("api/src/") for path in tracked("api/src/sqlplus")}
    migrations = {f for f in files if f.startswith("sqlplus/alembic/versions/")}
    assert {"sqlplus/alembic/env.py", "sqlplus/alembic/script.py.mako"} <= files
    assert any(f.endswith(".py") and "__init__" not in f for f in migrations)
    return files


def test_every_file_the_archives_copy_is_lf_in_every_checkout() -> None:
    out = subprocess.run(
        [GIT, "ls-files", "--eol", "-z", "--", *COPIED],
        cwd=ROOT,
        check=True,
        capture_output=True,
    ).stdout.decode("utf-8")
    entries = [entry.split("\t", 1) for entry in out.split("\0") if entry]
    paths = {path for _info, path in entries}
    assert {"api/pyproject.toml", "web/index.html", f"web/public/{NOTICES}"} <= paths
    for info, path in entries:
        index, worktree, attributes = info.split(None, 2)
        if index == "i/-text":
            continue  # binary: git never converts it
        assert index in ("i/lf", "i/none"), path
        assert "eol=lf" in attributes.split(), path
        # A copy checked out CRLF before the rule existed stays CRLF, and
        # `git status` calls it clean while the archives take its bytes.
        assert worktree in ("w/lf", "w/none"), (
            f"{path} is {worktree} here: delete it and check it out again"
        )


def test_the_build_dependencies_are_pinned_with_hashes() -> None:
    with (API / "pyproject.toml").open("rb") as stream:
        requires = tomllib.load(stream)["build-system"]["requires"]
    lines = (API / CONSTRAINTS).read_text(encoding="utf-8").splitlines()
    pins: dict[str, list[str]] = {}
    current = None
    for line in lines:
        text = line.split("#", 1)[0].strip().removesuffix("\\").strip()
        if not text:
            continue
        if line.startswith((" ", "\t")):
            assert current is not None and re.fullmatch(HASH, text), line
            pins[current].append(text)
        else:
            assert re.fullmatch(r"[a-z0-9-]+==[0-9][0-9a-z.]*", text), line
            current = text
            pins[current] = []
    assert pins and all(pins.values()), "every pin needs a hash"
    # The backend itself is pinned by [build-system]; the file pins it to the
    # same version and pins all it needs.
    assert len(requires) == 1 and requires[0] in pins
    assert {pin.split("==")[0] for pin in pins} >= {"hatchling", "packaging"}
    # Every build of the release uses it, in hash mode.
    builds = [
        line
        for line in DELIVERY.read_text(encoding="utf-8").splitlines()
        if "uv build" in line
    ]
    assert len(builds) == 2
    for line in builds:
        assert f"--build-constraints {CONSTRAINTS} --require-hashes" in line, line


def test_the_wheel_holds_the_package_its_migrations_and_the_notices(
    built: tuple[Path, Path],
) -> None:
    name, version = project()
    info = f"{name}-{version}.dist-info"
    with zipfile.ZipFile(built[0]) as wheel:
        members = set(wheel.namelist())
        notices = wheel.read(f"{info}/licenses/{NOTICES}")
    expected = package_files() | {
        f"{info}/{item}" for item in ("METADATA", "WHEEL", "entry_points.txt", "RECORD")
    }
    expected.add(f"{info}/licenses/{NOTICES}")
    assert sorted(members - expected) == [] and sorted(expected - members) == []
    assert notices == (API / NOTICES).read_bytes()


def test_the_sdist_holds_only_what_the_wheel_is_built_from(
    built: tuple[Path, Path],
) -> None:
    name, version = project()
    prefix = f"{name}-{version}/"
    with tarfile.open(built[1]) as sdist:
        members = {m.name for m in sdist.getmembers() if m.isfile()}
        notices = sdist.extractfile(prefix + NOTICES).read()
    # Hatchling always adds pyproject.toml, PKG-INFO, the licence files and
    # the VCS ignore file it finds; no tests, env data, .myflow or secrets.
    expected = {
        prefix + item
        for item in ("PKG-INFO", "pyproject.toml", "." + "gitignore", "uv.lock")
    }
    expected.add(prefix + NOTICES)
    expected |= {prefix + "src/" + item for item in package_files()}
    assert sorted(members - expected) == [] and sorted(expected - members) == []
    assert notices == (API / NOTICES).read_bytes()


def test_a_non_editable_install_finds_the_migrations_through_alembic_ini(
    tmp_path: Path,
) -> None:
    venv = tmp_path / "venv"
    env = {key: value for key, value in os.environ.items() if key != "VIRTUAL_ENV"}
    env["UV_PROJECT_ENVIRONMENT"] = str(venv)
    subprocess.run(
        [UV, "sync", "--directory", str(API), "--frozen", "--no-dev", "--no-editable"],
        env=env,
        check=True,
        capture_output=True,
        timeout=900,
    )
    scripts = venv / ("Scripts" if os.name == "nt" else "bin")
    result = subprocess.run(
        [str(scripts / "alembic"), "-c", str(API / "alembic.ini"), "heads", "-v"],
        cwd=tmp_path,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    paths = [
        Path(line.removeprefix("Path: ").strip())
        for line in result.stdout.splitlines()
        if line.startswith("Path: ")
    ]
    assert len(paths) == 1 and "(head)" in result.stdout
    # The installed package, not api/src of the checkout next to the ini.
    assert paths[0].resolve().is_relative_to(venv.resolve())
    assert paths[0].parent.name == "versions"
