"""Provenance of a release build (Python 3.11+; standard library only).

``record`` writes a manifest of one build: the source commit and whether the
tree was clean, the toolchain (this Python, uv, Node, npm and the build
backend the wheel names), the SHA-256 of api/uv.lock and web/package-lock.json,
of the wheel and the sdist, and of every file in web/dist. ``verify``
recomputes the same from the checkout and a set of artifacts and compares.

Release blocked = exit 1. ``record`` refuses a dirty tree (a changed, staged
or untracked file that is not ignored), a toolchain outside the contract
(Python per requires-python of api/pyproject.toml, Node per engines of
web/package.json, the build backend per a ``==`` pin of [build-system]
requires), and an artifact directory without exactly one wheel and one sdist.
``verify`` refuses a manifest of a dirty tree, another commit, a manifest
whose toolchain is missing, malformed or outside the contract, a dirty tree
now, a toolchain of this second build outside the contract, a changed lock,
and any artifact or web/dist file that is missing, extra or different. uv and
npm are recorded, not compared: the contract does not pin them.
``--allow-dirty`` records a manifest that is marked dirty, for trying the
tool; it never verifies.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

LOCKS = ("api/uv.lock", "web/package-lock.json")
FORMAT = 1
COMPARATOR = re.compile(r"(>=|<=|==|>|<|=)?\s*v?(\d+(?:\.\d+)*)")
TOOLS = ("python", "uv", "node", "npm", "build_backend", "platform")
VERSION = re.compile(r"\d+(?:\.\d+)*")


class Blocked(Exception):
    pass


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise Blocked(reason)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def run(root: Path, *command: str) -> str:
    executable = shutil.which(command[0])
    require(executable is not None, f"{command[0]} is not on PATH")
    result = subprocess.run(
        [executable, *command[1:]], cwd=root, capture_output=True, timeout=120
    )
    require(result.returncode == 0, f"{' '.join(command)} failed")
    # Not stripped: a porcelain status line starts with a space.
    return result.stdout.decode("utf-8", "replace")


def source(root: Path) -> dict:
    commit = run(root, "git", "rev-parse", "--verify", "HEAD").strip()
    require(re.fullmatch(r"[0-9a-f]{40,64}", commit) is not None, "no commit")
    status = run(root, "git", "status", "--porcelain=v1", "--untracked-files=all")
    changed = [line[3:] for line in status.splitlines() if line.strip()]
    return {"commit": commit, "clean": not changed, "changed": changed[:20]}


def version_tuple(text: str) -> tuple[int, ...]:
    parts = tuple(int(part) for part in text.split("."))
    return parts + (0,) * (4 - len(parts))


def satisfies(version: str, spec: str, separator: str) -> bool:
    """``>=24.21.0 <25`` (npm, space) or ``>=3.13,<3.14`` (PEP 440, comma)."""
    have = version_tuple(version)
    checks = {
        ">=": lambda a, b: a >= b,
        "<=": lambda a, b: a <= b,
        ">": lambda a, b: a > b,
        "<": lambda a, b: a < b,
        "==": lambda a, b: a == b,
        "=": lambda a, b: a == b,
        None: lambda a, b: a == b,
    }
    terms = [term.strip() for term in spec.split(separator) if term.strip()]
    require(bool(terms), f"empty version range {spec!r}")
    for term in terms:
        match = COMPARATOR.fullmatch(term)
        require(match is not None, f"unsupported version range {spec!r}")
        if not checks[match.group(1)](have, version_tuple(match.group(2))):
            return False
    return True


def backend(wheel: Path) -> str:
    with zipfile.ZipFile(wheel) as archive:
        names = [n for n in archive.namelist() if n.endswith(".dist-info/WHEEL")]
        require(len(names) == 1, "the wheel has no WHEEL file")
        text = archive.read(names[0]).decode("utf-8")
    generators = re.findall(r"^Generator: (.+)$", text, re.M)
    require(len(generators) == 1, "the wheel names no build backend")
    return generators[0].strip()


def contract(root: Path) -> dict:
    with (root / "api/pyproject.toml").open("rb") as stream:
        pyproject = tomllib.load(stream)
    package = json.loads((root / "web/package.json").read_text(encoding="utf-8"))
    pins = [
        requirement.replace(" ", "").split("==")
        for requirement in pyproject.get("build-system", {}).get("requires", [])
        if "==" in requirement
    ]
    return {
        "python": pyproject["project"]["requires-python"],
        "node": package["engines"]["node"],
        # A wheel says `Generator: hatchling 1.33.0`.
        "backends": {f"{name} {version}" for name, version in pins},
    }


def check_toolchain(tools: object, terms: dict, whose: str) -> None:
    require(
        isinstance(tools, dict)
        and sorted(tools) == sorted(TOOLS)
        and all(isinstance(tools[key], str) and tools[key] for key in TOOLS)
        and all(VERSION.fullmatch(tools[key]) for key in ("python", "node")),
        f"{whose}: invalid toolchain",
    )
    require(
        satisfies(tools["python"], terms["python"], ","),
        f"{whose}: Python {tools['python']} is outside requires-python"
        f" {terms['python']}",
    )
    require(
        satisfies(tools["node"], terms["node"], " "),
        f"{whose}: Node {tools['node']} is outside engines {terms['node']}",
    )
    require(
        not terms["backends"] or tools["build_backend"] in terms["backends"],
        f"{whose}: build backend {tools['build_backend']} is not"
        f" {' or '.join(sorted(terms['backends']))} of [build-system]",
    )


def toolchain(root: Path, wheel: Path) -> dict:
    tools = {
        "python": platform.python_version(),
        "uv": run(root, "uv", "--version").split()[1],
        "node": run(root, "node", "--version").strip().removeprefix("v"),
        "npm": run(root, "npm", "--version").strip(),
        "build_backend": backend(wheel),
        "platform": f"{sys.platform}-{platform.machine()}",
    }
    check_toolchain(tools, contract(root), "this build")
    return tools


def built_wheel(dist: Path) -> Path:
    return next(path for name, path in artifacts(dist).items() if name.endswith(".whl"))


def artifacts(dist: Path) -> dict[str, Path]:
    wheels, sdists = sorted(dist.glob("*.whl")), sorted(dist.glob("*.tar.gz"))
    require(
        len(wheels) == 1 and len(sdists) == 1,
        f"{dist} must hold exactly one wheel and one sdist",
    )
    return {path.name: path for path in (*wheels, *sdists)}


def web_files(web_dist: Path) -> dict[str, str]:
    require((web_dist / "index.html").is_file(), f"{web_dist} has no index.html")
    return {
        path.relative_to(web_dist).as_posix(): sha256(path)
        for path in sorted(web_dist.rglob("*"))
        if path.is_file()
    }


def measure(root: Path, dist: Path, web_dist: Path) -> dict:
    found = artifacts(dist)
    return {
        "locks": {name: sha256(root / name) for name in LOCKS},
        "api": {name: sha256(path) for name, path in found.items()},
        "web": web_files(web_dist),
    }


def record(root: Path, dist: Path, web_dist: Path, allow_dirty: bool) -> dict:
    tree = source(root)
    require(
        tree["clean"] or allow_dirty,
        "the tree has changed or untracked files: " + ", ".join(tree["changed"]),
    )
    manifest = {
        "format": FORMAT,
        "source": tree,
        "toolchain": toolchain(root, built_wheel(dist)),
    }
    manifest.update(measure(root, dist, web_dist))
    return manifest


def differences(expected: dict, actual: dict, label: str) -> list[str]:
    found = []
    for name in sorted(set(expected) | set(actual)):
        if name not in actual:
            found.append(f"{label} {name}: missing")
        elif name not in expected:
            found.append(f"{label} {name}: extra")
        elif expected[name] != actual[name]:
            found.append(f"{label} {name}: differs")
    return found


def verify(root: Path, manifest: dict, dist: Path, web_dist: Path) -> list[str]:
    require(manifest.get("format") == FORMAT, "unsupported manifest")
    require(manifest["source"]["clean"] is True, "the manifest is of a dirty tree")
    tree = source(root)
    require(
        tree["commit"] == manifest["source"]["commit"],
        "the checkout is another commit than the manifest",
    )
    require(
        tree["clean"],
        "the tree has changed or untracked files: " + ", ".join(tree["changed"]),
    )
    require("toolchain" in manifest, "the manifest names no toolchain")
    check_toolchain(manifest["toolchain"], contract(root), "the manifest")
    toolchain(root, built_wheel(dist))
    actual = measure(root, dist, web_dist)
    found = []
    for key, label in (("locks", "lock"), ("api", "api"), ("web", "web/dist")):
        found += differences(manifest[key], actual[key], label)
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("record", "verify"):
        command = commands.add_parser(name)
        command.add_argument("--manifest", type=Path, required=True)
        command.add_argument("--dist", type=Path, required=True, help="wheel + sdist")
        command.add_argument("--web-dist", type=Path, required=True)
        if name == "record":
            command.add_argument("--allow-dirty", action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    try:
        if args.command == "record":
            manifest = record(root, args.dist, args.web_dist, args.allow_dirty)
            text = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
            args.manifest.parent.mkdir(parents=True, exist_ok=True)
            with args.manifest.open("w", encoding="utf-8", newline="\n") as stream:
                stream.write(text)
            state = "clean" if manifest["source"]["clean"] else "DIRTY, not a release"
            print(
                f"provenance: RECORDED {manifest['source']['commit'][:12]} {state}"
                f" api={len(manifest['api'])} web={len(manifest['web'])}"
            )
            return 0
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        found = verify(root, manifest, args.dist, args.web_dist)
    except (Blocked, OSError, KeyError, TypeError, ValueError) as error:
        print(f"provenance: FAIL release blocked: {error}", file=sys.stderr)
        return 1
    if found:
        for line in found[:40]:
            print(f"  {line}", file=sys.stderr)
        print(
            f"provenance: FAIL release blocked: {len(found)} differences",
            file=sys.stderr,
        )
        return 1
    print(
        f"provenance: PASS {manifest['source']['commit'][:12]}"
        f" api={len(manifest['api'])} web={len(manifest['web'])}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
