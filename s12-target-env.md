# S12 — имя переменной `env` и secret при смене endpoint (S12-TARGET-06)

Срез 2026-10-25 поверх `793cf09`, без MyFlow. Находки 1 и 2 ревью
2026-10-24 — [s12-review-2026-10-24.md](s12-review-2026-10-24.md); cleartext
и вход без пароля закрыл S12-TARGET-05 ([s12-target-auth.md](s12-target-auth.md)).
Веб-часть написал агент в worktree `agent-a3eedf439d9c1efae` по контракту
ревью и перенесена патчем.

- [x] Правило имени `env` в API, в `resolve_password` и в БД.
- [x] Secret в том же PATCH, что новый host или port.
- [x] Переименование env в фикстурах и тестах, форма connection.
- [x] RED на HEAD, мутации, весь API-набор, браузерные спеки connections.

## Находки

1. `env_var` принимал любое имя вида `[A-Z_][A-Z0-9_]{0,127}`, то есть любую
   переменную процесса API: `SQLPLUS_SECRET_KEY`, `SQLPLUS_DATABASE_URL`,
   `PGPASSWORD`. После S12-TARGET-05 значение не уходит открытым текстом, но
   сервер admin получает обмен SCRAM с этим значением и может подбирать его
   offline, а ответ test различает заданную и незаданную переменную.
2. PATCH host или port без secret оставлял сохранённый secret, и следующий
   test, audit или run отдавал его новому endpoint.
3. Строки, сохранённые до среза, могут называть любую переменную; запрет
   только на запись их не закрывает.
4. Фикстуры и тесты называли переменные без префикса (`S2C1_TARGET_PASSWORD`,
   `SQLPLUS_E2E_TARGET_PASSWORD` и ещё 14 имён).

## Решение

Контракт — из ревью 2026-10-24 (оркестратор). Одно отступление: в БД
вместо `CHECK … NOT VALID` — триггер.

- Имя — `fullmatch` `SQLPLUS_TARGET_PASSWORD_[A-Z0-9_]+`, не длиннее 128
  символов; хвостовой `\n`, который пропустил бы `$`, отвергается. Create и
  PATCH с другим именем — `400 invalid_request`, `request.invalid`, имя в
  ответе не повторяется, ничего не записано.
- `resolve_password` проверяет имя до чтения окружения: строка со старым
  именем — `SecretsUnavailable`, test и audit — `503 secrets.unavailable`,
  run — `connection`. Rename и deactivate такой строки проходят, PATCH secret
  её исправляет.
- Триггер `connection_env_var_trg` (ревизия `0003`) отвергает с `23514` запись
  `secret_provider` или `secret_payload`, после которой provider `env`
  называет другую переменную. PostgreSQL проверяет CHECK, даже `NOT VALID`, на
  каждой новой версии строки, поэтому строку со старым именем нельзя было бы
  переименовать или деактивировать без нового secret. Триггер срабатывает
  только на `UPDATE OF secret_provider, secret_payload`.
- PATCH, где host или port отличается от сохранённого, без пары
  `secret_provider` + `secret` — `400 invalid_request`,
  `connection.secret_required`, ни одно поле тела не записано. Порядок: 404,
  TLS (`connection.tls_required`), secret, конфликт имени. Прежнее значение —
  не смена. PATCH не обращается к target и не проверяет, что переменная
  задана.
- Веб: поле `env` с `pattern` и `maxLength=128` и подсказкой; смена host или
  port без «Заменить секрет» открывает поле секрета и показывает
  `connection.secret_required` до запроса.

## Исправление

- `api/src/sqlplus/targets.py`: `env_var_allowed`, проверка в
  `resolve_password` до `os.environ`.
- `api/src/sqlplus/routes/admin.py`: валидатор secret через
  `env_var_allowed`; `connection.secret_required` в PATCH.
- `api/src/sqlplus/alembic/versions/0003_connection_env_var.py`: функция и
  триггер; `docs/DATA_MODEL.md` — тот же DDL, правило, пункт 9 и четыре
  sql-test (чужое имя, один префикс, 129 символов, перезапись secret старой
  строки после её rename).
- `tests/test_s2a2_migration_static.py`: ревизия `0003`, проверка `CREATE
  FUNCTION` и `CREATE TRIGGER` по документу.
- Переименование env: 49 замен в 33 файлах `api/tests` и `web/tests`
  (`SQLPLUS_E2E_TARGET_PASSWORD` → `SQLPLUS_TARGET_PASSWORD_E2E` и т. д.);
  `--new-key-env` ротации master key не тронуто.
