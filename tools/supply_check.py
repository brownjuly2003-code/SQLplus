"""Check a saved supply snapshot offline (Python 3.11+; standard library only)."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tomllib
from pathlib import Path


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def unique_object(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)


def nonempty(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def identity(component: dict) -> tuple[str, str]:
    name, version = component["name"], component["version"]
    require(nonempty(name) and nonempty(version), "invalid component identity")
    return name, version


def inventory(components: list) -> set[tuple[str, str]]:
    require(isinstance(components, list), "invalid component list")
    result = {identity(component) for component in components}
    require(len(result) == len(components), "duplicate component")
    return result


def has_web_license(component: dict) -> bool:
    licenses = component.get("licenses")
    require(isinstance(licenses, list) and bool(licenses), "missing web license")
    return all(
        nonempty(item.get("expression"))
        or any(nonempty(item.get("license", {}).get(key)) for key in ("id", "name"))
        for item in licenses
    )


def check_bom(path: Path, expected: set, *, web: bool = False) -> None:
    bom = read_json(path)
    require(bom["bomFormat"] == "CycloneDX", "unsupported BOM format")
    require(bom["specVersion"] in ("1.4", "1.5", "1.6"), "unsupported BOM version")
    require(
        bom.get("vulnerabilities", []) == [],
        "BOM contains advisories or invalid status",
    )
    require(inventory(bom["components"]) == expected, "BOM inventory differs from lock")
    if web:
        require(
            all(has_web_license(c) for c in bom["components"]), "missing web license"
        )


def check(root: Path, snapshot: Path) -> tuple[int, int]:
    verification = read_json(snapshot / "verification.json")
    for name in ("web/package-lock.json", "api/uv.lock"):
        actual = hashlib.sha256((root / name).read_bytes()).hexdigest()
        require(verification["lock_sha256"][name] == actual, "stale lock hash")

    lock = read_json(root / "web/package-lock.json")
    require(
        type(lock["lockfileVersion"]) is int and lock["lockfileVersion"] == 3,
        "unsupported npm lock",
    )
    web = set()
    for path, package in lock["packages"].items():
        if path == "":
            continue
        require(
            "node_modules/" in path and not package.get("link"),
            "unsupported npm source",
        )
        web.add(
            identity(
                {
                    "name": package.get("name", path.rsplit("node_modules/", 1)[-1]),
                    "version": package["version"],
                }
            )
        )

    with (root / "api/uv.lock").open("rb") as stream:
        uv = tomllib.load(stream)
    require(type(uv["version"]) is int and uv["version"] == 1, "unsupported uv lock")
    api = set()
    for package in uv["package"]:
        source = package["source"]
        if source == {"editable": "."}:
            continue
        require(
            isinstance(source, dict)
            and set(source) == {"registry"}
            and nonempty(source["registry"]),
            "unsupported Python source",
        )
        api.add(identity(package))
    require(bool(web) and bool(api), "empty lock inventory")

    audit = read_json(snapshot / "npm-audit.json")
    require(
        type(audit["auditReportVersion"]) is int and audit["auditReportVersion"] == 2,
        "unsupported npm audit",
    )
    require(
        "error" not in audit and audit["vulnerabilities"] == {},
        "npm audit failed or contains advisories",
    )
    counts = audit["metadata"]["vulnerabilities"]
    require(
        all(
            type(counts[key]) is int and counts[key] == 0
            for key in ("info", "low", "moderate", "high", "critical", "total")
        ),
        "invalid npm audit counts",
    )
    check_bom(snapshot / "web.cdx.json", web, web=True)
    check_bom(snapshot / "api.cdx.json", api)

    licenses = read_json(snapshot / "python-licenses.json")
    require(inventory(licenses) == api, "Python license inventory differs from lock")
    for entry in licenses:
        classifiers = entry.get("license_classifiers", [])
        require(isinstance(classifiers, list), "invalid license classifiers")
        require(
            nonempty(entry.get("license_expression"))
            or nonempty(entry.get("license"))
            or (bool(classifiers) and all(nonempty(c) for c in classifiers)),
            "missing Python license",
        )
    return len(web), len(api)


POLICY_FIELDS = {
    1: {"version", "web", "api"},
    2: {"version", "web", "api", "packages", "reviewed"},
}
PACKAGE_FIELDS = {"ecosystem", "name", "expression", "reason"}
REVIEWED_FIELDS = {"name", "version", "expression", "reason"}


def policy_entries(policy: dict, key: str, fields: set[str]) -> list[dict]:
    entries = policy.get(key, [])
    require(isinstance(entries, list), "invalid license policy entries")
    for entry in entries:
        require(
            isinstance(entry, dict)
            and set(entry) == fields
            and all(nonempty(entry[field]) for field in fields),
            "invalid license policy entry",
        )
    return entries


def check_license_policy(snapshot: Path, path: Path) -> None:
    """Match complete declared expressions; never infer SPDX from legacy text.

    Version 2 admits an expression outside the global lists only for a named
    package, and a Python expression missing from metadata only from a
    reviewed name and version. Every such entry has to be used.
    """
    policy = read_json(path)
    require(isinstance(policy, dict), "invalid license policy fields")
    version = policy.get("version")
    require(
        type(version) is int and version in POLICY_FIELDS,
        "unsupported license policy",
    )
    require(set(policy) == POLICY_FIELDS[version], "invalid license policy fields")
    for ecosystem in ("web", "api"):
        values = policy[ecosystem]
        require(
            isinstance(values, list) and all(nonempty(value) for value in values),
            "invalid license allowlist",
        )
    packages = set()
    for entry in policy_entries(policy, "packages", PACKAGE_FIELDS):
        key = (entry["ecosystem"], entry["name"], entry["expression"])
        require(key not in packages, "duplicate package entry")
        packages.add(key)
    reviewed = {}
    for entry in policy_entries(policy, "reviewed", REVIEWED_FIELDS):
        key = (entry["name"], entry["version"])
        require(key not in reviewed, "duplicate reviewed entry")
        reviewed[key] = entry["expression"]
    used_packages, used_reviewed = set(), set()

    def allowed(ecosystem: str, name: str, expression: object) -> bool:
        # An entry of another ecosystem or a missing expression never matches.
        if expression in policy[ecosystem]:
            return True
        key = (ecosystem, name, expression)
        if key not in packages:
            return False
        used_packages.add(key)
        return True

    for component in read_json(snapshot / "web.cdx.json")["components"]:
        for item in component["licenses"]:
            require(isinstance(item, dict), "invalid license declaration")
            if set(item) == {"expression"}:
                expression = item["expression"]
            else:
                require(set(item) == {"license"}, "ambiguous license declaration")
                license_data = item["license"]
                require(
                    isinstance(license_data, dict)
                    and "id" in license_data
                    and "name" not in license_data,
                    "license requires unambiguous SPDX id",
                )
                expression = license_data["id"]
            require(
                allowed("web", component["name"], expression),
                "web license not allowed",
            )
    for component in read_json(snapshot / "python-licenses.json"):
        expression = component.get("license_expression")
        key = (component["name"], component["version"])
        if expression is None and key in reviewed:
            expression = reviewed[key]
            used_reviewed.add(key)
        require(
            allowed("api", component["name"], expression),
            "Python license expression missing or not allowed",
        )
    require(
        used_packages == packages and used_reviewed == set(reviewed),
        "unused license policy entry",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument(
        "--license-policy",
        type=Path,
        help="Require exact license expressions from an explicit JSON allowlist",
    )
    args = parser.parse_args()
    try:
        web, api = check(args.root, args.snapshot)
        if args.license_policy is not None:
            check_license_policy(args.snapshot, args.license_policy)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        # Inputs may include private registry credentials; never echo values or paths.
        print(
            "supply-check: FAIL invalid, inconsistent or non-clean snapshot",
            file=sys.stderr,
        )
        return 1
    suffix = " license-policy=PASS" if args.license_policy is not None else ""
    print(f"supply-check: PASS web={web} api={api}{suffix}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
