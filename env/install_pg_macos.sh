#!/usr/bin/env bash
# Idempotent PostgreSQL 16 cluster for SQLplus on macOS (Postgres.app).
# NEVER stop, restart, reconfigure or upgrade PostgreSQL 14. Do not touch
# /Applications/PostgreSQL 14, its data dir, pg_hba, or any process this
# script did not start (including ~/atv2).
set -euo pipefail
# macOS /bin/bash is 3.2: set -e is NOT inherited by $(...). Functions used
# in command substitution must return 1 on error; callers check the status.

PINNED_URL="https://github.com/PostgresApp/PostgresApp/releases/download/v2.9.6/Postgres-2.9.6-16.dmg"
DMG_NAME="Postgres-2.9.6-16.dmg"
DMG_PATH="${TMPDIR:-/tmp}/${DMG_NAME}"
EXPECTED_SHA256="2689dc64d6a02e0a66e4585616919060d8fbf5bb06886fccc05b7f87638bf081"
EXPECTED_SIZE="112949293"
CLUSTER_DIR_NAME="var-16-sqlplus"
DATA_DIR="${HOME}/Library/Application Support/Postgres/${CLUSTER_DIR_NAME}"
PREFERRED_PORT="5433"
SUPERUSER="postgres"
APP_NAME="Postgres.app"

log() { printf '[sqlplus-pg] %s\n' "$*" >&2; }

# hdiutil mount for install_app (that function runs inside $(...)).
SQLPLUS_MOUNTPOINT=""
_sqlplus_umount() {
  if [[ -n "${SQLPLUS_MOUNTPOINT:-}" ]]; then
    hdiutil detach "$SQLPLUS_MOUNTPOINT" -quiet -force >&2 || true
    rmdir "$SQLPLUS_MOUNTPOINT" >&2 || true
    SQLPLUS_MOUNTPOINT=""
  fi
}

gen_pw() {
  local pw
  pw="$(LC_ALL=C tr -dc 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789' </dev/urandom | head -c 21 || true)"
  printf 'Ab2%s' "$pw"
}

port_in_use() {
  lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1
}

log_existing_postgres() {
  log "existing postgres listeners (must keep):"
  lsof -nP -iTCP -sTCP:LISTEN 2>/dev/null | grep -i postgres || log "(none matched grep postgres)"
}

