"""S2a2: Alembic 0001 is a static copy of DATA_MODEL SQL (no PostgreSQL)."""

from __future__ import annotations

import ast
import configparser
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "ddl_check.py"
DATA_MODEL = ROOT / "docs" / "DATA_MODEL.md"
MIGRATION = (
    ROOT / "api" / "src" / "sqlplus" / "alembic" / "versions" / "0001_assist_schema.py"
)
ALEMBIC_INI = ROOT / "api" / "alembic.ini"
ENV_PY = ROOT / "api" / "src" / "sqlplus" / "alembic" / "env.py"


def _load_ddl_check():
    spec = importlib.util.spec_from_file_location("ddl_check_s2a2_static", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _assign(tree: ast.AST, name: str):
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id == name:
                return ast.literal_eval(node.value)
    raise AssertionError(f"missing assignment {name}")


def test_0001_is_static_copy_of_data_model_sql_blocks() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    tree = ast.parse(source)
    assert _assign(tree, "revision") == "0001"
    assert _assign(tree, "down_revision") is None
    upgrade_sql = _assign(tree, "UPGRADE_SQL")
    ddl_blocks, _tests = _load_ddl_check().extract_sql_blocks(
        DATA_MODEL.read_text(encoding="utf-8")
    )
    expected = "\n\n".join(block.strip("\n") for block in ddl_blocks) + "\n"
    assert upgrade_sql.strip("\n") == expected.strip("\n")
    rest = source.split('"""', 2)[-1]
    assert "DATA_MODEL.md" not in rest
    assert "read_text" not in rest
    assert "op.execute" not in source


def test_alembic_ini_has_no_sqlalchemy_url() -> None:
    text = ALEMBIC_INI.read_text(encoding="utf-8")
    assert "postgresql://" not in text
    assert "postgres://" not in text
    parser = configparser.ConfigParser()
    parser.read_string(text)
    assert parser.has_section("alembic")
    assert not parser.has_option("alembic", "sqlalchemy.url")
    env = ENV_PY.read_text(encoding="utf-8")
    assert "DATABASE_URL_VAR" in env
    assert "set_main_option" not in env
    assert "echo=False" in env
    assert "postgresql+psycopg://" in env
