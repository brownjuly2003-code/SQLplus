# S10 — сервер журнала запусков

Состояние на 2026-10-22: сервер журнала реализован и проверен.
HEAD — `3e96664`; изменения локальные, без commit/push.
Прежние users/connections сохранены; работа вне MyFlow, `.myflow/` не менялся.

## Реализация

- `GET /api/v1/admin/runs` требует admin до проверки query.
- Независимые фильтры user/report/connection, status/error_class/completeness,
  exact trace и UTC-полуинтервал `[started_from, started_to)`.
  Unknown/duplicate/invalid query и reversed interval дают 400.
- D11 keyset по `started_at DESC, trace_id DESC`, limit 1..100, default 50.
  Timestamp фильтра нормализуется до microseconds. В opaque cursor UUID
  хранится как unsigned integer + 1: сохраняется порядок и допустим UUID=0.
  Подмена, другой endpoint/filters и неверный timestamp/UUID key дают 400.
- DTO содержит только RunStatus + nullable user_login/report_slug/connection_name.
  Preview находит report через draft, view/drill/export — через revision.
  Ext без report/connection остаётся виден. Целевые БД журнал не открывает.
- Добавлены `routes/admin_runs.py`, API-тесты; существующий admin router
  подключает handler и OpenAPI response model. Generated web types обновлены
  штатным генератором. Общий cursor helper и схемы БД не менялись.

## Проверки

- RED на iMac до реализации: пустой журнал дал 501 вместо 200, exit 1.
- После реализации iMac: `pytest -q tests/test_admin_runs_s10.py
  tests/test_admin_users_s10.py tests/test_admin_connections_s2c3.py
  tests/test_endpoint_stubs.py tests/test_openapi_diff.py ../tests` —
  **407 passed, 1 skipped**, 100.50 с, `SQLPLUS_S10_EXIT=0`.
  Лог: `.tmp/s10-runs-api-green.log`.
- Проверены все фильтры и их комбинация, границы времени, порядок при
  одинаковом времени, крайние UUID, вставка новой строки между страницами,
  cursor tampering/mismatch, limits, DTO против GET status, secret sentinels,
  отсутствие target connections при чтении, реальные run/timeout/reaper.
- Windows: scoped Ruff check/format; `python tools/web_gate.py static` —
  TypeScript, Prettier и соответствие OpenAPI прошли, exit 0.
- После правок документации: `pytest -q tests/test_specs_coverage.py
  tests/test_api_index.py` — **17 passed**, exit 0 (без БД).
- Два прохода self-review; `git diff --check` прошёл.
- Runner завершён, собственный PG16 остановлен, PG14 listener не изменился.
  API-проверка среза: 2 попытки (RED и GREEN); зелёный набор не повторялся.
  Осталось прежнее предупреждение Starlette о deprecated AnyIO alias.

## Следующая работа и границы

Следующий срез — UI `/admin/runs`: URL-фильтры, список, detail через
`GET /api/v1/runs/{trace_id}`, состояния ошибок/пустого результата,
keyboard/mobile/axe и приёмка через браузер. Сделан 2026-10-23 —
[s10-runs-ui.md](s10-runs-ui.md).
После него — расширения и retention; общий DoD S10 открыт.
Полные API/Playwright-наборы здесь не запускались; UI не менялся.
M-MEM-EXPORT на ×1M остаётся S13/S15.

Runner: `.tmp/s10-users-run.ps1 -Mode api|e2e -Specs ... [-Screenshots]`.
Тесты с БД — на iMac, API/E2E последовательно; SSH держится до exit marker.
Ограничения по остановленному hh-боту сохранены в `s10-connections.md`;
в этом срезе бот и чужие процессы не менялись.