read_conf_port() {
  local conf="$1"
  awk '
    /^[[:space:]]*port[[:space:]]*=/ {
      gsub(/#.*/,"")
      gsub(/[[:space:]]/,"")
      split($0, a, "=")
      print a[2]
      exit
    }
  ' "$conf"
}

choose_port() {
  if [[ -f "${DATA_DIR}/postgresql.conf" ]]; then
    local configured
    configured="$(read_conf_port "${DATA_DIR}/postgresql.conf" || true)"
    if [[ -n "${configured:-}" ]]; then
      printf '%s\n' "$configured"
      return
    fi
  fi
  local p
  for p in "$PREFERRED_PORT" 5434 5435 5436 5437; do
    if ! port_in_use "$p"; then
      printf '%s\n' "$p"
      return
    fi
  done
  log "ERROR: no free TCP port in ${PREFERRED_PORT}-5437"
  exit 1
}

find_app() {
  if [[ -x "/Applications/${APP_NAME}/Contents/Versions/16/bin/initdb" ]]; then
    printf '%s\n' "/Applications/${APP_NAME}"
    return
  fi
  if [[ -x "${HOME}/Applications/${APP_NAME}/Contents/Versions/16/bin/initdb" ]]; then
    printf '%s\n' "${HOME}/Applications/${APP_NAME}"
    return
  fi
  printf ''
}

bin_dir_of() {
  local app="$1"
  if [[ -x "${app}/Contents/Versions/16/bin/initdb" ]]; then
    printf '%s\n' "${app}/Contents/Versions/16/bin"
    return
  fi
  if [[ -x "${app}/Contents/Versions/latest/bin/initdb" ]]; then
    printf '%s\n' "${app}/Contents/Versions/latest/bin"
    return
  fi
  printf ''
}

download_dmg() {
  if [[ -s "$DMG_PATH" ]]; then
    log "DMG already present: $DMG_PATH"
  else
    log "downloading $PINNED_URL"
    curl -L --fail --retry 3 --retry-delay 2 -o "$DMG_PATH" "$PINNED_URL" || {
      log "ERROR: curl failed for $PINNED_URL"
      return 1
    }
  fi
  local sha size
  size="$(wc -c < "$DMG_PATH" | tr -d ' ')" || return 1
  sha="$(shasum -a 256 "$DMG_PATH" | awk '{print $1}')" || return 1
  log "DMG size: $size bytes"
  log "SHA-256: $sha"
  if [[ "$size" != "$EXPECTED_SIZE" ]]; then
    log "ERROR: DMG size $size != expected $EXPECTED_SIZE"
    return 1
  fi
  if [[ "$sha" != "$EXPECTED_SHA256" ]]; then
    log "ERROR: DMG SHA-256 mismatch"
    return 1
  fi
}

install_app() {
  local existing
  existing="$(find_app)" || return 1
  if [[ -n "$existing" ]]; then
    log "Postgres.app with PG16 already at $existing"
    printf '%s\n' "$existing"
    return 0
  fi
  download_dmg || return 1

  SQLPLUS_MOUNTPOINT="$(mktemp -d "${TMPDIR:-/tmp}/sqlplus-dmg.XXXXXX")" || return 1
  trap '_sqlplus_umount' EXIT
  if ! hdiutil attach "$DMG_PATH" -nobrowse -readonly -mountpoint "$SQLPLUS_MOUNTPOINT" >&2; then
    log "ERROR: hdiutil attach failed"
    return 1
  fi
  local src
  src="$(find "$SQLPLUS_MOUNTPOINT" -maxdepth 2 -name "$APP_NAME" -type d | head -n 1 || true)"
  if [[ -z "$src" ]]; then
    log "ERROR: $APP_NAME not found in DMG"
    return 1
  fi
  local dest_parent="/Applications"
  local dest="${dest_parent}/${APP_NAME}"
  if [[ ! -w "$dest_parent" ]] || ! cp -R "$src" "$dest_parent/" 2>/dev/null; then
    dest_parent="${HOME}/Applications"
    mkdir -p "$dest_parent" || return 1
    dest="${dest_parent}/${APP_NAME}"
    rm -rf "$dest"
    if ! cp -R "$src" "$dest_parent/" >&2; then
      log "ERROR: copy $APP_NAME failed"
      return 1
    fi
  fi
  xattr -dr com.apple.quarantine "$dest" >&2 || true
  log "installed $dest"
  _sqlplus_umount
  trap - EXIT
  printf '%s\n' "$dest"
}

read_pgpass() {
  local host="$1" port="$2" db="$3" user="$4"
  local file="${HOME}/.pgpass"
  [[ -f "$file" ]] || return 0
  local prefix="${host}:${port}:${db}:${user}:"
  local line
  while IFS= read -r line || [[ -n "$line" ]]; do
    case "$line" in
      "${prefix}"*)
        printf '%s\n' "${line#"$prefix"}"
        return 0
        ;;
    esac
  done < "$file"
}

upsert_pgpass() {
  local host="$1" port="$2" db="$3" user="$4" pw="$5"
  local file="${HOME}/.pgpass"
  local tmp
  tmp="$(mktemp "${TMPDIR:-/tmp}/sqlplus-pgpass.XXXXXX")"
  chmod 600 "$tmp"
  touch "$file"
  chmod 600 "$file"
  local prefix="${host}:${port}:${db}:${user}:"
  local line
  while IFS= read -r line || [[ -n "$line" ]]; do
    case "$line" in
      "${prefix}"*) ;;
      *) printf '%s\n' "$line" >> "$tmp" ;;
    esac
  done < "$file"
  printf '%s%s\n' "$prefix" "$pw" >> "$tmp"
  mv "$tmp" "$file"
  chmod 600 "$file"
}

save_pgpass() {
  local port="$1" super_pw="$2" assist_pw="$3" ro_pw="$4"
  local host
  for host in localhost 127.0.0.1; do
    upsert_pgpass "$host" "$port" "*" "$SUPERUSER" "$super_pw"
    upsert_pgpass "$host" "$port" "assist" "assist_app" "$assist_pw"
    upsert_pgpass "$host" "$port" "northwind" "northwind_ro" "$ro_pw"
  done
  log "pgpass merged into $HOME/.pgpass (chmod 600, not printed)"
}

