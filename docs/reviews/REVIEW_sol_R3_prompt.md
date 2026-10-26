<task>
R3-ревью безопасности SQLplus (FastAPI + React, PostgreSQL), конец среза S12 «Security audit».
Репозиторий — текущая папка. Диапазон: `git diff c568338..151a74f` (merge-base с `origin/main` .. HEAD, 43 коммита: конец S10 и весь S12).

Ищи уязвимости, которые реально эксплуатируются в этом коде: обход авторизации и ACL, IDOR, утечка секретов и данных, CSRF, XSS, SQL-инъекции и обход SQL-валидации, side effects на target PostgreSQL, SSRF и утечка token extension, атаки на session и reset links, cache и CORS, supply chain в CI-скриптах.

Код для чтения (около 10 тыс. добавленных строк):
- `api/src/sqlplus/` — особенно `routes/admin.py`, `routes/admin_extensions.py`, `routes/admin_runs.py`, `routes/run.py`, `routes/auth.py`, `routes/extensions.py`, `routes/extension_guard.py`, `routes/retention.py`, `routes/export.py`, `routes/authoring.py`, `execution/stream.py`, `execution/target.py`, `report_access.py`, `report_publish.py`, `report_seal.py`, `targets.py`, `sessions.py`, `reset_tokens.py`, `users.py`, `config.py`, `secrets.py`, `sqlcheck.py`, `app.py`, `alembic/versions/0002_reset_epoch.py`, `alembic/versions/0003_connection_env_var.py`;
- `web/src/` без `api/generated.ts` — особенно `api/client.ts`, `router.tsx`, `pages/admin-*.tsx`, `pages/report.tsx`, `pages/history.tsx`, `components/report-grid.tsx`, `components/report-export.tsx`, `lib/style-singleton.ts`;
- `tools/supply_check.py`, `tools/supply_pins.py`, `.github/workflows/supply-snapshot.yml`, `web/vite.config.ts`.

Threat model и контракты: `docs/SECURITY.md` (§4 инварианты, §5 auth и sessions, §6 disclosure, §7 негативные проверки, §9 границы v1 и residual risk). Ошибки и коды ответов — `docs/API.md`, исполнение — `docs/EXEC_PIPELINE.md`. Файлы большие: ищи по ним `rg`, не читай целиком.
</task>

<context>
Первый проход R3 (`/security-review`, Claude Opus) находок с уверенностью выше 80 % не нашёл. Одно наблюдение он передал тебе:
`api/src/sqlplus/execution/stream.py` около строки 52 — formula guard CSV ставит apostrophe только перед `=`, `+`, `-`, `@` (так в `docs/API.md`), ведущие TAB и CR, которые перечисляет OWASP CSV Injection, не экранирует. Дай своё мнение: это находка и какой severity, или нет, и почему.

Предыдущее ревью 2026-10-24 нашло 10 проблем, все закрыты коммитами диапазона. Не повторяй их, если код их закрывает: `env_var` connection на чужую переменную процесса, secret при смене host или port, `require_auth` target, `DISCARD ALL` и `dblink`/`postgres_fdw`, slug oracle viewer, link на невидимый report, token extension при смене origin, ротация CSRF cross-site навигацией, `404` чужого trace.
</context>

<grounding_rules>
- Каждая находка — с `путь:строка` из текущего кода и конкретным сценарием: кто атакующий (роль из `docs/SECURITY.md` §1.2), какой запрос он шлёт, что получает.
- Residual risk, записанный в `docs/SECURITY.md` как принятый, находкой не считается, если код ему соответствует. Если код делает меньше, чем там написано, — это находка.
- Гипотезу без подтверждения в коде помечай «гипотеза» и не ставь ей high.
- Не считай находкой: отсутствие rate limiting вне login, DoS, теоретические атаки без пути в этом коде, стиль, тесты.
</grounding_rules>

<dig_deeper_nudge>
Проверь стыки: что приходит из URL, query string, заголовков и тела в SQL, в логи, в CSV, в ответы ошибок; кто может вызвать admin-эндпоинт без роли admin; где проверка ACL идёт после побочного эффекта; где сравнение строк (origin, cookie name, slug) можно обойти регистром, Unicode или кодированием; что видит пользователь после потери права или деактивации; что делает web-клиент с `message_key` и данными сервера.
</dig_deeper_nudge>

<action_safety>
- Только чтение. Ничего не меняй, не создавай файлов, не делай `git commit`, `git checkout`, `git stash`.
- Можно: `git diff`, `git log`, `git show`, `rg`, чтение файлов. Тесты, сервер, базы и сетевые запросы не запускай.
- Не открывай `env/`, `archive/`, `.myflow/`, `.claude/`, `.tools/`, `.tmp/`, `HANDOFF.md` и папки вне репозитория.
</action_safety>

<structured_output_contract>
Ответ на русском, Markdown, без вступления:

## Вердикт
Одна-две строки: есть ли high; число находок по severity.

## Находки
По каждой, от high к low:
### N. Заголовок (high | medium | low, уверенность в процентах)
- Где: `путь:строка`
- Сценарий: атакующий, запрос, результат
- Почему это не принятый residual: ссылка на раздел `docs/SECURITY.md` или «не описан»
- Исправление: одна-три строки

## CSV formula guard
Мнение по TAB и CR с обоснованием.

## Проверено без находок
Список областей, которые ты прочитал, по одной строке.
</structured_output_contract>
