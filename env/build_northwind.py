#!/usr/bin/env python3
"""Build northwind, northwind_100k and northwind_1m from the pinned dump.

Python 3.9 compatible, stdlib only. Same connection flags as northwind_fetch.py.
"""

from __future__ import annotations

import argparse
import os
import sys
import time

_ENV_DIR = os.path.dirname(os.path.abspath(__file__))
if _ENV_DIR not in sys.path:
    sys.path.insert(0, _ENV_DIR)

import northwind_fetch as nw  # noqa: E402


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Create northwind (N=1), northwind_100k (N=47) and "
            "northwind_1m (N=465); print counts and elapsed time."
        )
    )
    nw.add_pg_args(parser)
    return parser.parse_args(argv)


def build_one(psql, args, dump_path, dbname, factor):
    t0 = time.perf_counter()
    nw.load_database(
        psql,
        args.host,
        args.port,
        args.superuser,
        dbname,
        dump_path,
        finish=False,
    )
    nw.log("amplify factor=%s on %s" % (factor, dbname))
    nw.run_amplify(
        psql,
        args.host,
        args.port,
        args.superuser,
        dbname,
        factor,
    )
    nw.finish_database(psql, args.host, args.port, args.superuser, dbname)
    counts = nw.read_counts(psql, args.host, args.port, args.superuser, dbname)
    elapsed = time.perf_counter() - t0
    expected = nw.expected_counts(dbname)
    for key, value in expected.items():
        if counts.get(key) != value:
            raise nw.FetchError(
                "%s %s: expected %s, got %s" % (dbname, key, value, counts.get(key))
            )
    line = nw.format_counts_line(dbname, counts, elapsed_s=elapsed)
    sys.stdout.write(line + "\n")
    sys.stdout.flush()
    return counts, elapsed


def main(argv=None):
    args = parse_args(argv)
    try:
        dump_path = nw.ensure_dump(args.data_dir)
        psql = nw.find_psql(args.psql)
        for dbname in nw.NORTHWIND_DATABASES:
            factor = nw.FACTORS[dbname]
            build_one(psql, args, dump_path, dbname, factor)
        return 0
    except (nw.FetchError, nw.PsqlError, FileNotFoundError) as exc:
        nw.log("ERROR: %s" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
