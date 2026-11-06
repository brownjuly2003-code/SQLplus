"""Third-party notices of the delivery (Python 3.11+; standard library only).

``web`` lists the npm packages whose code, styles or files a production build
puts into web/dist: ``web/scripts/bundle-inventory.mjs`` runs the real Vite
config and reports the modules every chunk renders and the sources of every
asset. ``api`` lists the runtime closure of api/uv.lock without the dev group,
which ``uv sync --frozen --no-dev --no-editable`` installs. Versions come from
the lockfiles, license expressions from the supply snapshot and the license
policy, texts from the licence files the packages ship (web/node_modules, the
dist-info directories of an installed environment). A package that ships none
needs a reviewed upstream text (REVIEWED: source URL and SHA-256 of a file
under TEXTS); without one the notices are not written.

Without --check the notices file is written; with --check it is regenerated
and compared, and any difference fails. ``api`` evaluates the markers of the
lock for the Python that runs it: run it with the Python of the installation.
``locks`` needs neither a build nor an environment: both committed files name
the SHA-256 of the lock they were made from, every package line must still be
in that lock, and every reviewed text must match its SHA-256 and belong to a
listed package.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import platform
import re
import sys
import tomllib
from email.parser import BytesHeaderParser
from pathlib import Path

WEB_LOCK = "web/package-lock.json"
API_LOCK = "api/uv.lock"
WEB_NOTICES = "web/public/THIRD-PARTY-NOTICES.txt"
API_NOTICES = "api/THIRD-PARTY-NOTICES.txt"
SNAPSHOT = "docs/security/s12-supply"
POLICY = "docs/security/s12-licenses/policy.json"
REVIEWED = "docs/security/s12-licenses/notice-texts.json"
TEXTS = "docs/security/s12-licenses/texts"
API_ROOT = "sqlplus"
# Files of web/src that are copies of package files ship under that package.
VENDORED = {"src/assets/ag-grid-quartz.woff2": "ag-grid-community"}
LICENCE_FILE = re.compile(r"(?i)(licen[cs]e|copying|notice|unlicense)([.-].*)?")
CSS_COMMENT = re.compile(r"/\*.*?\*/", re.S)
CSS_IMPORT = re.compile(r"@(?:import|plugin)\s+(?:url\(\s*)?([\"'])([^\"']+)\1")
LOCK_LINE = re.compile(r"^Lock: (\S+) sha256 ([0-9a-f]{64})$", re.M)
MARKER_TOKEN = re.compile(r"\s*(\(|\)|==|!=|<=|>=|<|>|'[^']*'|\"[^\"]*\"|\w+)")
VERSION_VARIABLES = {"python_version", "python_full_version"}
RULE = "=" * 79
LINE = "-" * 79


class NoticeError(Exception):
    pass


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise NoticeError(reason)


def unique_object(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def licence_text(path: Path, owner: str) -> str:
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as error:
        raise NoticeError(f"licence file of {owner} is not UTF-8") from error
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    # Blanks at the end of a line are layout, not text; without them the
    # notices pass `git diff --check`.
    text = "\n".join(line.rstrip() for line in text.split("\n")).strip("\n")
    require(RULE not in text.split("\n"), f"licence file of {owner} has a rule line")
    return text


def reviewed_texts(root: Path) -> dict[tuple[str, str, str], list[tuple[str, str]]]:
    """(ecosystem, name, version) -> the reviewed texts of that package: a
    licence text it needs but does not ship, taken from upstream. The file
    must have the SHA-256 the review recorded."""
    data = read_json(root / REVIEWED)
    require(data.get("version") == 1, "unsupported reviewed texts")
    found: dict[tuple[str, str, str], list[tuple[str, str]]] = {}
    for item in data["texts"]:
        require(item["ecosystem"] in ("web", "api"), "invalid reviewed text")
        relative = Path(item["file"])
        require(
            not relative.is_absolute() and ".." not in relative.parts,
            f"reviewed text {item['file']} is outside {TEXTS}",
        )
        path = root / TEXTS / relative
        require(
            sha256(path) == item["sha256"],
            f"reviewed text {item['file']} does not match its SHA-256",
        )
        label = f"{item['title']}\nSource: {item['source']}"
        key = (item["ecosystem"], item["name"], item["version"])
        found.setdefault(key, []).append((label, licence_text(path, item["name"])))
    return found


def attach_reviewed(root: Path, ecosystem: str, entries: list[dict]) -> None:
    """Every package carries a licence text: its own files, a reviewed text,
    or a section kept from another platform. A reviewed text of a package
    the notices do not list is an error, as an unused policy entry is."""
    reviewed = {
        (name, version): texts
        for (kind, name, version), texts in reviewed_texts(root).items()
        if kind == ecosystem
    }
    listed = {(entry["name"], entry["version"]) for entry in entries}
    for name, version in sorted(set(reviewed) - listed):
        raise NoticeError(f"reviewed text of {name} {version} is not used")
    for entry in entries:
        if "kept" in entry:
            continue
        entry["texts"] += reviewed.get((entry["name"], entry["version"]), [])
        require(
            bool(entry["texts"]),
            f"{entry['name']} {entry['version']} ships no licence file"
            " and has no reviewed text",
        )


def package_dir(path: str) -> str:
    """``node_modules/a/node_modules/@s/b/x.js`` -> ``node_modules/a/node_modules/@s/b``."""
    head, marker, tail = path.rpartition("node_modules/")
    require(bool(marker), "module outside node_modules")
    parts = tail.split("/")
    size = 2 if parts[0].startswith("@") else 1
    require(len(parts) > size and all(parts[:size]), "invalid package path")
    return head + marker + "/".join(parts[:size])


def bare_package(specifier: str) -> str:
    parts = specifier.split("/")
    size = 2 if parts[0].startswith("@") else 1
    require(len(parts) >= size and all(parts[:size]), "invalid package specifier")
    return "node_modules/" + "/".join(parts[:size])


def css_packages(path: Path) -> list[str]:
    """Packages a source stylesheet pulls in with @import/@plugin: Tailwind
    compiles ``@import 'tailwindcss'`` itself, so no module of it shows up."""
    text = CSS_COMMENT.sub("", path.read_text(encoding="utf-8"))
    found = []
    for _quote, specifier in CSS_IMPORT.findall(text):
        if specifier.startswith((".", "/")) or ":" in specifier:
            continue
        found.append(bare_package(specifier))
    return found


def bundle_packages(web: Path, inventory: dict, lock: dict) -> dict[str, list[str]]:
    """Lock paths of the packages in the bundle -> the web/dist files they give."""
    require(inventory.get("format") == 1, "unsupported bundle inventory")
    found: dict[str, set[str]] = {}

    def add(key: str, output: str | None = None) -> None:
        require(key in lock, f"bundle uses {key}, which is not in the lock")
        files = found.setdefault(key, set())
        if output is not None:
            files.add(output)

    for chunk in inventory["chunks"]:
        for module, length in chunk["modules"]:
            require(isinstance(module, str) and type(length) is int, "invalid module")
            path = module.split("?", 1)[0]
            if module.startswith("\0"):
                # A bundler helper (\0vite/preload-helper.js, \0rolldown/runtime.js).
                if length > 0:
                    add(bare_package(module[1:]))
            elif path.startswith("node_modules/"):
                # Rendered code, or a stylesheet that went into a .css file.
                if length > 0 or path.endswith(".css"):
                    add(package_dir(path))
            elif path.startswith("src/") or path == "index.html":
                if path.endswith(".css"):
                    for key in css_packages(web / path):
                        add(key)
            else:
                raise NoticeError(f"bundle module {module!r} has no known origin")
    for asset in inventory["assets"]:
        output = asset["file"]
        for source in asset["sources"]:
            if source.startswith("node_modules/"):
                add(package_dir(source), output)
            elif source in VENDORED:
                add("node_modules/" + VENDORED[source], output)
            else:
                require(
                    source.startswith("src/") or source == "index.html",
                    f"asset source {source!r} has no known origin",
                )
    return {key: sorted(files) for key, files in found.items()}


def web_licence(component: dict) -> str:
    items = component["licenses"]
    require(len(items) == 1, f"{component['name']} has no single licence")
    item = items[0]
    expression = item.get("expression") or item.get("license", {}).get("id")
    require(isinstance(expression, str) and bool(expression), "invalid licence")
    return expression


def web_entries(root: Path, inventory: dict) -> list[dict]:
    lock = read_json(root / WEB_LOCK)
    require(lock.get("lockfileVersion") == 3, "unsupported npm lock")
    packages = lock["packages"]
    licences = {}
    for component in read_json(root / SNAPSHOT / "web.cdx.json")["components"]:
        licences[(component["name"], component["version"])] = web_licence(component)
    entries: dict[tuple[str, str], dict] = {}
    for key, files in sorted(
        bundle_packages(root / "web", inventory, packages).items()
    ):
        package = packages[key]
        require(not package.get("link"), "linked npm package in the bundle")
        name = package.get("name", key.rpartition("node_modules/")[2])
        version = package["version"]
        require((name, version) in licences, f"{name} {version} is not in the SBOM")
        # The texts come from node_modules: it must hold the version of the lock.
        have = read_json(root / "web" / key / "package.json").get("version")
        require(have == version, f"{name} {have} is installed, the lock has {version}")
        # Nested copies of one version (tslib under echarts and zrender) are
        # the same tarball: one section.
        entry = entries.setdefault(
            (name, version),
            {
                "name": name,
                "version": version,
                "licence": licences[(name, version)],
                "files": set(),
                "texts": [
                    (path.name, licence_text(path, name))
                    for path in sorted((root / "web" / key).iterdir())
                    if path.is_file() and LICENCE_FILE.fullmatch(path.name)
                ],
            },
        )
        entry["files"].update(files)
    require(bool(entries), "empty bundle inventory")
    for entry in entries.values():
        files = sorted(entry.pop("files"))
        entry["notes"] = [f"In web/dist: {', '.join(files)}"] if files else []
    result = list(entries.values())
    attach_reviewed(root, "web", result)
    return result


def api_closure(uv: dict) -> dict[tuple[str, str], list[str]]:
    """Runtime closure of the project without dev groups -> the markers of the
    edges into a package; [] when one edge has none. A marker of a parent is
    not carried to its children, so a package may be called unconditional
    although its parent is not: --check then fails instead of passing."""
    require(uv.get("version") == 1, "unsupported uv lock")
    by_name: dict[str, list[dict]] = {}
    for package in uv["package"]:
        by_name.setdefault(package["name"], []).append(package)
    roots = by_name.get(API_ROOT, [])
    require(
        len(roots) == 1 and roots[0]["source"] == {"editable": "."}, "no project root"
    )
    closure: dict[tuple[str, str], dict] = {}
    expanded: set = set()

    def visit(edge: dict) -> None:
        candidates = by_name.get(edge["name"], [])
        if "version" in edge:
            candidates = [p for p in candidates if p["version"] == edge["version"]]
        require(len(candidates) == 1, f"edge to {edge['name']} is ambiguous")
        target = candidates[0]
        key = (target["name"], target["version"])
        info = closure.setdefault(key, {"markers": set(), "always": False})
        if "marker" in edge:
            info["markers"].add(edge["marker"])
        else:
            info["always"] = True
        todo = []
        if key not in expanded:
            expanded.add(key)
            todo += target.get("dependencies", [])
        for extra in edge.get("extra", []):
            options = target.get("optional-dependencies", {})
            require(extra in options, f"{target['name']} has no extra {extra}")
            if (key, extra) not in expanded:
                expanded.add((key, extra))
                todo += options[extra]
        for child in todo:
            visit(child)

    for edge in roots[0].get("dependencies", []):
        visit(edge)
    return {
        key: [] if info["always"] else sorted(info["markers"])
        for key, info in closure.items()
    }


def marker_environment() -> dict[str, str]:
    """PEP 508 marker variables of the Python that runs this tool."""
    return {
        "implementation_name": sys.implementation.name,
        "os_name": os.name,
        "platform_machine": platform.machine(),
        "platform_python_implementation": platform.python_implementation(),
        "platform_system": platform.system(),
        "python_full_version": platform.python_version(),
        "python_version": ".".join(platform.python_version_tuple()[:2]),
        "sys_platform": sys.platform,
    }


def marker_holds(marker: str, environment: dict[str, str]) -> bool:
    """The markers uv.lock writes: a variable against a quoted string with
    == or !=, versions of python_* also with < <= > >=, joined by and, or and
    parentheses. Anything else is an error, not a guess."""
    tokens, position = [], 0
    while marker[position:].strip():
        match = MARKER_TOKEN.match(marker, position)
        require(match is not None, f"unsupported marker {marker!r}")
        tokens.append(match.group(1))
        position = match.end()
    tokens.append("")

    def value(token: str) -> tuple[str, str]:
        if token[:1] in ("'", '"'):
            return token[1:-1], ""
        require(token in environment, f"unsupported marker {marker!r}")
        return environment[token], token

    def compare(at: int) -> tuple[bool, int]:
        (left, var_left), (right, var_right) = value(tokens[at]), value(tokens[at + 2])
        operator = tokens[at + 1]
        require(bool(var_left) != bool(var_right), f"unsupported marker {marker!r}")
        if operator in ("==", "!="):
            return (left == right) == (operator == "=="), at + 3
        require(
            operator in ("<", "<=", ">", ">=")
            and {var_left, var_right} & VERSION_VARIABLES,
            f"unsupported marker {marker!r}",
        )
        a, b = (tuple(int(part) for part in v.split(".")) for v in (left, right))
        size = max(len(a), len(b))
        a, b = a + (0,) * (size - len(a)), b + (0,) * (size - len(b))
        checks = {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}
        return checks[operator], at + 3

    def term(at: int) -> tuple[bool, int]:
        if tokens[at] == "(":
            result, at = either(at + 1)
            require(tokens[at] == ")", f"unsupported marker {marker!r}")
            return result, at + 1
        return compare(at)

    def both(at: int) -> tuple[bool, int]:
        result, at = term(at)
        while tokens[at] == "and":
            other, at = term(at + 1)
            result = result and other
        return result, at

    def either(at: int) -> tuple[bool, int]:
        result, at = both(at)
        while tokens[at] == "or":
            other, at = both(at + 1)
            result = result or other
        return result, at

    try:
        result, at = either(0)
    except (IndexError, ValueError) as error:
        raise NoticeError(f"unsupported marker {marker!r}") from error
    require(at == len(tokens) - 1, f"unsupported marker {marker!r}")
    return result


def installed(site: Path) -> dict[str, tuple[str, Path]]:
    found = {}
    for directory in sorted(site.glob("*.dist-info")):
        with (directory / "METADATA").open("rb") as stream:
            headers = BytesHeaderParser().parse(stream)
        name = re.sub(r"[-_.]+", "-", headers["Name"]).lower()
        require(name not in found, f"{name} is installed twice")
        found[name] = (headers["Version"], directory)
    return found


def dist_licences(directory: Path, name: str) -> list[tuple[str, str]]:
    with (directory / "METADATA").open("rb") as stream:
        declared = BytesHeaderParser().parse(stream).get_all("License-File") or []
    paths = []
    for entry in declared:
        options = [directory / "licenses" / entry, directory / entry]
        path = next((p for p in options if p.is_file()), None)
        require(path is not None, f"declared licence file of {name} is missing")
        paths.append(path)
    if not declared:
        paths = [
            p
            for p in directory.rglob("*")
            if p.is_file() and LICENCE_FILE.fullmatch(p.name)
        ]
    texts = []
    for path in sorted(set(paths)):
        label = path.relative_to(directory).as_posix()
        texts.append((label, licence_text(path, name)))
    return texts


def committed_sections(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    parts = path.read_text(encoding="utf-8").split(f"\n{RULE}\n")
    return {part.split("\n", 1)[0]: part for part in parts[1:]}


def section_title(entry: dict) -> str:
    return f"{entry['name']} {entry['version']} ({entry['licence']})"


def api_entries(root: Path, site: Path) -> tuple[list[dict], list[str]]:
    with (root / API_LOCK).open("rb") as stream:
        closure = api_closure(tomllib.load(stream))
    expressions = {
        (item["name"], item["version"]): item.get("license_expression")
        for item in read_json(root / SNAPSHOT / "python-licenses.json")
    }
    for item in read_json(root / POLICY)["reviewed"]:
        key = (item["name"], item["version"])
        if expressions.get(key) is None:
            expressions[key] = item["expression"]
    present = installed(site)
    previous = committed_sections(root / API_NOTICES)
    environment = marker_environment()
    entries, carried = [], []
    for (name, version), markers in sorted(closure.items()):
        licence = expressions.get((name, version))
        require(bool(licence), f"{name} {version} has no approved licence expression")
        entry = {"name": name, "version": version, "licence": licence, "notes": []}
        if markers:
            entry["notes"].append(f"Installed only where: {' or '.join(markers)}")
        if name in present:
            have, directory = present[name]
            require(
                have == version, f"{name} {have} is installed, the lock has {version}"
            )
            entry["texts"] = dist_licences(directory, name)
        else:
            # Not installable here (tzdata outside Windows): every marker of the
            # package is false for this Python. Keep the text generated where
            # it is installed; it stays unverified here.
            require(bool(markers), f"{name} {version} is not installed")
            for marker in markers:
                require(
                    not marker_holds(marker, environment),
                    f"{name} {version} is not installed, but its marker holds"
                    f" here: {marker}",
                )
            title = section_title(entry)
            require(title in previous, f"{name} {version} has no text to keep")
            entry["kept"] = previous[title]
            carried.append(name)
        entries.append(entry)
    attach_reviewed(root, "api", entries)
    return entries, carried


WEB_PREAMBLE = """\
Third-party notices: SQLplus web bundle (web/dist)

