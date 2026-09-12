from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import psutil

MIB = 1024 * 1024
VIEW_RSS_LIMIT = 150 * MIB
SCENARIOS = [
    "client_truncate_50m",
    "server_truncate_50m",
    "stream_wide_100k_1m",
    "stream_normal_100k",
    "naive_fetchall_json",
]


def _sample_rss(process: psutil.Process) -> int:
    processes = [process, *process.children(recursive=True)]
    return sum(item.memory_info().rss for item in processes)


def _measure_scenario(
    scenario: str, *, warmups: int, repetitions: int
) -> dict[str, Any]:
    worker_script = Path(__file__).with_name("memory_worker.py")
    with tempfile.TemporaryDirectory(prefix="sqlplus-s1b4-") as temp_dir:
        result_file = Path(temp_dir) / "result.json"
        measure_start_file = Path(temp_dir) / "measure-started"
        process = subprocess.Popen(
            [
                sys.executable,
                str(worker_script),
                "--scenario",
                scenario,
                "--warmups",
                str(warmups),
                "--repetitions",
                str(repetitions),
                "--result-file",
                str(result_file),
                "--measure-start-file",
                str(measure_start_file),
            ],
            cwd=worker_script.parent,
            env={**os.environ, "PYTHONUTF8": "1"},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
        )
        measured_process = psutil.Process(process.pid)
        try:
            ready = process.stdout.readline().strip()
            if ready != "READY":
                remainder = process.stdout.read()
                raise AssertionError(
                    f"{scenario} worker was not ready: {ready} {remainder}"
                )

            baseline_samples = []
            for sample_index in range(5):
                baseline_samples.append(_sample_rss(measured_process))
                if sample_index < 4:
                    time.sleep(1.0)
            baseline = round(statistics.median(baseline_samples))
            process.stdin.write("GO\n")
            process.stdin.flush()

            deadline = time.perf_counter() + 180.0
            while not measure_start_file.exists():
                if process.poll() is not None:
                    output = process.stdout.read()
                    raise AssertionError(
                        f"{scenario} worker failed during warmup: {output}"
                    )
                if time.perf_counter() >= deadline:
                    raise TimeoutError(f"{scenario} warmup exceeded 180 seconds")
                time.sleep(0.01)

            peak = _sample_rss(measured_process)
            while not result_file.exists():
                if process.poll() is not None:
                    output = process.stdout.read()
                    raise AssertionError(
                        f"{scenario} worker failed during measurement: {output}"
                    )
                if time.perf_counter() >= deadline:
                    raise TimeoutError(f"{scenario} measurement exceeded 180 seconds")
                peak = max(peak, _sample_rss(measured_process))
                time.sleep(0.02)
            peak = max(peak, _sample_rss(measured_process))

            worker_result = json.loads(result_file.read_text(encoding="utf-8"))
            after = []
            for sample_index in range(3):
                after.append(_sample_rss(measured_process))
                if sample_index < 2:
                    time.sleep(1.0)

            process.stdin.write("EXIT\n")
            process.stdin.flush()
            process.stdin.close()
            process.stdin = None
            output, _ = process.communicate(timeout=10.0)
            if process.returncode != 0:
                raise AssertionError(
                    f"{scenario} worker exited {process.returncode}: {output}"
                )
            delta = max(0, peak - baseline)
            return {
                "baseline_bytes": baseline,
                "baseline_samples": len(baseline_samples),
                "peak_bytes": peak,
                "rss_delta_bytes": delta,
                "rss_delta_mib": round(delta / MIB, 4),
                "after_bytes": after,
                "after_samples": len(after),
                "threshold_pass": delta <= VIEW_RSS_LIMIT,
                "warmups": warmups,
                "repetitions": repetitions,
                "worker": worker_result,
            }
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3.0)


def measure_all(*, warmups: int, repetitions: int) -> dict[str, Any]:
    return {
        "rss_limit_bytes": VIEW_RSS_LIMIT,
        "scenarios": {
            scenario: _measure_scenario(
                scenario, warmups=warmups, repetitions=repetitions
            )
            for scenario in SCENARIOS
        },
    }


def main() -> int:
    print(json.dumps(measure_all(warmups=3, repetitions=20), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
