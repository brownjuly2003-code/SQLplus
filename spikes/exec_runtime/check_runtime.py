import json

from runtime import (
    measure_direct_cancellation,
    measure_socket_disconnect,
    probe_error_states,
    probe_graceful_shutdown,
    probe_pool_cleanup,
    probe_transaction_contract,
    run_async,
)

MEASUREMENTS: dict[str, object] = {}


def test_read_only_settings_and_named_cursor_batches() -> None:
    result = run_async(probe_transaction_contract())

    assert result["transaction_read_only"] == "on"
    assert result["timezone"] == "UTC"
    assert result["statement_timeout_ms"] == 5_000
    assert result["lock_timeout_ms"] == 1_000
    assert result["idle_timeout_ms"] == 5_000
    assert result["cursor_named"] is True
    assert result["batch_size"] == 500
    assert result["batch_lengths"] == [500, 250]
    MEASUREMENTS["transaction"] = result


def test_timeout_and_read_only_sqlstates() -> None:
    result = run_async(probe_error_states())

    assert result == {
        "timeout_error_class": "timeout",
        "timeout_sqlstate": "57014",
        "write_sqlstate": "25006",
    }
    MEASUREMENTS["errors"] = result


def test_direct_cancellation_from_another_task() -> None:
    result = run_async(measure_direct_cancellation(warmups=3, repetitions=20))

    assert result["warmups"] == 3
    assert result["repetitions"] == 20
    for workload in ("pg_sleep", "heavy_northwind"):
        sample = result[workload]
        assert sample["samples"] == 20
        assert sample["all_active_before_cancel"] is True
        assert sample["all_sqlstate_57014"] is True
        assert sample["all_transactions_closed"] is True
        assert sample["p95_ms"] <= 5_000
    MEASUREMENTS["direct_cancellation"] = result


def test_pool_cleanup_after_cancel_and_timeout() -> None:
    result = run_async(probe_pool_cleanup(repetitions=50))

    assert result["repetitions"] == 50
    assert result["cancelled"] == 25
    assert result["timed_out"] == 25
    assert result["control_queries"] == 50
    assert result["all_idle_before_reuse"] is True
    assert result["max_connections"] <= result["pool_max_size"]
    assert result["connections_after_close"] == 0
    assert result["pool_available_at_end"] == 1
    MEASUREMENTS["pool_cleanup"] = result


def test_real_socket_disconnect_cancels_and_reuses_pool() -> None:
    result = run_async(measure_socket_disconnect(warmups=3, repetitions=20))

    assert result["client"] == "raw_tcp_socket"
    assert result["warmups"] == 3
    assert result["repetitions"] == 20
    assert result["all_active_before_disconnect"] is True
    assert result["all_transactions_closed"] is True
    assert result["all_control_queries_succeeded"] is True
    assert result["all_run_status_cancelled"] is True
    assert result["p95_ms"] <= 5_000
    MEASUREMENTS["socket_disconnect"] = result


def test_graceful_shutdown_signal_contract() -> None:
    result = probe_graceful_shutdown(drain_seconds=30.0)

    assert result["configured_drain_s"] == 30.0
    assert result["new_request_status"] == 503
    assert result["process_alive_at_503"] is True
    assert result["run_status"] == "cancelled"
    assert result["exit_s"] <= 35.0
    assert result["signal"] in {"CTRL_BREAK_EVENT", "SIGTERM"}
    MEASUREMENTS["graceful_shutdown"] = result


def measurements_json() -> str:
    return json.dumps(MEASUREMENTS, ensure_ascii=False, sort_keys=True)
