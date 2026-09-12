#!/bin/sh
set -eu

script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
uv_bin="$HOME/.local/bin/uv"

pg16_before=$(lsof -nP -t -iTCP:5433 -sTCP:LISTEN | sort -u)
pg14_before=$(lsof -nP -t -iTCP:55432 -sTCP:LISTEN | sort -u)
test -n "$pg16_before"
test -n "$pg14_before"

printf 'macos=%s\n' "$(sw_vers -productVersion)"
printf 'arch=%s\n' "$(uname -m)"
printf 'memory_bytes=%s\n' "$(sysctl -n hw.memsize)"
printf 'pg16_pid_before=%s\n' "$pg16_before"
printf 'pg14_pid_before=%s\n' "$pg14_before"

cd "$script_dir"
"$uv_bin" python install 3.13
"$uv_bin" sync --no-build
"$uv_bin" --version
"$uv_bin" run python -VV
"$uv_bin" run python -c 'import psutil, psycopg; print("psutil=" + psutil.__version__); print("psycopg=" + psycopg.__version__)'
SQLPLUS_PGPORT=5433 "$uv_bin" run pytest -q
"$uv_bin" run ruff format --check .
"$uv_bin" run ruff check .

pg16_after=$(lsof -nP -t -iTCP:5433 -sTCP:LISTEN | sort -u)
pg14_after=$(lsof -nP -t -iTCP:55432 -sTCP:LISTEN | sort -u)
test "$pg16_after" = "$pg16_before"
test "$pg14_after" = "$pg14_before"
printf 'pg16_pid_after=%s\n' "$pg16_after"
printf 'pg14_pid_after=%s\n' "$pg14_after"
printf 'DONE status=0\n'