- PATCH host или port в `test_admin_connections_s2c3.py`,
  `test_target_grants_s12.py`, `test_target_tls_s12.py` — вместе с secret;
  порт строки до S12-TARGET-01 без secret — теперь `400`.
- Веб: `web/src/lib/messages.ts`, `web/src/pages/admin-connections.tsx`,
  `web/tests/admin-connections-endpoint.spec.ts`.
- Документы: `docs/API.md`, `docs/specs/connections.md` (requirement
  S12-TARGET-06, правки create, runtime, S12-TARGET-01 и -03),
  `docs/SECURITY.md` (блок среза, SI-14, §10), `docs/SCREENS.md`,
  `api/README.md`, `web/README.md`, `plan.md`.

## Тесты

`api/tests/test_target_env_s12.py`, 25 случаев:

- 3 допустимых имени, включая 128 символов, и 13 чужих: три переменные
  процесса, имя до среза, один префикс, строчные буквы, лишний символ
  спереди, `-`, `Ä`, пробел, хвостовой `\n`, 129 символов;
- сохранённое чужое имя: окружение не прочитано (FALSE-REJECT CONTROL — имя
  с префиксом прочитано); test, audit и lease к double, который просит
  cleartext, не подключаются;
- create и PATCH с каждым чужим именем — `400` без записи, 128 символов —
  `201`;
- 5 тел PATCH с новым host или port без secret — `400` без записи; удалённый
  host — сначала TLS; прежние значения — `200` и прежний audit; другие
  connect-поля — `200` и пустой audit; с secret `local_aead` и `env` на
  незаданную переменную — `200`; заглушки и счётчик connect не тронуты;
- строка со старым именем: test и audit — `503 secrets.unavailable`, lease —
  `SecretsUnavailable` без connect, rename и deactivate — `200`, новое имя —
  `200`;
- ревизия: строка `0002` со старым именем переживает upgrade и rename, INSERT
  и перезапись `secret_payload` — `CheckViolation` триггера.

`web/tests/admin-connections-endpoint.spec.ts`, 3 случая: форма просит
секрет при смене порта, API отказывает host и port без secret, API правило
имени.

## Проверки 2026-10-25

- iMac, PostgreSQL 16, focused: `test_target_env_s12.py`,
  `test_target_tls_s12.py`, `test_target_grants_s12.py`,
  `test_admin_connections_s2c3.py`, `test_migrations.py`,
  `test_targets_s2c2.py` — 157 passed.
- RED на HEAD с новым файлом — 25 failed: 16 без `env_var_allowed`, create и
  PATCH — `200` вместо `400`, lease и test подключались к double, ревизии нет.
- Мутации, 16 из 16 убиты (каждая — отдельное дерево на iMac):
  - правило имени: прежний regex — 13 failed; строчные буквы, `$` вместо
    `fullmatch`, без предела длины — по 2 failed; прежний regex только в
    валидаторе API — create и PATCH (триггер отвечает не `400`);
  - сохранённая строка: `resolve_password` без проверки имени — 6 failed;
    чтение окружения до проверки — 2 failed;
  - endpoint: без `connection.secret_required` — 2 failed (новый тест и
    строка до S12-TARGET-01); прежнее значение как смена, только host,
    только port, secret не учитывается — по 1 failed;
  - триггер (ревизия и документ вместе): прежнее правило и только INSERT —
    sql-test и тест ревизии; без предела длины — sql-test длины; на любой
    UPDATE — ещё rename старой строки через API.
- Весь API-набор на iMac — 1793 passed и 1 skipped за 859 с.
- Браузер на iMac: `admin-connections-endpoint.spec.ts`,
  `admin-connections.spec.ts`, `admin-acceptance.spec.ts` — 16 passed. Весь
  браузерный набор (фикстуры переименованы) — вместе с XSS-корпусом.
- Windows:
  - `ruff check` и `ruff format --check` (187 files), `git diff --check`;
  - `tools/api_index.py --check` — 51 endpoints, 21 error classes;
  - корневые тесты — 255 passed и 1 skipped, в том числе покрытие specs;
  - `test_loop.py` — 1 passed;
  - `web_gate.py static` — exit 0.

## Границы

- Admin может назвать любую переменную с префиксом в новой connection на свой
  host. Такой сервер получает только обмен SCRAM и может подбирать слабый
  пароль offline, поэтому пароли target в переменных — длинные случайные.
- Ответ test по-прежнему различает заданную и незаданную переменную с
  префиксом; имя переменной — не secret.
- Строки со старым именем не исправляются сами: admin меняет их secret.
