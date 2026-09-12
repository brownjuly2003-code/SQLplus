#!/bin/sh
set -eu

script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
node_home="$HOME/.local/node24"
uv_bin="$HOME/.local/bin/uv"
node_version="v24.21.0"
node_archive="node-${node_version}-darwin-x64.tar.gz"

pg16_before=$(lsof -nP -t -iTCP:5433 -sTCP:LISTEN | sort -u)
pg14_before=$(lsof -nP -t -iTCP:55432 -sTCP:LISTEN | sort -u)
test -n "$pg16_before"
test -n "$pg14_before"

printf 'macos=%s\n' "$(sw_vers -productVersion)"
printf 'arch=%s\n' "$(uname -m)"
printf 'pg16_pid_before=%s\n' "$pg16_before"
printf 'pg14_pid_before=%s\n' "$pg14_before"

if [ ! -x "$node_home/bin/node" ]; then
    download_dir=$(mktemp -d "${TMPDIR:-/tmp}/sqlplus-node24.XXXXXX")
    trap 'rm -rf "$download_dir"' EXIT HUP INT TERM
    checksums="$download_dir/SHASUMS256.txt"
    archive_path="$download_dir/$node_archive"
    curl -fsSL "https://nodejs.org/dist/$node_version/SHASUMS256.txt" -o "$checksums"
    expected_hash=$(awk -v archive="$node_archive" '$2 == archive { print $1 }' "$checksums")
    test -n "$expected_hash"
    curl -fsSL "https://nodejs.org/dist/$node_version/$node_archive" -o "$archive_path"
    actual_hash=$(shasum -a 256 "$archive_path" | awk '{ print $1 }')
    test "$actual_hash" = "$expected_hash"
    mkdir -p "$node_home"
    tar -xzf "$archive_path" -C "$node_home" --strip-components=1
    printf 'node_archive_sha256=%s\n' "$actual_hash"
fi

if [ ! -x "$uv_bin" ]; then
    installer_dir=$(mktemp -d "${TMPDIR:-/tmp}/sqlplus-uv.XXXXXX")
    curl -fsSL https://astral.sh/uv/install.sh -o "$installer_dir/install.sh"
    UV_INSTALL_DIR="$HOME/.local/bin" sh "$installer_dir/install.sh"
fi

PATH="$node_home/bin:$HOME/.local/bin:$PATH"
export PATH

node --version
npm --version
uv --version
uv python install 3.13

cd "$script_dir/backend"
uv sync --no-build
SQLPLUS_PGPORT=5433 uv run pytest -q
uv run ruff format --check .
uv run ruff check .
uv run python --version
uv tree --depth 1

cd "$script_dir/frontend"
npm ci
printf 'typescript7_bins=%s\n' "$(ls node_modules/typescript/bin)"
printf 'typescript6_bins=%s\n' "$(ls node_modules/typescript6/bin)"
/usr/bin/time -p npm run build:ts7
/usr/bin/time -p npm run build:ts6
npm ls --depth=0

pg16_after=$(lsof -nP -t -iTCP:5433 -sTCP:LISTEN | sort -u)
pg14_after=$(lsof -nP -t -iTCP:55432 -sTCP:LISTEN | sort -u)
test "$pg16_after" = "$pg16_before"
test "$pg14_after" = "$pg14_before"
printf 'pg16_pid_after=%s\n' "$pg16_after"
printf 'pg14_pid_after=%s\n' "$pg14_after"
printf 'DONE status=0\n'