Generated by tools/notices.py; do not edit. The list holds the npm packages
whose code, styles or files a production build of this lock puts into
web/dist, with the licence files each package ships. Minification drops the
licence comments of the sources; this file carries them instead."""

API_PREAMBLE = """\
Third-party notices: SQLplus API (the sqlplus wheel and its runtime packages)

Generated by tools/notices.py; do not edit. The list is the runtime closure of
the sqlplus package without the dev group, which
`uv sync --frozen --no-dev --no-editable` installs; a package with a marker is
installed only where the marker holds. Every package is installed as its own
distribution with its own licence files; this file collects their texts."""


def render(preamble: str, lock: str, digest: str, entries: list[dict]) -> str:
    entries = sorted(entries, key=lambda e: (e["name"], e["version"]))
    width = max(len(e["name"]) for e in entries)
    version_width = max(len(e["version"]) for e in entries)
    lines = [preamble, "", f"Lock: {lock} sha256 {digest}", ""]
    lines.append(f"Packages: {len(entries)}")
    for entry in entries:
        row = f"  {entry['name']:<{width}}  {entry['version']:<{version_width}}"
        lines.append(f"{row}  {entry['licence']}".rstrip())
    out = "\n".join(lines) + "\n"
    for entry in entries:
        if "kept" in entry:
            out += f"\n{RULE}\n{entry['kept'].rstrip(chr(10))}\n"
            continue
        out += f"\n{RULE}\n{section_title(entry)}\n"
        for note in entry["notes"]:
            out += f"{note}\n"
        for label, text in entry["texts"]:
            out += f"{LINE}\n{label}\n\n{text}\n"
    return out


def compare(path: Path, content: str, label: str) -> None:
    current = path.read_text(encoding="utf-8") if path.is_file() else ""
    if current == content:
        return
    diff = difflib.unified_diff(
        current.splitlines(), content.splitlines(), "committed", "regenerated", n=1
    )
    for line in list(diff)[:40]:
        print(line, file=sys.stderr)
    raise NoticeError(f"{label} differs from the build; regenerate it")


def check_locks(root: Path) -> list[str]:
    results = []
    lock = read_json(root / WEB_LOCK)["packages"]
    web = {
        (p.get("name", k.rpartition("node_modules/")[2]), p.get("version"))
        for k, p in lock.items()
        if k
    }
    with (root / API_LOCK).open("rb") as stream:
        api = {(p["name"], p["version"]) for p in tomllib.load(stream)["package"]}
    reviewed = reviewed_texts(root)
    for ecosystem, notices, lock_name, known in (
        ("web", WEB_NOTICES, WEB_LOCK, web),
        ("api", API_NOTICES, API_LOCK, api),
    ):
        text = (root / notices).read_text(encoding="utf-8")
        stamp = LOCK_LINE.findall(text)
        require(stamp == [(lock_name, sha256(root / lock_name))], f"{notices} is stale")
        head = text.split(f"\n{RULE}\n", 1)[0]
        rows = head.split("\nPackages: ", 1)[1].splitlines()
        count, rows = int(rows[0]), [row.split() for row in rows[1:] if row]
        require(count == len(rows) > 0, f"{notices} has an invalid package list")
        require(all((r[0], r[1]) in known for r in rows), f"{notices} is stale")
        listed = {(r[0], r[1]) for r in rows}
        for kind, name, version in sorted(reviewed):
            require(
                kind != ecosystem or (name, version) in listed,
                f"reviewed text of {name} {version} is not used",
            )
        results.append(f"{notices}={count}")
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    commands = parser.add_subparsers(dest="command", required=True)
    web = commands.add_parser("web", help=f"write or --check {WEB_NOTICES}")
    web.add_argument("--inventory", type=Path, required=True)
    web.add_argument("--check", action="store_true")
    api = commands.add_parser("api", help=f"write or --check {API_NOTICES}")
    api.add_argument("--site-packages", type=Path, required=True)
    api.add_argument("--check", action="store_true")
    commands.add_parser("locks", help="offline: committed notices match the locks")
    args = parser.parse_args()
    root = args.root
    try:
        if args.command == "locks":
            print(f"notices: PASS {' '.join(check_locks(root))}")
            return 0
        if args.command == "web":
            entries = web_entries(root, read_json(args.inventory))
            target, preamble, lock, carried = WEB_NOTICES, WEB_PREAMBLE, WEB_LOCK, []
        else:
            entries, carried = api_entries(root, args.site_packages)
            target, preamble, lock = API_NOTICES, API_PREAMBLE, API_LOCK
        content = render(preamble, lock, sha256(root / lock), entries)
        if args.check:
            compare(root / target, content, target)
        else:
            with (root / target).open("w", encoding="utf-8", newline="\n") as stream:
                stream.write(content)
    except (NoticeError, OSError, KeyError, TypeError, ValueError) as error:
        print(f"notices: FAIL {error}", file=sys.stderr)
        return 1
    kept = f" kept={','.join(carried)}" if carried else ""
    verb = "PASS" if args.check else "WROTE"
    print(f"notices: {verb} {target} packages={len(entries)}{kept}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
