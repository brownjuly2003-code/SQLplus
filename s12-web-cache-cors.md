# S12 — кэш и CORS ответов API (S12-WEB-01, часть 1)

Срез 2026-10-24 поверх `03dc95a`, без MyFlow. Остальное S12-WEB-01 — cookie
scope и XSS-корпус в браузере — следующий срез; production-раздача HTML —
S14a.

- [x] Какие ответы API несут `Cache-Control` и что получает чужой `Origin`.
- [x] `Cache-Control: no-store` на каждом response API.
- [x] RED на HEAD, мутации, весь API-набор.

## Находки

1. `Cache-Control: no-store` несли только ответы auth: login, csrf, logout,
   logout-all, смена и сброс пароля (`routes/auth.py`). Без заголовка
   оставались `GET /auth/me`, каталог, report, status run, admin-списки,
   потоки run (NDJSON) и export (CSV), конверты ошибок (401 неверного login,
   403, 404, 500) и health. Без явного запрета browser и shared cache вправе
   сохранить ответ: 200 и 404 эвристически кэшируемы (RFC 9111 §4.2.2), а
   cookie запросу shared cache не мешает. SPA обходила это только для своих
   запросов (`cache: 'no-store'` в `web/src/api/client.ts`); URL API,
   открытый во вкладке, history и proxy между browser и API под это не
   попадали. Строки результатов идут только в ответах POST, поэтому риск в
   первую очередь у GET: `/auth/me`, каталог, status run и admin-списки
   (logins, имена, connections, журнал runs).
2. CORS не включён, и тесты это теперь фиксируют: ни один ответ не несёт
   `Access-Control-*`, какой бы `Origin` ни назвал запрос; preflight
   `OPTIONS` — метод, которого нет в индексе, то есть `404 not_found` без
   `Allow`. Cross-site login через form `text/plain` закрыт строгим JSON
   (`application/json` обязателен, `test_auth_session.py`), остальные
   изменяющие запросы требуют `X-CSRF-Token`.

## Решение

Решение принял оркестратор: `Cache-Control: no-store` получает каждый
response API — одна строка в `TraceAccessMiddleware` рядом с CSP и nosniff,
включая ошибки и health. `Vary` не нужен: ответ с `no-store` не хранится.
Свои `NO_STORE` auth routes сохраняют.

## Исправление

- `api/src/sqlplus/app.py`: `TraceAccessMiddleware` ставит
  `Cache-Control: no-store`.
- Документы: `docs/API.md` (§Конвенции: `no-store` и отсутствие CORS),
  `docs/SECURITY.md` (реализованная часть SI-19, строка S12-WEB-01 в §10),
  `docs/specs/ui-shell.md` (requirement S12-WEB-01 с двумя scenarios),
  `plan.md`.

## Тесты

- `api/tests/test_security_headers_s12.py`: профиль ответа (health, 404,
  404 с `%0A`, 500 и NDJSON при трёх вариантах public origin) требует и
  `Cache-Control: no-store`. Новый тест: preflight на `/api/v1/auth/login` с
  чужим `Origin` — 404 `not_found` без `Allow` и без `Access-Control-*`;
  `GET /health/live` с чужим `Origin` — без `Access-Control-*`.
- `api/tests/test_web_profile_s12.py`, два теста на PostgreSQL 16: 23 запроса
  viewer и admin, каждый с `Origin: https://evil.example`, — me без session,
  неверный и верный login, me, csrf, каталог, report, run (NDJSON), status
  run, export (CSV), run без CSRF (403 `csrf`), неизвестный report (404),
  admin-список от имени viewer (403 `denied`), preflight run (404), login
  admin, шесть admin- и author-списков, health live и ready. Первый тест
  требует `no-store` у каждого ответа, второй — ни одного `Access-Control-*`.

## Проверки 2026-10-24

- RED на iMac: HEAD `03dc95a` с тестами — 16 failed (15 случаев профиля и
  тест `no-store`: без заголовка 20 ответов из 23, все, кроме login viewer,
  csrf и login admin); оба теста CORS прошли.
- GREEN на iMac: оба модуля с `test_auth_session.py`,
  `test_auth_reset_s2b3.py`, `test_health.py`, `test_errors.py`,
  `test_endpoint_stubs.py` и `test_uvicorn_logging.py` — 209 passed, exit 0,
  72 с.
- Мутации в клонах (`IMAC_E2E_TREE`), все шесть убиты:
  - без `Cache-Control` и `no-cache` вместо `no-store` — 15 случаев профиля и
    тест `no-store`;
  - `no-store` только для статуса ниже 400 — девять случаев профиля (404,
    404 с `%0A`, 500) и тест `no-store`;
  - `no-store` не для NDJSON и CSV — три случая NDJSON и тест `no-store`;
  - `CORSMiddleware` с `allow_origins=["*"]` и отражение `Origin` с
    `Access-Control-Allow-Credentials: true` — оба теста CORS.
- Весь API-набор на iMac — 1735 passed и 1 skipped (`test_loop.py`,
  Windows-only), exit 0, 913 с.
- Windows: корневые тесты — 255 passed и 1 skipped; `ruff check .`,
  `ruff format --check .`, `git diff --check`, `tools/api_index.py --check`
  (51 endpoint, 21 класс ошибок) и `tools/web_gate.py static` (tsc, Prettier,
  `api:check` — OpenAPI не изменился) — без замечаний; `test_loop.py` —
  1 passed.
- Не запускались: браузерный набор и `tools/web_gate.py build` (web не
  менялся; SPA и так запрашивает API с `cache: 'no-store'`),
  `tools/ddl_check.py` (схема `assist` не менялась).
- Позже, 2026-10-25 ([s12-web-xss.md](s12-web-xss.md)): весь браузерный
  набор показал, что с `no-store` Chromium не отдаёт DevTools тело потока
  NDJSON из нескольких chunk и отмечает дочитанный поток Preview как
  `ERR_ABORTED` — двенадцать тестов падали или висели. Приложение не
  затронуто; тесты читают запись потока в странице.

## Границы

- Профиль HTML shell (CSP без inline и eval, HSTS с `includeSubDomains`,
  `Referrer-Policy: no-referrer`) задан только для `vite preview`
  (`web/vite.config.ts`); production-раздачу HTML и её заголовки задаёт S14a.
  HSTS API (`max-age=31536000` без `includeSubDomains`) и HTML расходятся;
  browser хранит политику последнего полученного заголовка, поэтому при
  раздаче с одного host её надо свести в одну — решение S14a.
- `no-store` не убирает данные из памяти открытой страницы; очистку данных
  SPA при logout проверяет S12-DISC-01b.
- Cookie scope (префикс `__Host-`) и XSS-корпус metadata и error strings в
  браузере — следующий срез S12-WEB-01.
