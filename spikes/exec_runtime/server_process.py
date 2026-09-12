import argparse
from pathlib import Path

from runtime import run_async, run_server_process


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--drain-seconds", type=float, required=True)
    parser.add_argument("--result-file", type=Path, required=True)
    args = parser.parse_args()
    run_async(
        run_server_process(
            port=args.port,
            drain_seconds=args.drain_seconds,
            result_file=args.result_file,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
