from __future__ import annotations

from collections.abc import Mapping

from pglast import ast, parse_sql
from pglast.parser import ParseError
from pglast.visitors import Visitor

from tokenizer import (
    RejectionDetail,
    SQLRejected,
    TokenizedSQL,
    source_position,
    tokenize_sql,
)

_DENIED_EXACT = frozenset(
    {
        "set_config",
        "pg_read_file",
        "pg_read_binary_file",
        "pg_ls_dir",
        "pg_stat_file",
        "pg_terminate_backend",
        "pg_cancel_backend",
        "pg_reload_conf",
        "pg_notify",
        "pg_current_xact_id",
        "pg_current_xact_id_if_assigned",
    }
)
_DENIED_PREFIXES = ("pg_advisory_", "lo_", "txid_")


def _reject(
    tokenized: TokenizedSQL,
    message: str,
    parse_byte: int | None,
    *,
    function_name: str | None = None,
) -> None:
    if parse_byte is None:
        position = None
    else:
        try:
            source_byte = tokenized.parse_position_map.source_offset(parse_byte)
        except IndexError:
            position = None
        else:
            position = source_position(tokenized.sql_text, source_byte)
    raise SQLRejected(
        RejectionDetail(
            error_class="sql_rejected",
            message=message,
            position=position,
            function_name=function_name,
        )
    )


def _function_is_denied(parts: tuple[str, ...]) -> bool:
    if not parts:
        return False
    leaf = parts[-1]
    if leaf == "dblink" or leaf.startswith("dblink_"):
        return True
    in_catalog_scope = len(parts) == 1 or (len(parts) == 2 and parts[0] == "pg_catalog")
    if not in_catalog_scope:
        return False
    return leaf in _DENIED_EXACT or leaf.startswith(_DENIED_PREFIXES)


class _ASTGuard(Visitor):
    def __init__(self, tokenized: TokenizedSQL) -> None:
        super().__init__()
        self.tokenized = tokenized

    def visit(self, ancestors, node):
        if isinstance(
            node, (ast.InsertStmt, ast.UpdateStmt, ast.DeleteStmt, ast.MergeStmt)
        ):
            _reject(self.tokenized, "data_modification_not_allowed", None)

        if isinstance(node, ast.SelectStmt):
            if node.intoClause is not None:
                relation = getattr(node.intoClause, "rel", None)
                location = getattr(relation, "location", None)
                _reject(self.tokenized, "select_into_not_allowed", location)
            if node.lockingClause:
                _reject(self.tokenized, "row_locking_not_allowed", None)

        if isinstance(node, ast.FuncCall):
            parts = tuple(part.sval for part in node.funcname)
            if _function_is_denied(parts):
                _reject(
                    self.tokenized,
                    "function_not_allowed",
                    node.location,
                    function_name=".".join(parts),
                )


def validate_tokenized(tokenized: TokenizedSQL) -> TokenizedSQL:
    try:
        statements = parse_sql(tokenized.parse_sql)
    except ParseError as error:
        parse_byte = error.args[1] if len(error.args) > 1 else None
        _reject(tokenized, "parse_error", parse_byte)

    if len(statements) != 1:
        _reject(tokenized, "one_select_statement_required", None)
    raw_statement = statements[0]
    if not isinstance(raw_statement.stmt, ast.SelectStmt):
        _reject(
            tokenized,
            "one_select_statement_required",
            raw_statement.stmt_location,
        )
    _ASTGuard(tokenized)(raw_statement)
    return tokenized


def validate_sql(
    sql_text: str,
    parameter_types: Mapping[str, str],
) -> TokenizedSQL:
    return validate_tokenized(tokenize_sql(sql_text, parameter_types))
