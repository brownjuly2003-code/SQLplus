import json

from measure import measure_all
from serializer import (
    MARKER,
    NullSink,
    probe_server_type_bounds,
    serialize_rows,
    truncate_value,
)

MIB = 1024 * 1024
VIEW_RSS_LIMIT = 150 * MIB
MEASUREMENTS: dict[str, object] = {}


def test_utf8_cell_cap_and_masking_are_exact() -> None:
    value = "Ж🙂" * 100_000
    truncated, was_truncated = truncate_value(value, cell_cap=65_536)
    masked_sink = NullSink()
    masked = serialize_rows(
        [(value, "secret")],
        masked_sink,
        cell_cap=65_536,
        byte_cap=1 * MIB,
        masked_columns={1},
    )

    assert was_truncated is True
    assert truncated.endswith(MARKER)
    assert len(truncated.encode("utf-8")) <= 65_536
    assert masked.row_count == 1
    assert masked.truncated_cells == 1
    assert b"secret" not in masked_sink.last_write
    assert b"***" in masked_sink.last_write


def test_incremental_byte_cap_never_writes_partial_row() -> None:
    sink = NullSink()
    result = serialize_rows(
        ((index, "x" * 200) for index in range(1_000)),
        sink,
        cell_cap=65_536,
        byte_cap=4_096,
    )

    assert result.completeness == "truncated"
    assert result.truncation_reasons == ["byte_cap"]
    assert result.byte_count == sink.byte_count
    assert result.byte_count <= 4_096
    assert 0 < result.row_count < 1_000
    assert sink.write_count == result.row_count


def test_server_wrapper_bounds_text_bytea_json_and_arrays() -> None:
    result = probe_server_type_bounds(cell_cap=65_536)

    assert set(result) == {"array", "bytea", "jsonb", "text"}
    assert all(sample["server_truncated"] for sample in result.values())
    assert all(
        sample["driver_utf8_bytes"] <= 4 * (65_536 + 1) for sample in result.values()
    )
    assert all(sample["serialized_utf8_bytes"] <= 65_536 for sample in result.values())
    MEASUREMENTS["type_bounds"] = result


def test_rss_protocol_and_adopted_strategy() -> None:
    result = measure_all(warmups=3, repetitions=20)
    scenarios = result["scenarios"]

    assert result["rss_limit_bytes"] == VIEW_RSS_LIMIT
    assert all(sample["baseline_samples"] == 5 for sample in scenarios.values())
    assert all(sample["after_samples"] == 3 for sample in scenarios.values())
    assert all(sample["warmups"] == 3 for sample in scenarios.values())
    assert all(sample["repetitions"] == 20 for sample in scenarios.values())

    raw = scenarios["client_truncate_50m"]
    bounded = scenarios["server_truncate_50m"]
    wide = scenarios["stream_wide_100k_1m"]
    normal = scenarios["stream_normal_100k"]
    naive = scenarios["naive_fetchall_json"]

    assert raw["worker"]["max_input_text_chars"] == 50_000_000
    assert raw["worker"]["truncated_cells"] == 20
    assert bounded["worker"]["max_input_text_chars"] == 65_537
    assert bounded["rss_delta_bytes"] <= VIEW_RSS_LIMIT
    assert wide["worker"]["source_rows"] == 100_000
    assert 0 < wide["worker"]["row_count"] < 100_000
    assert wide["worker"]["byte_count"] <= 8 * MIB
    assert wide["rss_delta_bytes"] <= VIEW_RSS_LIMIT
    assert normal["worker"]["row_count"] == 100_000
    assert normal["rss_delta_bytes"] <= VIEW_RSS_LIMIT
    assert naive["worker"]["materialized_json_bytes"] >= 100_000_000
    assert naive["rss_delta_bytes"] > bounded["rss_delta_bytes"]
    assert naive["rss_delta_bytes"] > normal["rss_delta_bytes"]
    MEASUREMENTS["rss"] = result


def measurements_json() -> str:
    return json.dumps(MEASUREMENTS, ensure_ascii=False, sort_keys=True)
