import json
from pathlib import Path

import pytest

from tokenizer import SQLRejected
from validator import validate_sql

ROOT = Path(__file__).parent
CORPUS = json.loads((ROOT / "corpus.json").read_text(encoding="utf-8"))
REQUIRED_TAGS = {
    "array_slice",
    "dml",
    "dollar_quote",
    "empty",
    "escape_string",
    "function_deny",
    "lateral",
    "left_boundary",
    "locking",
    "metadata",
    "multiple_statement",
    "native_placeholder",
    "nested_block_comment",
    "percent",
    "quoted_identifier",
    "repeated_param",
    "select_into",
    "set_operation",
    "standard_string",
    "terminal",
    "unicode",
    "unicode_string",
    "values",
    "window",
}


def _case_id(case: dict[str, object]) -> str:
    return str(case["id"])


def test_corpus_contract_coverage() -> None:
    assert len(CORPUS) >= 40
    assert len({_case_id(case) for case in CORPUS}) == len(CORPUS)
    assert {case["expected"] for case in CORPUS} == {"accept", "reject"}
    tags = {tag for case in CORPUS for tag in case["tags"]}
    assert REQUIRED_TAGS <= tags
    for case in CORPUS:
        assert isinstance(case["expected_params"], list)
        if case["expected"] == "reject":
            assert set(case["error"]) == {"class", "message", "byte"}


@pytest.mark.parametrize("case", CORPUS, ids=_case_id)
def test_corpus(case: dict[str, object]) -> None:
    sql = str(case["sql"])
    metadata = dict(case["metadata"])
    if case["expected"] == "accept":
        result = validate_sql(sql, metadata)
        assert list(result.ordered_names) == case["expected_params"]
        assert len(result.occurrences) >= len(result.ordered_names)
        assert result.bind_sql
        assert result.parse_sql
        return

    with pytest.raises(SQLRejected) as caught:
        validate_sql(sql, metadata)
    expected_error = case["error"]
    detail = caught.value.detail
    assert detail.error_class == expected_error["class"]
    assert detail.message == expected_error["message"]
    actual_byte = None if detail.position is None else detail.position.byte
    assert actual_byte == expected_error["byte"]


def test_repeated_parameter_ordinals_and_casts() -> None:
    result = validate_sql(
        "SELECT :id + :id + :ID",
        {"id": "integer", "ID": "bigint"},
    )
    assert result.ordered_names == ("id", "ID")
    assert [occurrence.ordinal for occurrence in result.occurrences] == [1, 1, 2]
    assert result.bind_sql.count("CAST(%(id)s AS integer)") == 2
    assert result.bind_sql.count("CAST(%(ID)s AS bigint)") == 1
    assert result.parse_sql.count("CAST($1 AS integer)") == 2
    assert result.parse_sql.count("CAST($2 AS bigint)") == 1


def test_generated_position_maps_point_to_unicode_source_colons() -> None:
    sql = "SELECT café=:id, :id"
    result = validate_sql(sql, {"id": "integer"})
    source_colons = [occurrence.source_start for occurrence in result.occurrences]
    assert source_colons == [13, 18]

    bind_needles = [
        index
        for index in range(len(result.bind_sql))
        if result.bind_sql.startswith("CAST", index)
    ]
    parse_needles = [
        index
        for index in range(len(result.parse_sql))
        if result.parse_sql.startswith("CAST", index)
    ]
    assert len(bind_needles) == len(parse_needles) == 2
    for index, source_colon in zip(bind_needles, source_colons, strict=True):
        start = len(result.bind_sql[:index].encode("utf-8"))
        end = start + len(b"CAST(%(id)s AS integer)")
        assert {
            result.bind_position_map.source_offset(offset)
            for offset in range(start, end)
        } == {source_colon}
    for index, source_colon in zip(parse_needles, source_colons, strict=True):
        start = len(result.parse_sql[:index].encode("utf-8"))
        end = start + len(b"CAST($1 AS integer)")
        assert {
            result.parse_position_map.source_offset(offset)
            for offset in range(start, end)
        } == {source_colon}


def test_percent_mapping_and_terminal_trivia() -> None:
    sql = "SELECT 'é%' AS value; -- :ignored %\n"
    result = validate_sql(sql, {})
    assert result.bind_sql == "SELECT 'é%%' AS value"
    assert result.parse_sql == "SELECT 'é%' AS value"
    bind_percent = result.bind_sql.encode("utf-8").index(b"%")
    source_percent = sql.encode("utf-8").index(b"%")
    assert result.bind_position_map.source_offset(bind_percent) == source_percent
    assert result.bind_position_map.source_offset(bind_percent + 1) == source_percent
    assert result.bind_position_map.removed_source_ranges == (
        (sql.encode("utf-8").index(b";"), len(sql.encode("utf-8"))),
    )


def test_unpaired_surrogate_is_rejected_with_source_position() -> None:
    with pytest.raises(SQLRejected) as caught:
        validate_sql("SELECT \ud800", {})
    assert caught.value.detail.message == "unpaired_surrogate_not_allowed"
    assert caught.value.detail.position.byte == 7
    assert caught.value.detail.position.line == 1
    assert caught.value.detail.position.column == 8


def test_rejection_serializes_original_multiline_position() -> None:
    sql = "SELECT 1,\n  pg_notify('channel', 'payload')"
    with pytest.raises(SQLRejected) as caught:
        validate_sql(sql, {})
    assert caught.value.detail.as_dict() == {
        "error_class": "sql_rejected",
        "message": "function_not_allowed",
        "position": {"byte": 12, "line": 2, "column": 3},
        "function_name": "pg_notify",
    }


def test_every_position_map_is_contiguous_and_bounded() -> None:
    for case in CORPUS:
        if case["expected"] != "accept":
            continue
        result = validate_sql(str(case["sql"]), dict(case["metadata"]))
        for rendered_sql, position_map in (
            (result.bind_sql, result.bind_position_map),
            (result.parse_sql, result.parse_position_map),
        ):
            output_length = len(rendered_sql.encode("utf-8"))
            assert position_map.output_length == output_length
            assert [run.output_start for run in position_map.runs] == [
                0,
                *[run.output_end for run in position_map.runs[:-1]],
            ]
            assert position_map.runs[-1].output_end == output_length
            assert all(
                0 <= position_map.source_offset(offset) < position_map.source_length
                for offset in range(output_length)
            )