ensure_cluster() {
  local bin="$1"
  local port="$2"
  local super_pw="$3"
  if [[ -f "${DATA_DIR}/PG_VERSION" ]]; then
    log "cluster already exists at $DATA_DIR"
    return
  fi
  mkdir -p "$(dirname "$DATA_DIR")"
  local pwfile initdb_ok
  pwfile="$(mktemp "${TMPDIR:-/tmp}/sqlplus-pw.XXXXXX")"
  chmod 600 "$pwfile"
  printf '%s' "$super_pw" > "$pwfile"
  # bash 3.2 + set -e: a failing command not in `if` would skip rm -f.
  # Keep --pwfile out of $TMPDIR on every path (success, initdb fail, missing binary).
  initdb_ok=0
  if "${bin}/initdb" \
    --auth=scram-sha-256 \
    --encoding=UTF8 \
    --locale=en_US.UTF-8 \
    --username="$SUPERUSER" \
    --pwfile="$pwfile" \
    -D "$DATA_DIR"
  then
    initdb_ok=1
  fi
  rm -f "$pwfile"
  if [[ "$initdb_ok" -ne 1 ]]; then
    log "ERROR: initdb failed for $DATA_DIR"
    return 1
  fi
  {
    printf '\n# SQLplus isolated cluster (do not share with Postgres.app GUI defaults)\n'
    printf 'port = %s\n' "$port"
    printf "listen_addresses = 'localhost'\n"
    printf "unix_socket_directories = '/tmp'\n"
    printf "password_encryption = scram-sha-256\n"
  } >> "${DATA_DIR}/postgresql.conf"
  log "initdb completed in $DATA_DIR port $port"
}

ensure_running() {
  local bin="$1"
  if "${bin}/pg_ctl" -D "$DATA_DIR" status >/dev/null 2>&1; then
    log "cluster already running"
    return
  fi
  "${bin}/pg_ctl" -D "$DATA_DIR" -l "${DATA_DIR}/server.log" -w start
  log "started cluster with pg_ctl"
}

wait_ready() {
  local bin="$1" port="$2"
  local i
  for i in $(seq 1 60); do
    if "${bin}/pg_isready" -h localhost -p "$port" -U "$SUPERUSER" >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  log "ERROR: pg_isready failed for localhost:$port"
  exit 1
}

main() {
  log_existing_postgres
  local app bin port super_pw assist_pw ro_pw existing_super
  app="$(install_app)" || {
    log "ERROR: install_app failed"
    exit 1
  }
  if [[ -z "$app" || "$app" == *$'\n'* || "$app" != /* ]]; then
    log "ERROR: install_app returned unexpected path: $app"
    exit 1
  fi
  bin="$(bin_dir_of "$app")" || {
    log "ERROR: bin_dir_of failed"
    exit 1
  }
  if [[ -z "$bin" ]]; then
    log "ERROR: PG16 binaries not found under $app"
    exit 1
  fi
  port="$(choose_port)" || {
    log "ERROR: choose_port failed"
    exit 1
  }
  log "using port $port data dir $DATA_DIR"
  existing_super="$(read_pgpass localhost "$port" "*" "$SUPERUSER" || true)"
  if [[ -f "${DATA_DIR}/PG_VERSION" ]]; then
    if [[ -z "${existing_super:-}" ]]; then
      log "ERROR: cluster already exists at ${DATA_DIR} but ~/.pgpass has no ${SUPERUSER} entry for localhost:${port}"
      log "ERROR: restore the ~/.pgpass line for localhost:${port}:*:${SUPERUSER}, or remove the SQLplus data dir ${DATA_DIR} (never the PostgreSQL 14 data dir)"
      exit 1
    fi
    super_pw="$existing_super"
  elif [[ -n "${existing_super:-}" ]]; then
    super_pw="$existing_super"
  else
    super_pw="$(gen_pw)"
  fi
  assist_pw="$(read_pgpass localhost "$port" "assist" "assist_app" || true)"
  if [[ -z "${assist_pw:-}" ]]; then
    assist_pw="$(gen_pw)"
  fi
  ro_pw="$(read_pgpass localhost "$port" "northwind" "northwind_ro" || true)"
  if [[ -z "${ro_pw:-}" ]]; then
    ro_pw="$(gen_pw)"
  fi
  # Persist before initdb: if pg_ctl/pg_isready then fail, a re-run reuses the same password.
  save_pgpass "$port" "$super_pw" "$assist_pw" "$ro_pw"
  ensure_cluster "$bin" "$port" "$super_pw"
  ensure_running "$bin"
  wait_ready "$bin" "$port"
  log "Postgres.app 16 cluster ready on localhost:${port}"
  log_existing_postgres
}

main "$@"
