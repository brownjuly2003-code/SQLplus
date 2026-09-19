"""Diff the application's OpenAPI document against the docs/API.md index.

Run: uv run --directory api --frozen python ../tools/openapi_diff.py [API.md]

Builds the app with placeholder settings and calls app.openapi(): no server,
no lifespan, no database, no network. Compares (METHOD, PATH) pairs, the
success status and the set of error statuses of every operation; every error
response must use the ErrorEnvelope schema, which has exactly the four
envelope fields, all required. Exit 0 only without differences.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from api_index import parse_contract

REPO = Path(__file__).resolve().parents[1]
DEFAULT_CONTRACT = REPO / "docs" / "API.md"
HTTP_METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
ENVELOPE_REF = "#/components/schemas/ErrorEnvelope"
JSON_MEDIA = "application/json"
ENVELOPE_FIELDS = {"error_class", "message", "details", "trace_id"}

# (METHOD, PATH) -> {"success": set[int], "errors": set[int], "bad_schema": [...]}
Operations = dict[tuple[str, str], dict[str, Any]]


class ContractError(Exception):
    """docs/API.md does not parse; tools/api_index.py --check explains why."""


def load_contract(path: Path) -> Operations:
    endpoints, _classes, problems = parse_contract(path.read_text(encoding="utf-8"))
    if problems:
        raise ContractError("; ".join(problems))
    return {
        (endpoint.method, endpoint.path): {
            "success": {int(endpoint.success)},
            "errors": {int(error.status) for error in endpoint.errors},
            "bad_schema": [],
        }
        for endpoint in endpoints
    }


def build_openapi() -> dict[str, Any]:
    from pydantic import SecretStr

    from sqlplus.app import create_app
    from sqlplus.config import Settings

    settings = Settings(
        database_url=SecretStr("postgresql://placeholder.invalid/placeholder"),
        secret_key=SecretStr("placeholder"),
    )
    return create_app(settings).openapi()


def _uses_envelope(response: dict[str, Any]) -> bool:
    content = response.get("content", {})
    if len(content) != 1:
        return False
    ((media_type, body),) = content.items()
    return media_type.startswith(JSON_MEDIA) and body.get("schema") == {
        "$ref": ENVELOPE_REF
    }


def app_operations(document: dict[str, Any]) -> Operations:
    operations: Operations = {}
    for path, item in document.get("paths", {}).items():
        for method, operation in item.items():
            if method not in HTTP_METHODS:
                continue
            success: set[int] = set()
            errors: set[int] = set()
            bad_schema: list[int] = []
            for code, response in operation.get("responses", {}).items():
                status = int(code) if str(code).isdigit() else -1
                if 100 <= status < 400:
                    success.add(status)
                    continue
                errors.add(status)
                if not _uses_envelope(response):
                    bad_schema.append(status)
            operations[(method.upper(), path)] = {
                "success": success,
                "errors": errors,
                "bad_schema": sorted(bad_schema),
            }
    return operations


def _codes(codes: set[int]) -> str:
    return ", ".join(str(code) for code in sorted(codes)) or "none"


def diff(contract: Operations, app: Operations) -> list[str]:
    problems: list[str] = []
    for key in sorted(contract.keys() | app.keys()):
        name = f"{key[0]} {key[1]}"
        if key not in app:
            problems.append(f"{name}: in API.md, not in the app")
            continue
        if key not in contract:
            problems.append(f"{name}: in the app, not in API.md")
            continue
        expected, actual = contract[key], app[key]
        if actual["success"] != expected["success"]:
            problems.append(
                f"{name}: success {_codes(actual['success'])}, "
                f"API.md {_codes(expected['success'])}"
            )
        if actual["errors"] != expected["errors"]:
            problems.append(
                f"{name}: error statuses {_codes(actual['errors'])}, "
                f"API.md {_codes(expected['errors'])}"
            )
        for status in actual["bad_schema"]:
            problems.append(f"{name}: {status} does not use ErrorEnvelope")
    return problems


def envelope_problems(document: dict[str, Any]) -> list[str]:
    """ErrorEnvelope must have exactly the four envelope fields, all required."""
    schema = document.get("components", {}).get("schemas", {}).get("ErrorEnvelope")
    if not isinstance(schema, dict):
        return ["ErrorEnvelope: schema missing"]
    problems: list[str] = []
    properties = set(schema.get("properties", {}))
    if properties != ENVELOPE_FIELDS:
        problems.append(
            f"ErrorEnvelope: properties {', '.join(sorted(properties)) or 'none'}, "
            f"expected {', '.join(sorted(ENVELOPE_FIELDS))}"
        )
    required = set(schema.get("required", []))
    if required != ENVELOPE_FIELDS:
        problems.append(
            f"ErrorEnvelope: required {', '.join(sorted(required)) or 'none'}, "
            f"expected {', '.join(sorted(ENVELOPE_FIELDS))}"
        )
    return problems


def check(contract: Operations, document: dict[str, Any]) -> list[str]:
    return diff(contract, app_operations(document)) + envelope_problems(document)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("document", nargs="?", type=Path, default=DEFAULT_CONTRACT)
    args = parser.parse_args(argv)
    try:
        contract = load_contract(args.document)
    except (OSError, UnicodeError, ContractError) as exc:
        print(f"ERROR: cannot use {args.document}: {exc}", file=sys.stderr)
        return 2
    problems = check(contract, build_openapi())
    for problem in problems:
        print(problem)
    print(f"{len(problems)} differences ({len(contract)} operations)")
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
