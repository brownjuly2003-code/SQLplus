from __future__ import annotations

import json
import math
import platform
import time
from pathlib import Path

import pglast
import psycopg

from tokenizer import SQLRejected
from validator import validate_sql

ROOT = Path(__file__).parent
CORPUS = json.loads((ROOT / "corpus.json").read_text(encoding="utf-8"))


def _percentile(samples: list[int], fraction: float) -> int:
    ordered = sorted(samples)
    return ordered[max(0, math.ceil(len(ordered) * fraction) - 1)]


def _validate_case(case: dict[str, object]) -> None:
    try:
        validate_sql(str(case["sql"]), dict(case["metadata"]))
    except SQLRejected as error:
        if case["expected"] != "reject":
            raise
        if error.detail.message != case["error"]["message"]:
            raise AssertionError(case["id"]) from error
    else:
        if case["expected"] != "accept":
            raise AssertionError(case["id"])


def main() -> None:
    rounds = 100
    for case in CORPUS:
        _validate_case(case)

    samples: list[int] = []
    for _ in range(rounds):
        for case in CORPUS:
            started = time.perf_counter_ns()
            _validate_case(case)
            samples.append(time.perf_counter_ns() - started)

    report = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "pglast": pglast.__version__,
        "psycopg": psycopg.__version__,
        "cases": len(CORPUS),
        "rounds": rounds,
        "pipeline_p50_ms": round(_percentile(samples, 0.50) / 1_000_000, 4),
        "pipeline_p95_ms": round(_percentile(samples, 0.95) / 1_000_000, 4),
    }
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
