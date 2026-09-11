"""Regression tests for the API-index Markdown parser."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "api_index.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("api_index_tests", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_split_markdown_row_accepts_delimited_row() -> None:
    mod = _load_tool()

    assert mod.split_markdown_row("| a | b | c |") == ("a", "b", "c")


def test_split_markdown_row_keeps_escaped_final_pipe_without_delimiter() -> None:
    mod = _load_tool()

    assert mod.split_markdown_row(r"| a | b | c\|") == ("a", "b", "c|")


@pytest.mark.parametrize("path", ["/", "/api/v1/items/"])
def test_parse_contract_accepts_valid_path(path: str) -> None:
    mod = _load_tool()
    markdown = f"""## Индекс эндпоинтов

| METHOD | PATH | Доступ | Успех | Ошибки |
|---|---|---|---|---|
| GET | {path} | public | 200 | — |

## Классы ошибок

| error_class | HTTP status | Значение |
|---|---|---|
| service_unavailable | 503 | Service is not ready |
"""

    endpoints, _, problems = mod.parse_contract(markdown)

    assert problems == []
    assert [(endpoint.method, endpoint.path) for endpoint in endpoints] == [
        ("GET", path)
    ]
