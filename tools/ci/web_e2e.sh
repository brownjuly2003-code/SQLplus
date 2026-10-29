#!/usr/bin/env bash
# CI (S14b2): the browser suite, prepared as .myflow/orchestrator/imac_e2e.sh
# prepares it on the iMac: npm ci, Playwright's Chromium, the api
# environment, the build, the cleanup of an interrupted run, then
# `playwright test` with the webServer entries of web/playwright.config.ts
# (the API fixture on 127.0.0.1:8765 and the Vite preview on localhost:4173).
#
# The config sets headless: false and pins no browser channel:
# devices['Desktop Chrome'] is Playwright's own Chromium, the one
# `playwright install chromium` fetches. Without a display it runs under
# Xvfb. The PostgreSQL service must be ready (tools/ci/pg_service.py). The
# API fixture generates SQLPLUS_SECRET_KEY for each run, so nothing secret
# lives here. Arguments go to `playwright test`.
set -euo pipefail

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
mkdir -p "$root/.tmp"
cd "$root/web"
npm ci --no-audit --no-fund
# Chromium and the system libraries it needs (apt through sudo).
npx playwright install --with-deps chromium
uv sync --directory "$root/api" --frozen
npm run build
# The Vite preview serves the build; the web root mode of the harness
# (--web-root, sqlplus serve without the preview) is not part of CI.
unset SQLPLUS_WEB_URL SQLPLUS_WEB_ROOT SQLPLUS_UPDATE_SCREENSHOTS SQLPLUS_UPDATE_EVIDENCE
# Drop the sqlplus_test_* databases an interrupted run left behind.
node scripts/e2e-api.mjs --cleanup
exec xvfb-run --auto-servernum --server-args="-screen 0 1920x1080x24" npx playwright test "$@"
