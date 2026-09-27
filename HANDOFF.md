# HANDOFF — SQLplus

Обновлено 2026-09-27. Владелец попросил поставить точку («поставь точку,
где логично, и обнови доку»), и сессия остановлена посреди S3b3. Место
остановки — сразу после ремонта 3. Быстрый гейт после него упал от
нагрузки машины; оркестратор проверила, что это не регрессия.

Состояние:
- S3b2 закрыт коммитом `5e32aed` 26.09, push сделан. Закрыто 30 задач,
  открыты три: S3b3–S3b5.
- S3b3 открыт:
  - фаза EXECUTING_SLICE, repair pass 3 применён (1 из 1);
  - попытка 2 из 4 (`limits.per_task_attempts`).

  Работа писателя лежит в рабочем дереве без коммита:
  - `api/src/sqlplus/asyncutil.py` (новый);
  - `api/src/sqlplus/execution/admission.py` и `stream.py` (новые);
  - `api/src/sqlplus/execution/__init__.py`, `runs.py`, `target.py`;
  - `api/src/sqlplus/targets.py`;
  - `api/tests/test_execution_s3b3.py` (новый);
  - `docs/specs/execution.md`.

  Эти файлы не коммитить, не stash'ить и не откатывать: дерево слайса ведёт
  контроллер.
- Последний быстрый гейт (08:54) — RED.
  - 7 тестов пула в `test_targets_s2c2.py` получили `TargetQueueTimeout`.
  - На старте гейта CPU был занят на 61%: шли чужие прогоны MyFlow
    (`done T-24`, `writer S-65`) и pytest другого проекта.
  - Шаг focused шёл 380 с вместо 64.

  Проверка оркестратора на том же дереве:
  - 12 тестов этих функций отдельно — passed за 21 с;
  - `test_execution_s3b3.py` и `test_targets_s2c2.py` одним процессом —
    85 passed за 68 с, утёкших backend'ов нет.

  Гейт после ремонта 2 был зелёным: 233 passed.
- Бюджет прогона — 30 млн billable-токенов, его назначил владелец.
  Потрачено 19,6 млн. `next` откажет на 80% (24 млн). Поднять бюджет может
  только владелец.

27.09 владелец:
- GLM недоступен;
- GitHub Actions недоступен до октября, доказательство — только локальный
  `gate --full`;
- WSL и Docker на Windows не разворачивать, для этого есть iMac;
- решения, коммиты и push — на оркестраторе.

Писатель — `sol-high`: gpt-6-sol через Codex companion, с v2.4.11 он
заменил terra. Ревьюер — `codex`. Detail-файлы и решения S3b3–S3b5 лежат
в `.myflow/orchestrator/`, вне Git.

## Как продолжить

Команды — из `D:\SQLplus`, `MF = python C:/Users/uedom/.claude/skills/myflow_new/scripts/myflow_new.py`.

1. Окружение Bash — первым делом (п. 8). Затем `$MF continue`. Ожидается
   EXECUTING_SLICE, S3b3, repair pass 3 применён. `next` в этой фазе
   запрещён.
2. S3b3 до коммита:
   1. Убедиться, что машина свободна: нет чужих gate/writer-job'ов и pytest
      других проектов, CPU в покое. RED от нагрузки засчитывается как
      попытка. Сейчас 2 из 4, на четвёртой задача уйдёт в park.
   2. `$MF done S3b3 --detach` — быстрый гейт. HEAD сдвинул коммит этого
      HANDOFF, поэтому контроллер напечатает `WARNING: HEAD moved during
      this slice`. Продолжать как обычно.
   3. `$MF review-run --use codex --reason-file
      .myflow/orchestrator/reason-review-codex-0927.txt --detach`. Это
      проход 4: вердикт по F-S3b3-11 и дельта ремонта 3, только тест.
   4. После зелёного ревью:
      1. `$MF gate --full --detach`;
      2. scoped `git add` путей слайса (список выше) и
         `git diff --cached --check`;
      3. коммит `feat(S3b3): …`;
      4. `.myflow/summary-S3b3.md`, затем `$MF attach-commit S3b3
         --summary-file .myflow/summary-S3b3.md`;
      5. `git push origin main`.
   5. После коммита дописать решения S3b3 в detail следующих задач, затем
      `$MF plan-validate`:
      - `$MF task-edit S3b4 --detail-append
        .myflow/orchestrator/S3b4-addendum-s3b3.md --note "S3b3 decisions
        for the route"`;
      - `$MF task-edit S3b5 --detail-append
        .myflow/orchestrator/S3b5-addendum-s3b3.md --note "S3b3 decisions
        for the watcher"`.
   6. Раздел S3b3 в HANDOFF переписать как результат, закоммитить, push.
3. Затем S3b4 и S3b5 полными слайсами:
   1. `$MF next`;
   2. writer (п. 5);
   3. `done`;
   4. `review-run` (п. 6);
   5. при exit 7 — ремонт. Каждое решение ремонта сразу дописывать в detail
      (`task-edit --detail-append`);
   6. `gate --full`, коммит, `attach-commit`, push.

   Затем S4a по графу `plan.md`. S4a ещё не заведён: разбить на
   подзадачи, как S3b разбит на S3b0–S3b5, и начать со спек.
4. Прежде чем сдавать слайс в `done`, сверить тесты писателя со списком
   тестов в detail. Недостающее отправлять через `writer --note-file`: сессия
   писателя продолжается, проход ремонта тот же.
   - Писатель считает файлы тестов, созданные в этом же слайсе,
     «существующими» и не правит их. В заметке к ремонту прямо писать,
     что они принадлежат слайсу.
   - Фейки в тестах прячут интеграционные дефекты. На S3b3 фейковые
     реестры давали autocommit-соединения, а реальный — нет, и каждый run
     упал бы в `driver`. Поэтому в detail требовать хотя бы один сквозной
     тест на реальных компонентах.
5. Писатель — `sol-high`:
   `$MF writer --task <T> --prompt .myflow/writer/<T>.md --use sol-high
   --reason-file .myflow/orchestrator/reason-writer-sol-0927.txt
   [--note-file <файл>] --detach`.
   - Длительность заходов на S3b3: основной — 48,5 мин, ремонты — 20, 17 и
     14 мин, доработка по заметке — 9 мин.
   - Если заход длиннее 30 мин, Monitor истекает: взвести его заново на
     тот же id, job не перезапускать.
   - В песочнице Codex у писателя не стартует `uv run`. Тесты он гоняет
     проектным venv, а решает гейт в `done`.
   - Когда вернутся остальные: `opus-high` (`claude -p`, причина
     `reason-writer-opus.txt`) и GLM через `opus-cli`, только с префиксом
     окружения `env -u ANTHROPIC_API_KEY -u ANTHROPIC_AUTH_TOKEN
     -u ANTHROPIC_BASE_URL -u ANTHROPIC_MODEL -u ANTHROPIC_SMALL_FAST_MODEL
     -u ENABLE_TOOL_SEARCH CLAUDE_CONFIG_DIR=C:/Users/uedom/.claude-glm`.
   - `~/.claude-glm/settings.json` не трогать и `glm_setup.py` не
     запускать: он перезапишет токен.
6. Ревьюер — Codex:
   `$MF review-run --use codex --reason-file
   .myflow/orchestrator/reason-review-codex-0927.txt --detach`.
   - Причину передавать файлом: слово codex после `;` или `|` guard считает
     вызовом CLI.
   - Проходы на S3b3 шли 6,5; 4,5 и 12 мин.
   - Codex сам воспроизводит находки на PostgreSQL. Прежде чем чинить,
     повторить его сценарий своей пробой.
   - Пробу со слешами писать через Write и собирать слеши через `chr(92)`.
7. Ожидание job — Monitor:
   `until $MF job status <id> --field status 2>&1 | grep -qE
   '^(done|failed|canceled|interrupted)'; do sleep 30; done`,
   затем `$MF job wait <id>`. С v2.4.12 `--field status` печатает одно
   слово статуса. Строку job без `--field` grep'ом не ловить.
8. Bash-инструмент Claude Code на этой машине стартует с урезанным PATH:
   `cat`, `tail`, `python`, `codex` дают 127. Полная строка PATH лежит в
   памяти `bash-path-missing-tools`. Её, а также `MF=…` и `cd D:/SQLplus`,
   положить в `env.sh` в scratchpad новой сессии и подключать `source` в
   каждой команде, включая Monitor.
   - PATH не сокращать. Без `/c/Users/uedom/AppData/Roaming/npm` detached-job
     писателя наследует PATH без `codex`. Companion тогда отвечает «Codex CLI
     is not installed», и runner тратит 5 попыток. Так было 27.09.
9. Порядок: S3b3, S3b4, S3b5, дальше по графу `plan.md`: S4a, S5a, S5b,
   S4b, S6a, S6b, S7a, S7b, S8, S9, S10, S12, S13, S14a, S14b, S15.
   - Сверка fingerprint дескриптора на iMac (PostgreSQL на 5433):
     `bash .myflow/orchestrator/imac_s3b2_fingerprint.sh`. 27.09 Windows и
     iMac дали одинаковый
     `c41ca4b7a510d04ae9b96715dc0dd748481e32a5314c69d2121a81ed6dfe340c`
     (32 колонки).
10. Перед коммитом: свежий `git status`, staging только явных путей
    слайса, `git diff --cached --check`. Затем `$MF attach-commit <T>` и
    `git push origin main`: push разрешён владельцем.
11. GitHub Actions не ждать: лимит CI исчерпан до октября. WSL и Docker на
    Windows не запускать, при необходимости использовать Mac.
12. В конце сессии погасить брокер Codex companion, который поднял
    `review-run`: хуком `session-lifecycle-hook.mjs SessionEnd` с
    `CLAUDE_PLUGIN_DATA` = корень `%TEMP%\myflow-companion\…` и
    `{"cwd":"D:\\SQLplus"}` на stdin. Гасить только брокер с
    `--cwd D:\SQLplus`, чужие деревья app-server не трогать.
    - Брокер держит MCP-серверы всех прошлых заходов (grok-build, пары
      `colab_mcp_guard`). К вечеру 24.09 его дерево занимало 1,6 ГБ,
      свободно было 527 МБ из 16 ГБ, и быстрый гейт шёл 508 с вместо 40.
    - Поэтому гасить его и между слайсами, когда ни один job SQLplus не
      идёт: `powershell -NoProfile -File
      .myflow/orchestrator/broker_teardown.ps1`. В Bash `powershell` не
      в PATH, нужен полный путь
      `/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe`.
    - Скрипт сверяет pid из `broker.json` с `--cwd`. Если идёт задача
      companion для SQLplus, он отказывается. Он печатает, сколько памяти
      освободилось. Следующий job Codex поднимет брокер заново.
    - Ночью 25.09 после гашения нашего брокера остались 25 пар
      `colab_mcp_guard` (~1,9 ГБ). У каждой мёртвый прямой родитель, а
      живые `codex.exe` принадлежат брокерам Auto_BI_new, RAG_new и
      NL_SQL_new. Надёжно отнести пару к нашей сессии нельзя, поэтому их
      не трогали.

## S3b3: состояние на паузе

Решения слайса лежат в `.myflow/orchestrator/`:
- `S3b3-decisions.md` — A–F до первого захода;
- `S3b3-r1-decisions.md`, `S3b3-r2-decisions.md`, `S3b3-r2-3-autocommit.md`
  и `S3b3-r3-decisions.md` — решения ремонтов.

Все они дописаны в detail S3b3.

Что сделано (для S3b4 и S3b5):
- `sqlplus.execution.open_run_stream(...) -> RunStream`. Работает в две
  фазы.
  - Открытие делает admission, lease, `BEGIN READ ONLY`, дескриптор со
    сверкой fingerprint и именованный курсор.
  - Ошибка открытия — `StreamError` с `error_class`, `message_key`,
    `retryable` и `http_status` по §12. Terminal row ядро к этому моменту
    уже записало.
- `RunStream` отдаёт NDJSON-записи `bytes` с LF: header, строки, trailer.
  - Контракт потребителя: `async with stream:`. Один `break` из
    `async for` итератор не закрывает.
  - Ранний выход записывает `cancelled` со счётчиками отправленного.
  - Сырая `CancelledError` terminal не пишет: причиной владеет watcher
    S3b5, до него — reaper.
- `AdmissionQueue`:
  - сначала слот пользователя (`max_concurrent_runs`), затем FIFO
    подключения (`connection_max_concurrency`);
  - `cancel_waiter(task)` — хук watcher'а, работает до выдачи lease.
- `sqlplus.asyncutil`: `shield_cleanup` и `start_cleanup`. Освобождение
  слотов, возврат соединения и cleanup потока идут в shielded-задачах и
  доживают до конца даже при повторной отмене.
- Async-двойники: `describe_query_async`, `target_transaction_async`,
  `open_data_cursor_async`, `finish_run_async`, `read_terminal_async`.
  `create_run_async` — задача S3b4.
- `TargetPoolRegistry`:
  - соединения пула в autocommit, как требует `target_transaction`;
  - отмена между `getconn` и выдачей возвращает соединение;
  - счётчик `leases` сходится на любом пути.

Ревью Codex, находок по проходам 4 → 1 → 1, максимальная severity
8 → 8 → 5:
- Проход 1:
  - утечка стека при отмене во время открытия (sev 8);
  - хук watcher'а не прерывал получение соединения (7);
  - `break` не закрывал поток (7);
  - в таблице ошибок не хватало классов §12 (5).
- Проход 2: всё это исправлено. Новая F-S3b3-9 (sev 8): отмена в
  `registry.lease` после `getconn` теряла соединение пула.
- Проход 3: F-S3b3-9 исправлена. Новая F-S3b3-11 (sev 5): тест повторной
  отмены собирал `RunStream` вручную с фейковым курсором. Ремонт 3 добавил
  тест на реальном пути: `open_run_stream`, реальный реестр с одним
  соединением, курсор на 5000 строк, спорный lock admission. После
  отмены проверяется `pg_cursors` на том же backend.

Находки вне ревью:
- Оркестратор: uvicorn 0.52.4 объявляет ASGI spec 2.3, поэтому Starlette
  1.6 отменяет тело ответа через anyio cancel scope. Такая отмена
  level-triggered: проба показала, что отменяется каждый `await` в
  cleanup, в том числе ожидание спорного lock. Отсюда shielded cleanup.
- Писатель: соединения реального реестра шли без autocommit, и каждый run
  упал бы в `driver`. Фейковые реестры в тестах это прятали. Добавлен
  сквозной тест на реальных реестре, admission и потоке.

Дефект контура записан: REGISTRY DRIFT ложно помечает S3b4 из-за
docs-коммитов фазы 0, сделанных до того, как задача появилась.

## S3b2: результат

Коммит `5e32aed` (26.09), push сделан.
- Полный gate: 1163 passed. Первый прогон api-pytest упал: 5 failed и
  2 errors, 503 в `test_auth_s2b2`. Повтор прошёл, gate пометил шаг как
  flaky.
- Ремонт 1 закрыл все четыре находки прохода 1 и исправил ключ
  `run.connection_unavailable`. Второй проход Codex заменила
  контроллерная перепроверка (`review --self-verified`, 26.09).

Что сделано:
- `api/src/sqlplus/execution/target.py`:
  - таблица 16 встроенных OID и их массивов;
  - `describe_query` (descriptor с `LIMIT 0`, canonical
    `[{name, pg_type}]`, fingerprint через `sqlplus.jcs`);
  - `compare_schema_fingerprint`;
  - `build_data_wrapper`: маска, bounded projection, ORDER BY,
    LIMIT/OFFSET через bind;
  - `target_transaction`;
  - `open_data_cursor` (`sqlplus_<hex trace_id>`);
  - `target_error`.
- Решения ремонта 1:
  - классификация ошибок: сначала потеря соединения (08, 57P01–57P03, без
    SQLSTATE, closed/broken), затем 57014 → `timeout`, остальное →
    `driver`;
  - domain над поддержанным типом отдаётся как базовый тип;
  - `target_transaction` принимает только idle autocommit;
  - в SQL идёт сырое имя колонки, в контракте — NFC-имя.
- `tools/descriptor_fingerprint.py` печатает дескриптор фиксированной
  матрицы типов. 27.09, после ремонта, fingerprint на iMac совпал с
  Windows (п. 9).

## S3b1: результат

Коммит `88ade46`, push сделан. Полный gate зелёный, в `api/` 959 тестов.

- `api/src/sqlplus/jcs.py`: `canonicalize(value) -> str`,
  `sha256_hex(value) -> str`, `JCSRejected`. Только его использовать для
  fingerprint и seal-хэшей.
- `api/src/sqlplus/execution/`, модули:
  - `parameters`: `prepare_parameter_hash`, `adapt_prepared`,
    `adapt_parameters`, `InvalidParameter`, `ParameterSpec`;
  - `budget`: `resolve_budget`, `EffectiveBudget`, `InvalidRequest`;
  - `sorting`: `normalize_sort`, `RunSortItem`, `RevisionColumn`,
    `SortContractItem`;
  - `runs`: `create_run`, `finish_run`, `reap_runs`, `AssistUnavailable`.
- Тесты: `test_execution_s3b1.py`, `test_execution_s3b1_repair1.py` (105).

Решения слайса — в `.myflow/summary-S3b1.md` и в `docs/specs/execution.md`.
Главные:
- NFC один раз для хэша и bind;
- bounding до хэша;
- грамматики bigint и numeric без exponent;
- timestamptz по RFC 3339, не больше 6 знаков дроби;
- `page_size` обрезается до остатка;
- закрытое или broken соединение assist — `AssistUnavailable`, открытая
  транзакция вызывающего — programming error.

Ревью Codex: находок по проходам 7 → 1 → 0, максимальная severity 8 → 6 → 0.

## S3a: результат

Коммит `0964fa1`, push сделан. Полный gate зелёный на дереве `cca73373ef`:
api-pytest шёл 571 с, в `api/` 853 теста (было 634).

- `api/src/sqlplus/sqlcheck.py` — чистая библиотека. Публичный API:
  - `validate_sql(sql_text, parameter_types) -> TokenizedSQL`. Поля:
    `bind_sql`, `parse_sql`, `ordered_names`, `occurrences` и две карты
    позиций;
  - `tokenize_sql`, `validate_tokenized`;
  - `SQLRejected` с `error_class` и `details.as_dict()`;
  - `CANONICAL_PARAMETER_TYPES`.
- `api/tests/test_sqlcheck_s3a.py` — 22 функции. Рядом копия корпуса S1b2
  `api/tests/sql_validation_corpus_s3a.json`: 121 случай, 60 принятых.
- `docs/specs/sql-validation.md`: +2 требования и +7 сценариев. Всего в
  спеках 95 требований и 163 сценария.

Решения слайса:
1. pglast 8.4 переводит `cursorpos` синтаксической ошибки в символы второй
   раз. Библиотека обращает перевод:
   - диапазон байтов символа;
   - токен из сообщения;
   - начала токенов `scan`;
   - самый поздний жизнеспособный префикс.
   Ошибка в конце ввода даёт `position=null`. Pin-тест упадёт, если новая
   версия pglast это исправит.
2. Пробельные символы — класс PostgreSQL 16 `[ \t\n\r\f]`. Non-ASCII —
   символы идентификатора. `\v` вне литералов отклоняется: pglast его
   принимает, а сервер PG 16 нет.
3. `--` комментарий внутри продолжения строки отклоняется с ключом
   `string_continuation_comment_not_supported`. PG 16 его принимает,
   pglast 8.4 нет, а переписывание текста для pglast могло бы спрятать код
   от AST-проверки.
   - Продолжение действует только для строк, E-режим в нём сохраняется.
   - `--` заканчивается и на `\r`.
4. `db.pg_catalog.f` тоже попадает в catalog scope deny-list.
5. `parameter_name` в details:
   - у `parameter_metadata_missing` — с позицией первого вхождения;
   - у `parameter_metadata_unused` — с `position=null`, при нескольких
     именах берётся наименьшее.
6. Fixture `reporting.pg_notify` отказывается работать, если функция уже
   существует, и выдаёт права только на функцию, которую создала сама.

Ревью Codex. Проход 1 дал 5 находок sev 7–8, ремонт 1 закрыл все.
Проход 2 новых не нашёл. Второй голос по F-S3a-4 пропущен осознанно:
ветку проверили по коду. Итог — в `.myflow/summary-S3a.md`.

В detail S3b2 добавлено `SET LOCAL standard_conforming_strings = on`:
токенизатор рассчитывает на эту настройку.

## S2c4: результат

- Эндпоинты:
  - `GET` и `PUT /api/v1/admin/connections/{connection_id}/acl`;
  - guard: session → CSRF на PUT → `require_role("admin")`;
  - неизвестное подключение даёт 404;
  - неактивное подключение ACL править не мешает.
- PUT:
  - строгая полная замена в одной транзакции (строка `FOR UPDATE`,
    DELETE, INSERT);
  - в записи ровно один principal: роль или каноничная строка `user_id`
    существующего пользователя;
  - порядок ответа фиксирован: роли admin, author, viewer, затем
    пользователи по id.
- `can_use`:
  - один запрос к assist;
  - запись `can_use=false` ничего не даёт и не отнимает;
  - обхода для admin нет;
  - target не открывается.
- Нет oracle. Вне `/admin` одинаковый 403 `denied` получают:
  - неизвестный id;
  - неактивное подключение;
  - подключение без записи;
  - подключение только с записью false.
- Составной guard `sessions.require_guard(*roles, stages)`:
  - порядок: session → CSRF → роль → стадии по порядку;
  - idle-окно продлевается один раз, после всех стадий (SECURITY §5.2,
    F-S2c4-1);
  - `require_role` — тот же guard без стадий;
  - второй guard в одном запросе даёт 500.
- Для S4a, S4b и S3b: `connection_acl.require_connection_use(extract,
  *roles, resource_stages=(...))`.
  - Порядок: роль → ACL ресурса (`can_edit`, `can_publish`) →
    `can_use`.
  - Extractor бывает sync или async. Может читать закешированное тело
    запроса.
- Спеки: 93 требования, 156 сценариев (было 91 и 147).
- Тесты: `api/tests/test_connection_acl_s2c4.py` — 11 тестов, во всём
  `api/` — 634. Полный гейт зелёный на дереве `00012d633f`.
- Ревью: 2 прохода Codex, находок 1 → 0.
- Подробности — `.myflow/summary-S2c4.md`.

## S2c3: результат

- Эндпоинты:
  - шесть строк admin заменили заглушки: `GET` и `POST
    /api/v1/admin/connections`, `GET` и `PATCH …/{connection_id}`,
    `POST …/test`, `POST …/grant-audit`;
  - guard: session → CSRF → `require_role("admin")`;
  - `openapi_diff` даёт `0 differences (51 operations)`.
- POST:
  - порядок шагов:
    1. проверка имени без учёта регистра;
    2. maintenance lock и резерв id;
    3. envelope для `local_aead`;
    4. D12 test и audit на присланной строке;
    5. `INSERT … OVERRIDING SYSTEM VALUE`;
  - при сбое ничего не сохраняется: 503 `connection`, 504 `timeout`,
    503 `secrets.unavailable` (в том числе при устаревшем keyring) или 409
    до обращения к target.
- PATCH:
  - если пишет секрет, берёт maintenance lock до `FOR UPDATE`;
  - смена подключения или секрета очищает `grant_audit`;
  - после commit вызывает `invalidate` пула.
- test и grant-audit:
  - работают и на неактивных подключениях;
  - тело игнорируют: в контракте они «Без body»;
  - grant-audit держит строку `FOR UPDATE`, поэтому параллельный PATCH
    ждёт и затем очищает старый audit.
- Список:
  - keyset по `lower(name), id`;
  - курсор D11 в `sqlplus.cursors`: подпись HMAC-SHA256, привязка к
    endpoint и к хешу фильтров;
  - поиск через `strpos`: `%` и `_` ищутся буквально.
- Спеки: 91 требование, 147 сценариев (было 87 и 143).
- Тесты: `api/tests/test_admin_connections_s2c3.py` — 16 тестов, во всём
  `api/` — 623. Полный гейт зелёный на дереве `f9e6a3aca3`.
- Ревью: 2 прохода Codex, находок 3 → 0 (F-S2c3-1..3: границы строк по
  DDL, 500 на длинном `limit`, пустая проверка «без обращения к target»).
- Подробности — `.myflow/summary-S2c3.md`.

## S2c2: результат

- HTTP не менялся: 42 строки остаются заглушками 501, `openapi_diff` —
  `0 differences (51 operations)`. Эндпоинты подключений — это S2c3.
- `sqlplus.targets`:
  - `resolve_password`: `local_aead` через `sqlplus.secrets.open`, `env`
    через `env_var`;
  - классы `TargetConnectionFailed`, `TargetTimeout`,
    `TargetQueueTimeout`, `TargetInactive` без текста драйвера и
    идентичности target (SI-17);
  - `connection_test` и `grant_audit` — один прямой connect в лимите
    D12. Audit идёт в READ ONLY и ставит `write_capability_warning` при
    любой записи, CREATE, TEMP или EXECUTE;
  - `TargetConnectCounter` — test seam для реальных connect;
  - `TargetPoolRegistry` в `app.state.target_pools` (lifespan): ленивый
    пул на id + fingerprint, `lease` по решениям D14–D15, `invalidate`,
    `close`.
- Рост пула — как в psycopg_pool 3.3.1: только при ожидающем клиенте.
  Сбой connect сразу доходит до ожидающего и уводит пул в retirement без
  фоновых повторов.
- Тесты: `api/tests/test_targets_s2c2.py`, 32 теста на реальном
  PostgreSQL. Весь `api/` — 607, полный гейт зелёный (api-pytest 312 с).
  Спеки 87/143.
- Ревью Codex — 4 прохода, находок 4 → 3 → 2 → 0:
  - проход 1: F-S2c2-1..4 исправлены в ремонте 1;
  - проход 2: F-S2c2-9 и F-S2c2-11 исправлены, F-S2c2-10 отклонена
    решением «Lease bound», ревьюер согласился;
  - перед ремонтом 2 оркестратор нашёл пробами ещё четыре дефекта
    (O5–O8): подмену исключений тела lease, отказ порта на Windows,
    задачи закрытия без ссылки, лишний рост пула. Все исправлены;
  - проход 3 упёрся в стоп NOT CONVERGING. Решения D-r3-1..4 записаны в
    detail, F-S2c2-15 и F-S2c2-16 исправлены одним ремонтом
    `repair --closing` — оба оркестратор до этого воспроизвёл своей
    пробой;
  - проход 4: новых находок нет.
- Подробности — `.myflow/summary-S2c2.md`.

## S2c1: результат

- HTTP не менялся: 42 строки — заглушки 501, `openapi_diff` —
  `0 differences (51 operations)`.
- D9: `pycryptodomex==3.23.0` — точный pin в `api/pyproject.toml` и
  `api/uv.lock`, других новых пакетов нет. Строка в таблице pins и
  запись журнала от 2026-09-24 — в `docs/ADR-001-platform.md`.
  Оркестратор проверила на iMac (скрипт
  `.myflow/orchestrator/imac_s2c1_wheels.sh`): `uv sync --locked
  --no-build` проходит, ставится wheel `cp37-abi3-macosx_10_9_x86_64`,
  AES-GCM round trip проходит, подделанный tag отвергается.
- D10: версия активного ключа — `SQLPLUS_SECRET_KEY_VERSION`, по умолчанию
  1. Каноническое целое 1..2147483647: без знака, пробелов, ведущих нулей
  и `_`. Один валидатор `keys.parse_key_version` для настройки и для
  `--new-key-version`. Ключ envelope — HKDF-SHA256 от master с info
  `sqlplus:v1:secret-envelope`. Смена master гасит и выданные ссылки
  сброса.
- `sqlplus.secrets` — один модуль для `connection.secret_payload` и
  `extension.auth_ref`:
  - envelope — ровно `key_version`, `nonce` (12 байт), `ciphertext`, `tag`
    (16 байт); все три — canonical unpadded base64url. AAD —
    `sqlplus:v1:<table>:<row_id>:<column>`;
  - `open` разбирает форму строго до криптографии, отвергает чужую версию
    и проверяет tag через `decrypt_and_verify`. Любой отказ —
    `SecretsUnavailable` с одним и тем же текстом (HTTP 503
    `secrets.unavailable` подключит S2c3);
  - запись из API (`envelope_for_row`, `envelope_for_new_row`) — в
    транзакции вызывающего и только на READ COMMITTED: shared advisory lock
    `MAINTENANCE_LOCK_KEY = 8318549216623551843` (ASCII `sqlp_sec`), затем
    проверка уровня изоляции и отказ, если хоть один сохранённый envelope
    другой версии. REPEATABLE READ и SERIALIZABLE получают тот же
    `SecretsUnavailable`: их snapshot может быть старше ротации. Новая
    строка получает id через `nextval` до шифрования, вставка — с
    `OVERRIDING SYSTEM VALUE`;
  - глубина JSON не упирается в рекурсию: проверка в `seal` итеративная, а
    `RecursionError` из `json.dumps` и `json.loads` становится
    `SecretsUnavailable`.
- `sqlplus secrets rotate --new-key-version N --new-key-env ENV`:
  - аргументы, новый ключ и N проверяются до подключения к базе;
  - `pg_try_advisory_xact_lock` без ожидания, затем `FOR UPDATE` строк
    connection, потом extension. Сначала проверяются версии всех строк,
    затем перешифровка; любая ошибка откатывает всё;
  - после commit — контрольная расшифровка новым ключом;
  - вывод — только версии и счётчики:
    `rotated key_version 1 -> 2: connections=… extensions=…`.
- Ограничение записано в `docs/specs/connections.md` и `docs/API.md`:
  ротация пустых таблиц не оставляет в базе следа новой версии, поэтому
  процесс API со старым ключом не обнаруживается, пока нет ни одного
  envelope. Это закрывает правило контракта: на время ротации API workers
  остановлены и стартуют только с новым ключом. Если старые envelopes всё
  же записаны, восстановление — `secrets rotate` со старым ключом и версией
  как текущими и новой, более высокой версией.
- Две правки CLI из S2b3: общая строка отказа называет полный путь
  команды (`sqlplus: admin create failed`); Ctrl+C — одна строка
  `sqlplus: interrupted`, exit 130. Тест S2b3 закреплял старую строку —
  его три ожидаемых значения оркестратор обновила (`scope allow`).
- Спеки: 84 requirement / 136 scenario (после S2b3 было 80/128).
- Тесты: новые `test_secrets_codec_s2c1.py` (78, без PostgreSQL),
  `test_cli_secrets_s2c1.py` (41, без PostgreSQL),
  `test_secrets_rotate_s2c1.py` (11, PostgreSQL: SEC-S2C-05, -06, -08) и
  `test_secrets_repair_s2c1.py` (10, ремонт). Всего в `api/` собирается
  575 тестов.
- Гейт: `limits.step_timeout_sec` поднят с 900 до 1800 с. В S2b3 первый
  полный прогон `api-pytest` упёрся в 900 с под нагрузкой; на свободной
  машине набор шёл 310 с, зависаний нет.
- Нагрузка ещё раз: первый полный прогон писателя в ремонте — 570 passed и
  5 ERROR в `test_auth_session.py` за 903 с, повтор — 575 passed за 246 с.
  В логе PostgreSQL с 05:55 до 05:59 нет ни одного `DROP DATABASE`, затем
  клиент оборвал 8 подключений: машина стояла, и фикстуры не дождались
  подключения. Если повторится на свободной машине, начинать с
  `connect_timeout=3` в `api/tests/pgutil.py`.
- Ревью Codex:
  - проход 1 — F-S2c1-1 (sev 8: под REPEATABLE READ проверка версии видела
    snapshot до ротации, и процесс со старым ключом записывал envelope v1
    рядом с v2) и F-S2c1-2 (sev 6: `RecursionError` вместо
    `SecretsUnavailable` на глубокой вложенности); обе исправлены в
    ремонте 1 с тестами;
  - проход 2 — обе опровергнуты прогоном тестов, новых находок нет.
- Писатель — opus-high: основной заход и ремонт 1.

## S2b3: результат

- `POST /api/v1/auth/password/reset` реализован: публичный, без session
  и CSRF. Заглушками 501 остаются 42 строки. `openapi_diff` —
  `0 differences (51 operations)`.
  - Token — `<user_id>.<exp_unix>.<mac>`: канонические десятичные без
    ведущих нулей, MAC — 43 символа base64url, вся строка не длиннее 96.
    Ключ MAC выводится из `SQLPLUS_SECRET_KEY` через HKDF-SHA256 (info
    `sqlplus:v1:reset-token`). Модуль `sqlplus.keys` (`decode_master_key`,
    `hkdf_sha256`) переиспользуют S2c1 и S2c3.
  - D13: MAC = HMAC-SHA256 от строки
    `sqlplus:v1:reset:<user_id>:<exp>:<password_changed_at в
    микросекундах>:<lower-hex SHA-256 от password_hash>`. Reset и смена
    пароля пишут новый Argon2id hash со свежей salt, поэтому ссылка
    одноразова, даже если обе записи прочитали одно показание часов.
  - Одна транзакция: строка user `FOR UPDATE`, затем часы; проверка
    token (форма, MAC через `compare_digest`, срок, активный user), затем
    password policy, Argon2id, запись hash и `password_changed_at` со
    сбросом `failed_attempts`/`locked_until` и отзыв всех сессий user.
    Ответ 204 с `Cache-Control: no-store`, новой сессии нет.
  - Любой отказ token (malformed, истёк, подделан, повтор, неактивный
    user) — одно 400 `invalid_request` с `auth.reset_token_invalid`.
    Нарушение policy на валидном token ничего не меняет, ссылка остаётся
    годной.
- Операторский CLI (`sqlplus.cli`, sync psycopg):
  - `admin create` — пароль из stdin (strict UTF-8, не больше 4·1024 + 2
    байт, снимается один завершающий `\n` или `\r\n`) или из двойного
    prompt. Login 1..128 и display name 1..256 без окружающих пробелов.
    Существующий login, в том числе при гонке на unique index, — «login
    already exists», ничего не создаётся.
  - `admin reset-link` — ровно две строки: ссылка
    `SQLPLUS_PUBLIC_ORIGIN/login#reset_token=…` и `expires_at`. Lifetime
    60..86400 с, по умолчанию 900.
  - `sessions revoke-all` — строки `app_user` `FOR UPDATE` по id, затем
    отзыв всех неотозванных сессий, включая истёкшие; печатает только
    число строк.
  - Ошибка аргументов — одна строка stderr без значений argv и exit 2
    (`SafeArgumentParser`, его наследуют все subparsers); `--help` как
    обычно.
  - Пароль, login и display name проходят то же правило текста, что HTTP
    strict JSON: `strict_json.is_contract_text` — без U+0000 и
    кодируемо в UTF-8.
  - «the assist database is unavailable» печатается только при сбое
    подключения. Deadlock или lock timeout после подключения дают общую
    строку `<command> failed`.
- Все пути отзыва (logout, отзыв сессий user, revoke-all) пишут
  `revoked_at = greatest(now, created_at)`: часы хоста CLI, отстающие от
  API, не нарушат `session_time_order_ck`.
- Настройки:
  - D7 — `SQLPLUS_SECRET_KEY` ровно 43 символа canonical base64url
    (32 байта); иначе `SettingsError` с именем переменной и формой, без
    значения;
  - D8 — `SQLPLUS_PUBLIC_ORIGIN` необязателен, нужен только
    `admin reset-link`. Допустимы схема http/https, host (LDH-имя, IPv4,
    IPv6 в скобках без zone id) и порт; userinfo, path кроме `/`, `?` и
    `#` запрещены. Нормализация: нижний регистр, сжатый IPv6, без порта
    по умолчанию.
- Спеки: 80 requirement / 128 scenario (после S2b2 было 77/115).
- Тесты: новые `test_auth_reset_s2b3.py` (41), `test_config_s2b3.py`
  (71), `test_keys_reset_tokens.py` (47), `test_cli_repair_s2b3.py` (52).
  В `conftest.py` sentinel-ключ стал валидным ключом D7 (scope allow).
  Весь `api/`: 435 passed на PostgreSQL 16.
- Писатель: основной заход начал GLM-5.3 и упал на 429 z.ai, закончил
  opus-high; ремонт 1 — opus-high.
- Ревью Codex, проход 1 — три находки, все исправлены в ремонте 1:
  - F-S2b3-1, sev 7: ошибки argparse печатали usage и значения argv, и
    значение из `--expires-in-seconds` или `--password` попадало в stderr;
  - F-S2b3-2, sev 6: CLI принимал пароль с U+0000, который HTTP-вход
    отвергает;
  - F-S2b3-3, sev 6: origin пропускал пустые `?` и `#`.

  В тот же ремонт оркестратор добавила правило текста для login и
  display name и сузила «database unavailable» до сбоя подключения.
- Проход 2 — все три находки признаны исправленными, новых нет.
- Отложено в S2c1 (добавлено в detail, CLI там расширяется): общая строка
  отказа называет только первое слово команды (`sqlplus: admin failed`);
  Ctrl+C в prompt пароля печатает traceback, а не одну строку.

## S2b2: результат

- Реализованы три строки `API.md`: `POST /api/v1/auth/logout`,
  `POST /api/v1/auth/logout-all` и `PUT /api/v1/auth/password`.
  `POST /api/v1/auth/password/reset` отвечает 501 до S2b3. `openapi_diff`
  — `0 differences (51 operations)`.
- Guard (`sessions.py`) — стадии session → CSRF → role gate.
  - CSRF: SHA-256 от `X-CSRF-Token` сравнивается с `csrf_hash` этой
    сессии через `hmac.compare_digest`. Нет токена или токен другой
    сессии того же user → 403 `csrf`.
  - `require_role(...)` → 403 `denied`. Role gate проверен маршрутом
    тестового экземпляра app; в production-приложении лишних маршрутов
    нет.
  - Idle refresh — только после всех стадий: отказ по CSRF, роли или
    ошибка handler окно не двигают.
- Logout отзывает текущую сессию, logout-all — все сессии user. Оба
  отвечают 204 и очищают cookie строкой
  `sqlplus_session=""; Max-Age=0; HttpOnly; Secure; SameSite=Lax; Path=/`.
- Password policy D5: новый пароль — 15..1024 символов (Python `len`, без
  правил состава и нормализации), иначе 400 `auth.password_policy`.
  Функция `passwords.violates_password_policy` общая для S2b3 и S10;
  правило записано и в `docs/API.md` «Auth schemas».
- `PUT /api/v1/auth/password`: стадии session → CSRF, затем одна
  транзакция.
  - Сначала строка user `FOR UPDATE`, затем предъявленная сессия
    `FOR UPDATE OF s` с повторной проверкой (`lock_active_session`), и
    только потом часы.
  - Неверный `current_password` → 400 `auth.current_password_invalid`
    (D6). Сюда же относятся пустое значение и значение длиннее 1024
    символов: такое значение не может быть текущим паролем. Для слишком
    длинного Argon2 не вызывается.
  - Успех: новый hash, `password_changed_at`, отзыв всех сессий user,
    новая сессия этому браузеру (200 `AuthSession`).
- `sqlplus.users.change_user` — новый модуль.
  - Смена роли и деактивация отзывают все сессии user.
  - Реактивация ничего не отзывает и не оживляет.
  - Неизменённое значение — no-op; неизвестный user → 404.

  HTTP `PATCH /api/v1/admin/users/{user_id}` остаётся 501 до S10.
- Порядок блокировок: строка user, затем строки session.
- Спеки: 77 requirement / 115 scenario (после S2b1 было 74/110).
- Тесты:
  - новый `api/tests/test_auth_s2b2.py` — 19 функций, 23 теста;
  - `test_endpoint_stubs.py` — три строки больше не заглушки;
  - весь `api/`: 224 passed, 1 warning (127 с) на PostgreSQL 16.
- Писатель — GLM-5.3 xhigh: основной заход 22.09, ремонты 1 и 2.
- Ревью шло через Codex, три прохода.
  - Проход 1 — три находки, все исправлены в ремонте 1:
    - F-S2b2-1, sev 7: guard продлевал idle до handler смены пароля, и
      неверный `current_password` двигал окно;
    - F-S2b2-2, sev 6: пустой `new_password` давал `request.invalid`
      вместо `auth.password_policy`;
    - F-S2b2-3, sev 6: `require_role` продлевал idle до проверки роли.
  - Проход 2 — прежние находки признаны исправленными. Две новые:
    - F-S2b2-7, sev 8: смена пароля, задержанная после guard, обгоняла
      параллельный logout-all: пароль менялся, выдавалась новая сессия;
    - F-S2b2-8, sev 6: пустой `current_password` давал `request.invalid`.

    Ремонт 2: сессия блокируется и перепроверяется в транзакции смены
    пароля; тест паркует PUT до коммита logout-all и ждёт 401. После
    ремонта оркестратор нашла, что `current_password` длиннее 1024
    символов тоже давал `request.invalid`, и вернула это писателю вторым
    заходом того же ремонта.
  - Проход 3 — F-S2b2-7 и F-S2b2-8 признаны исправленными. Новая
    F-S2b2-11, sev 4: устаревший HANDOFF; исправлена оркестратором (этот
    файл, `repair --confirm`).
- Заметки на будущее (не дефекты S2b2):
  - `LoginRequest.password` сохраняет границы 1..1024 из S2b1: слишком
    длинный пароль при login даёт 400 `request.invalid`, а не 401. Это
    Argon2 DoS cap из контракта S2b1.
  - S2c: для AES-256-GCM нужна новая зависимость. У `cryptography` ≥ 49
    нет wheel для Intel macOS (iMac), а у 48.0.1 — три advisory (X.509 и
    PKCS7, AES-GCM не затронут). Выбор — `pycryptodomex==3.23.0`: abi3
    wheel для win_amd64 и Intel macOS, без зависимостей, известных
    advisory нет. Решение записать в ADR-001 вместе с pin.

## S2b1: результат

- Реализованы три строки `API.md`: `POST /api/v1/auth/login`,
  `GET /api/v1/auth/me` и `GET /api/v1/auth/csrf`. Остальные 46 не-health
  строк по-прежнему отвечают 501. `openapi_diff` —
  `0 differences (51 operations)`.
- Новые модули в `api/src/sqlplus/`:
  - `clock.py` — часы приложения (D1);
  - `strict_json.py` — строгие JSON-тела;
  - `passwords.py` — Argon2id с seam для тестов и `anyio.CapacityLimiter`
    на 2 слота;
  - `sessions.py` — секреты (D2), строка cookie (D4) и `SessionGuard`.

  `stub_router` принимает `handlers` — реальный обработчик строки индекса.
  `db.assist_connection` отвечает 503, если отказал пул или соединение.
- Строгое тело:
  - только `application/json`, параметры media type допустимы;
  - strict UTF-8 без BOM, один object;
  - raw body не больше 1 MiB, правило записано в `API.md` «Base path и
    представления» и действует для всех строгих JSON-тел;
  - запрещены duplicate keys, неизвестные поля, NaN/Infinity, lone
    surrogate и U+0000.

  Любая ошибка даёт 400 `invalid_request` (`request.invalid`), 422 нет.
- Login выполняется одной транзакцией с `SELECT … FOR UPDATE` по
  `lower(login)`.
  - Неизвестный и неактивный user проходят dummy verify и получают тот же
    401.
  - Пятая неверная попытка ставит lock на 15 минут; во время lock ответ
    423 без Argon2.
  - Тест 10 параллельных попыток сначала проходил и без `FOR UPDATE`.
    Писатель расширил окно гонки медленным verify через seam; теперь тест
    без блокировки падает.
- Два решения писателя записаны в спеку:
  - после истёкшего lock первая неверная попытка начинает новое окно
    (`failed_attempts=1`);
  - неактивный user получает 401 даже при действующем lock: 423 только для
    active.
- Guard:
  - стадия session: cookie → SHA-256 → одна выборка session и user;
  - idle refresh — отдельная транзакция после всех стадий; S2b2 вставляет
    между ними CSRF и role gate.

  Ответы login и `/auth/csrf` несут `Cache-Control: no-store`.
- Правило lock-then-clock (ремонт F-S2b1-1): часы читаются только после
  блокировки строки, в той же транзакции, где принимается решение.
  - Стадия session: `FOR SHARE OF s`.
  - Idle refresh и ротация CSRF: `FOR UPDATE OF s` с повторной проверкой
    сроков.
  - Login: `FOR UPDATE` строки user.

  Без этого запрос, задержанный между стадией и refresh, продлевал уже
  истёкшую сессию.
- Спека `docs/specs/auth.md`: +4 requirement и +6 scenario (строгое тело с
  лимитом 1 MiB, часы приложения и задержанный refresh, строка cookie,
  истёкший lock и неактивный user). Всего 74 requirement / 110 scenario.
  Тесты `api/`: 201 passed на PostgreSQL 16.
- Писатель `opus-high`: основной заход 630 с, ремонт 210 с.
- Оркестратор до `done` проверил дифф пробами:
  - регистр и параметры media type;
  - 20 000 уровней вложенности, тело 65 KiB;
  - cookie non-ASCII, в кавычках и два `sqlplus_session`;
  - HEAD.

  Дефектов нет. Оркестратор сам дописал в спеку два решения писателя и
  добавил тест на неактивного user с lock.
- Ревью шло через Codex, три прохода.
  - Проход 1 — две находки, обе исправил писатель:
    - F-S2b1-1, sev 9: guard брал `now` до обращений к БД, и задержанный
      refresh оживлял уже истёкшую сессию;
    - F-S2b1-2, sev 6: лимит тела 64 KiB нигде не был описан. Теперь лимит
      1 MiB, и он записан в контракт.
  - Проход 2 — обе находки признаны исправленными. Новая F-S2b1-5, sev 6:
    стадия session принимала решение уже после выхода из транзакции.
    Контроллер счёл её спором с ремонтом F-S2b1-1. Оркестратор принял
    находку без второго голоса (`--second-voice-skipped`), исправил сам и
    добавил тест со шпионом соединения (`repair --confirm`).
  - Проход 3 — F-S2b1-5 признана исправленной, новых находок нет.
- Заметки на будущее (не дефекты S2b1):
  - Idle refresh сейчас выполняет `SessionGuard`, до обработчика. Когда
    появится resource ACL (S4b), refresh должен идти после решения ACL:
    SECURITY §5.2 запрещает продлевать окно при отказе.
  - Login держит соединение assist, пока ждёт row lock и слот Argon2
    (пул 8, слотов 2). Поток login-запросов может исчерпать пул и дать 503
    другим эндпоинтам. Защита — ingress rate limit, проверяется в S12.
  - Если в Cookie несколько `sqlplus_session`, Starlette берёт последнее
    значение. Это cookie tossing с соседнего поддомена. Кандидат S12:
    отказ при дубликатах или префикс `__Host-`; префикс требует правки
    контракта.
  - Лимит 1 MiB общий для всех строгих JSON-тел. SQL в теле (до 262 144
    байт), целиком записанный через `\u`-escape, превысит его. Слайс, в
    котором SQL впервые придёт в JSON-теле (S4a, draft), должен
    перепроверить лимит.

## S2a3: результат

- `api/src/sqlplus/routes/` — по модулю на раздел `API.md`. 49 не-health
  строк индекса — заглушки: они отвечают 501 четырёхпольным конвертом
  `not_implemented` (`details.message_key=http.not_implemented`). В OpenAPI
  501 не объявлен; у `/health/ready` объявлен 503 с `ErrorEnvelope`.
- Path id проверяют Starlette-convertor'ы при маршрутизации, по правилам
  `API.md`: slug, bigint 1..9223372036854775807 (точная регулярка), trace_id
  lowercase UUID, kind. Malformed значение даёт тот же 404 `not_found`, что
  неизвестный маршрут, — никогда 400 или 422.
- Путь с `/` в конце — неизвестный маршрут: `redirect_slashes=False`, 307
  нет.
- Путь с переводом строки в конце отсекает `TrailingNewlineGuard`. Причина:
  `$` в регулярках Starlette пропускает финальный `\n`. Подкласс `APIRoute`
  с `\Z` не помогает — FastAPI 0.141 пересобирает регулярку включённых
  маршрутов.
- Заглушки не объявляют параметров и тела, поэтому FastAPI не валидирует
  запрос и не добавляет 422 и `HTTPValidationError`. 422 есть только у пяти
  строк контракта: preview, seal, run, drill, export.
- `tools/openapi_diff.py` строит приложение с placeholder `Settings`, без
  окружения, lifespan и базы. Он сравнивает `app.openapi()` с
  `parse_contract` из `tools/api_index.py`:
  - пары METHOD/PATH;
  - success status и множество error statuses;
  - ссылку каждой ошибки на `ErrorEnvelope` и саму схему конверта.

  Итог — `0 differences (51 operations)`, exit 0 только без расхождений.
  `/openapi.json`, `/docs` и `/redoc` по-прежнему дают 404.
- Спека `docs/specs/operations.md` — 70 requirement / 104 scenario. Тесты
  `api/`: 154 passed на PostgreSQL 16.
- Писатель `opus-high` сделал два захода до `done`: во втором он исправил
  то, что оркестратор нашёл пробой TestClient, — перевод строки в конце пути
  и 307 на `/`.
- Ревью шло через Codex.
  - Проход 1 — одна находка, sev 6 `contradiction`: в сценарии спеки стоял
    `GET` вместо `PATCH` для `/admin/users/{user_id}`. Оркестратор исправил
    её сам (`repair --confirm`).
  - Проход 2 — находка опровергнута как исправленная, новых нет.
- Следствие для S2b: `api/tests/test_endpoint_stubs.py` ждёт 501 от всех
  49 строк. Слайс, который реализует строку, правит этот тест через
  `scope allow`.

## S2a2: результат

- Alembic в `api/`: `api/alembic.ini` без `sqlalchemy.url`, миграции —
  пакет `sqlplus/alembic` внутри wheel. `env.py` берёт
  `SQLPLUS_DATABASE_URL` и не печатает его. Revision `0001` — статичная
  копия DDL `docs/DATA_MODEL.md`, выполняется через psycopg
  (`exec_driver_sql`). Downgrade — явные DROP в обратном порядке.
- Тесты с PostgreSQL (`api/tests/test_migrations.py`) проверяют три вещи:
  - каталог после `0001` совпадает с DDL документа;
  - каждый из 14 блоков `sql-test` падает с ожидаемым SQLSTATE или
    constraint, а число блоков проверяется;
  - проходит round trip upgrade → downgrade base → upgrade.

  Корневой `tests/test_s2a2_migration_static.py` сверяет копию DDL без
  базы.
- `/health/ready` при готовности отдаёт 200
  `{"status":"ready","checks":{…}}`, иначе 503 в четырёхпольном конверте
  `service_unavailable` с `details.checks`. Допустимы только пары `ok/ok`,
  `ok/missing`, `ok/mismatch` и `unavailable/unknown`:
  - `mismatch` — только для прочитанной revision;
  - любая иная ошибка после checkout (timeout, обрыв, `42501`, прочий SQL)
    — `unavailable/unknown`.

  Пул `assist` открывается без ожидания, `/health/live` работает без базы,
  логгеры psycopg заглушены. Timeout — `SQLPLUS_READY_TIMEOUT_S`, по
  умолчанию 3 с. На невалидное значение — своё сообщение, само значение не
  печатается.
- Спека `docs/specs/operations.md` расширена до кода: 68 requirement /
  99 scenario.
- Тесты `api/`: 55 passed на PostgreSQL 16 (5432). С S2a2 гейту нужен
  локальный PostgreSQL. `SQLPLUS_TEST_ADMIN_URL` по умолчанию
  `postgresql://postgres@localhost:5432/postgres`, пароль только через
  pgpass. Явный отказ — `SQLPLUS_TEST_SKIP_PG=1`.
- Проход 1 написал grokw (решения оркестратора G1–G7 в detail), ремонт 1 —
  `opus-high`.
- Ревью шло через Codex: glm-5.3 упал на `unrecognized_model`.
  - Проход 1 — две находки Codex и две оркестратора. От Codex: sev 6
    (ложный `mismatch`) и sev 5 (macOS-команда без `export`). От
    оркестратора: сообщение для невалидного timeout и непроверенное число
    блоков `sql-test`. Развилки закрыты решениями G8–G9 в detail, ремонт
    применил все четыре.
  - Проход 2: все четыре опровергнуты как исправленные, новых находок нет.
- Вердикт Codex прохода 1 контроллер отбросил как «ревьюер изменил
  дерево». Дерево менял оркестратор: во время ревью он дописал HANDOFF.md
  (`git diff-tree` двух хэшей показывает только этот файл). Вердикт записан
  вручную: `review --findings … --reviewer codex+orchestrator`, находки
  оркестратора помечены в тексте. Дефект контура записан через `defect
  --area review`.

## S2a2: решения и заготовки

- Решения оркестратора в detail S2a2 — они действуют для кода `api/`.
  - G1–G7, до прохода 1:
    - 503 от `/health/ready` — четырёхпольный конверт
      `service_unavailable`, в `details` лежат `message_key` и `checks`;
    - состояния проверок — закрытые наборы;
    - пул `assist` создаётся с `open=False` и открывается с `wait=False`;
    - логгеры `psycopg` и `psycopg.pool` заглушены: их тексты несут host,
      port и user;
    - DDL `0001` лежит статичной строкой и выполняется через psycopg, а не
      через `text()` SQLAlchemy;
    - downgrade — явными DROP;
    - негативные `sql-test` берутся хелперами `tools/ddl_check.py`;
    - тестовые базы `sqlplus_test_<hex>` сносятся через
      `DROP DATABASE … WITH (FORCE)`.
  - G8–G9, после прохода 1: классификация probe (`mismatch` — только для
    прочитанной revision) и сообщение для невалидного
    `SQLPLUS_READY_TIMEOUT_S`.
- Отказ glm-5.3:
  `[claude-code:unrecognized_model] {"model":"glm-5.3","query_source":"sdk"}`
  (`.myflow/reviews/S2a2-glm-5.3-1.err`). Его должна гасить
  `CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT=1` в
  `~/.claude-glm/settings.json`. Перед возвратом glm — `glm_setup.py
  --check`.

## S2a1: результат

- `api/`: uv-проект `sqlplus` (src layout, точные pins S1c, `httpx2==2.12.0`
  в dev-группе для Starlette TestClient, `api/uv.lock`), модули `config`
  (env, `SecretStr`, ошибка называет переменную без значения), `log`
  (JSON-строка на stdout, allowlist SECURITY §6.2, `trace_id` через
  contextvar), `app` (`/health/live`, `X-SQLplus-Trace-Id`, 404-конверт,
  своя access-запись), `loop` (Selector loop на Windows), `cli`
  (`sqlplus serve`, access log uvicorn выключен).
- Требование «X-SQLplus-Trace-Id и allowlist access-лога» добавлено в
  `docs/specs/operations.md` до кода.
- Тесты `api/tests/` без PostgreSQL (23 passed); как синхронизировать,
  тестировать и запускать — `api/README.md`.
- Пробел контракта закрыт решением оркестратора (detail S2a1, пункты A–F):
  в `docs/API.md` добавлен класс `internal` (500) и правило «method, не
  объявленный для path, — неизвестный маршрут, `404 not_found`, без
  `Allow`». Карта `HTTPException` — явный список: 400 → `invalid_request`,
  401 → `unauthenticated`, 423 → `locked`, 404/405 → `not_found`, всё
  прочее → 500 `internal`. У 400 два класса; `invalid_parameter` выдаёт
  только проверка параметров отчёта.
- Ревью glm-5.3: проход 1 — пять находок (500 без конверта и trace-заголовка,
  заглушённый `uvicorn.error`, 405 без charset, дрейф трёх транзитивных
  пакетов lock, подпись в README), все применены; проход 2 — пять
  опровергнуты как исправленные, две мелкие (таймаут теста занятого порта
  20 → 90 с на холодном старте, неточный комментарий) применены;
  проход 3 чистый. Полный гейт GREEN на дереве `f032e362cc`.

## S1d: результат

- Исполнитель grokw (grok-4.6 xhigh) создал 14 capability-файлов в
  `docs/specs/`: auth, connections, sql-validation, execution, catalog,
  authoring, publication, drill, export, admin, extensions, ui-shell,
  report-screen, operations. Итого 67 requirement / 92 scenario;
  `specs check` — OK.
- Индекс и матрица покрытия лежат в `docs/SPECS_INDEX.md`, а не в
  `docs/specs/README.md`. Причина: контроллер (`mf_specs.py`, `specs_files`)
  разбирает каждый `.md` под `docs/specs/` как capability. README без
  `## Requirement:` валит `specs check`. В `docs/specs/` кладутся только
  файлы `<capability>.md`. Дефект контура записан через `defect --area specs`.
- Вселенная покрытия (тест извлекает её из контрактов заново):
  8 UX + 9 UI + 7 M-* + 69 SEC-* + 21 SI = 114 ID. Каждый ID покрыт хотя бы
  одним scenario. Тест `tests/test_specs_coverage.py` — 13 passed, включая
  in-memory негативы на каждое семейство правил.
- Контракты в S1d не менялись. `spikes/aggrid_infinite/run_checks.py`
  только отформатирован: он был закоммичен в S1b5 без `ruff format` и валил
  fast-гейт. Scope allow записан.
- Ревью glm-5.3, проход 1: три находки, все применены в ремонте 1 —
  устаревший раздел S1d в этом файле, неполная цитата расхождения в
  SPECS_INDEX, два недостающих негативных теста.
- Расхождение контрактов (раздел «Расхождения контрактов» в
  `docs/SPECS_INDEX.md`): «произвольный / подмена target → 403» стоит в
  `docs/ACCEPTANCE.md` §2 и заголовке §9 UX-3 и в DoD S8 `plan.md`.
  Рабочий текст — §9 UX-3 шаги 2–3 и DrillRequest в `API.md`: 403 `denied`
  для чужого `link_id`, 400 `invalid_request` для лишних полей. Спека
  `docs/specs/drill.md` следует `API.md`. Поправить формулировку в detail
  задачи S8 при её заведении.

## Фаза 1: заведённые задачи и настройка гейта

S2a (plan.md) разбит на три задачи, 1 задача = 1 коммит,
`spec_refs: operations`:

- S2a1 — `api/` uv-проект (`sqlplus`, src layout, точные pins ADR-001),
  конфиг из env, JSON-логи с `trace_id` по allowlist SECURITY §6.2,
  `/health/live`, Selector loop на Windows.
- S2a2 — Alembic `0001` из DDL `docs/DATA_MODEL.md` (статичная копия).
  Тест эквивалентности каталога с DDL документа, все `sql-test` блоки,
  round trip upgrade/downgrade/upgrade, `/health/ready`.
- S2a3 — заглушки всех 49 не-health эндпоинтов (501 в runtime, в OpenAPI не
  объявлен). Проверка path-идентификаторов даёт 404, плюс
  `tools/openapi_diff.py` против `API.md`.

S2b (plan.md) разбит на три задачи. У всех `spec_refs: auth`, у S2b3 ещё
`operations`. Задачи заведены 2026-09-19, все три закрыты.

- S2b1 — login (Argon2id, lockout с `FOR UPDATE`), выпуск session и CSRF,
  cookie, guard сессии с idle refresh, `GET /auth/me`, `GET /auth/csrf`,
  строгие JSON-тела (400 `invalid_request`, без 422).
- S2b2 — CSRF и role gate в guard, logout, logout-all, смена пароля,
  политика пароля, сервисная операция смены роли и активности с отзывом
  сессий.
- S2b3 — сброс пароля подписанным токеном; CLI `sqlplus admin create`,
  `sqlplus admin reset-link`, `sqlplus sessions revoke-all`; формат
  `SQLPLUS_SECRET_KEY`.

S2c (plan.md) разбит на четыре задачи, заведены 2026-09-23. У всех
`spec_refs: connections`, у S2c1 ещё `operations`. Закрыты S2c1
(`58191ea`), S2c2 (`009b8e1`), S2c3 (`08182aa`) и S2c4 (`66e1232`).

- S2c1 — keyring, AEAD-envelope секретов подключений и расширений, CLI
  `sqlplus secrets rotate`.
- S2c2 — runtime подключений: секрет, connect, test, grant audit, пул.
- S2c3 — admin API подключений и курсор списков.
- S2c4 — ACL подключений и проверка `can_use`.

Там же заведена S3a — bind rewrite и AST-валидация SQL
(`spec_refs: sql-validation`). S3b (L) в наброске разбит на пять задач:
`.myflow/orchestrator/S3b-split-outline.md`.

Решения оркестратора по пробелам контрактов записаны в detail задач:

- D1 — все auth-времена идут из инжектируемых часов приложения, а не из
  default базы;
- D2 — секреты session и CSRF по 32 байта в unpadded base64url, hash —
  SHA-256 строки;
- D3 — `session.ip` и `user_agent` остаются NULL;
- D4 — у cookie нет `Max-Age`/`Expires`, срок держит сервер;
- D5 — политика пароля: 15..1024 символов (NIST SP 800-63B-4);
- D6 — неверный `current_password` при смене пароля даёт 400
  `invalid_request`, а не 401;
- D7 — `SQLPLUS_SECRET_KEY` — 32 байта в unpadded base64url; ключ токена
  сброса выводится из него через HKDF;
- D8 — `SQLPLUS_PUBLIC_ORIGIN` задаёт origin ссылки сброса;
- D9 (S2c1) — AEAD-библиотека `pycryptodomex==3.23.0`: у `cryptography`
  ≥ 49 нет wheel для Intel macOS;
- D10 (S2c1) — версия активного ключа — `SQLPLUS_SECRET_KEY_VERSION`,
  ключ envelope — HKDF-SHA256 с info `sqlplus:v1:secret-envelope`;
- D11 (S2c3) — курсор списков подписан HMAC-SHA256, ключ — HKDF с info
  `sqlplus:v1:list-cursor`;
- D12 (S2c2) — у test и grant audit подключения общий лимит 10 с;
- D13 (S2b3) — MAC ссылки сброса покрывает SHA-256 от hash пароля;
- D14 (S2c2) — `lease(connection_id, load_row, *, timeout_s)`:
  - каждая попытка перечитывает зафиксированную строку и привязывает её
    к generation этого id;
  - generation растёт при `invalidate` и при каждом retirement из-за
    более новой строки;
  - `load_row` читает свежим snapshot на каждый вызов;
  - PATCH сначала делает commit, затем вызывает `invalidate`;
- D15 (S2c2) — лимит lease у вызывающего абсолютный: если до выдачи
  соединения он истёк, это `queue_timeout`, даже пока идёт connect, и
  здоровый пул из-за этого не уходит в retirement. Исключение тела lease
  проходит тем же объектом. Release не делает commit и всегда возвращает
  соединение в пул;
- D16 (S2c2) — connect к target ждёт готовности на запись до первого
  `connect_poll()`. Без этого на Windows (psycopg 3.3.5, SelectSelector)
  отказ закрытого порта ждал deadline, теперь он `connection` за 2 с.

Проверено на uv 0.8.23: `uv sync --no-build` отказывается ставить editable
сам проект. Проверка «только wheels» делается командой
`uv sync --directory api --frozen --no-build --no-install-project`, тесты —
`uv run --directory api --frozen pytest -q`.

Гейт под `api/` настроен 2026-09-18, после коммита S1d (`config set`,
причины записаны в журнал):

- `gate.focus_cmd` = `uv run --project api --frozen python -m pytest -q
  {focused_tests}`: focused-тесты идут из корня репозитория в venv `api`,
  корневым тестам нужен только pytest + stdlib.
- fast `api-sync` = `uv sync --directory api --locked --no-build
  --no-install-project`: lock соответствует `pyproject.toml`, все сторонние
  пакеты ставятся из wheels. full `api-pytest` = `uv run --directory api
  --frozen pytest -q`. Оба шага — с `if_exists: api/pyproject.toml`.
- Форматировать и линтовать корневым `python -m ruff` (0.15.22), который
  проверяет гейт, а не ruff 0.16.7 из venv.
- Остальные слайсы фазы 1–3 заводить по мере подхода. Переносить DoD из
  `plan.md` и `spec_refs` из `docs/SPECS_INDEX.md`. Требования для пунктов
  DoD, которых ещё нет в capability-спеке, писать в самом слайсе до кода.
  Пример: в S2a1/S2a3 — `operations.md`, trace-id/log allowlist, OpenAPI
  = API.md, 404 на malformed id.
- Пробел контракта: формат `SQLPLUS_SECRET_KEY` закрыт в S2b3 (решение
  D7), источник текущего `key_version` — в S2c1 (решение D10:
  `SQLPLUS_SECRET_KEY_VERSION`, записано в API.md и DATA_MODEL).

## Проверенное состояние фазы 0

- S1c: все 17 находок пяти spike README отражены в `docs/EVIDENCE.md` и
  документах-владельцах. Выбраны TypeScript 6.0.3 и
  `argon2-cffi-bindings==25.1.0`; ADR-C2=4, ADR-C5=5, Custom axis B=114.
  Kill-criteria не сработал; GO на S2a. Осталось 21 ядровой слайс:
  1 S + 16 M + 4 L, 35–59 рабочих дней с 20 % резервом.
- S1b1–S1b5: toolchain, SQL tokenizer/pglast (121 case), execution и
  cancellation, byte/cell caps, AG Grid Infinite Row Model. Цифры и команды —
  в `spikes/*/README.md` и `docs/EVIDENCE.md`.
- R1 Astra: 13 findings исправлены, открытых high нет. R1-A07 блокирует
  S6b/S7a до exact chart schema; причина и DoD — в plan S6b.
- CONTRACTS_INDEX: 51 endpoint, 19 таблиц/189 полей; `docs/API.md` — 22 error class (класс `internal` добавлен в S2a1).
- Полный `pytest tests` на Windows гонять только из окружения, где
  `shutil.which("bash")` находит Git Bash (`C:\Program Files\Git\usr\bin`),
  а не WSL-shim из System32. Из Bash-инструмента Claude Code это так
  (проверено 2026-09-18).
- Код продукта: `api/` в `main` — S2a1 (`/health/live`), S2a2 (Alembic
  `0001`, `/health/ready`), S2a3 (маршруты всех строк `API.md`), S2b1
  (login, `/auth/me`, `/auth/csrf`), S2b2 (logout, logout-all, смена
  пароля), S2b3 (сброс пароля, операторский CLI) и S2c1 (keyring,
  envelope секретов, `secrets rotate`). 42 строки пока заглушки 501.
  `web/` ещё не создан.

## Завершённые слайсы

S0a `8abf08d`, S0b `ae64950`, S0c `3aefc0d`;
S1a1 `79496ea`, S1a2 `a3471b5`, S1a3 `3709dfe`,
S1a4 `cdfa37a`, S1a5 `315b898`, S1aR `cdf060f`, S1b1 `d29ff7c`,
S1b2 `14af3b7`, S1b3 `5f677d3`, S1b4 `a65fdd0`, S1b5 `0112120`,
S1c `32850bc`, S1d `5eb108f`, S2a1 `75e5d9a`, S2a2 `6e883bd`,
S2a3 `3152115`, S2b1 `4a344aa`, S2b2 `c22d47f`, S2b3 `f7d6ab2`,
S2c1 `58191ea`, S2c2 `009b8e1`, S2c3 `08182aa`, S2c4 `66e1232`,
S3a `0964fa1`, S3b0 `e0ce1fa`, S3b1 `88ade46`.
Описание результатов —
`README.md`.

## Машины и ограничения

- Последнее указание владельца: на Windows не разворачивать WSL, Docker
  и подобное окружение; для этого использовать Mac. Не запускать локальные
  `bash`/WSL и не переносить старые shell-команды ожидания на Windows.
- Память Windows: 15,5 ГБ. 2026-09-18 Claude Code дважды снимал фоновое
  ожидание job'а: при 80–87 % занятости и при 75 %; 2026-09-19 — при 79 %
  (ожидание ревью Codex). Сами job'ы (detached runner) выживали. Снятое ожидание не перезапускать без слова владельца;
  статус проверять разово (`$MF job status <id>`). Перед длинным прогоном
  проверять свободную память.
- Кто делит с нами память: 5 сессий Claude Code (≈0,65 ГБ каждая), grok-
  писатели других проектов, pytest соседних проектов (`D:\AB-TEST-new`,
  `D:\Auto_BI_new`, до 0,9 ГБ). Чужую сессию Claude Code закрывает только
  владелец: классификатор auto-режима блокирует `taskkill` чужого дерева.
- Playwright MCP у grok выключен 2026-09-18 (решение владельца, ради
  памяти). Он приходил из `~/.claude.json` и поднимал на каждого
  grok-писателя цепочку node ≈170 МБ. В обоих `~/.grok*/config.toml`
  стоит `disabled_mcp_servers = ["playwright"]`, рядом бэкапы
  `config.toml.bak-20260918-playwright`. Проверка — `grok mcp doctor
  --json`. Вернуть — `GROK_HOME=<дом> grok mcp enable playwright`.
  У Claude Code Playwright остался.
- Windows: уже установлен EDB PostgreSQL 16.15, порт 5432.
  Системный Node 22 не заменять; Node 24.21.0 лежит в `.tools/`.
  uv 0.8.23 — в Scripts системного Python 3.13.7.
- iMac: `julia@192.168.1.133`, macOS 13.7.8, Intel Core i5-7500 3.40 GHz,
  RAM 8 GiB (`hw.memsize=8589934592`), системный Python 3.9.6.
- Наш кластер iMac: Postgres.app 16.15, порт 5433,
  `~/Library/Application Support/Postgres/var-16-sqlplus`;
  бинарники `/Applications/Postgres.app/Contents/Versions/16/bin`.
- iMac toolchain: Node 24.21.0 в `~/.local/node24`, uv 0.11.21 в
  `~/.local/bin`, управляемый Python 3.13.13.
- Не трогать чужой PostgreSQL 14 на `127.0.0.1:55432` и бота `~/atv2`.
  Исторические PID не считать текущими; перед экспериментом проверить
  слушатели, после — сохранность чужого кластера.
- Файлы среды на Mac — `~/sqlplus_env`; подробные команды и результаты
  обеих машин — `env/README.md`. Сборка Northwind пересоздаёт базы:
  не запускать её только ради повторного подтверждения старого результата.
- Пароли — только pgpass; данные `env/data/` и секреты не входят в Git.
- Удалённую проверку держать в одном SSH-вызове до завершения с явным
  итогом; не опрашивать лог повторными SSH-командами.

## Контроллер и роли

Состояние вне Git: `.myflow/state.json`, `checkpoint.md`, `tasks.json`,
`blocked.md`; отчёты — `.myflow/reviews/` и `.myflow/reports/`.
Контроллер: `C:/Users/uedom/.claude/skills/myflow_new/scripts/myflow_new.py`.
Сначала сверять эти файлы с Git, затем выбирать незавершённую задачу.

Роли с 2026-09-23 (решение владельца: писатель GLM-5.3 xhigh, grok
недоступен):

- writer — `opus-cli · glm-5.3 xhigh`, первый в цепочке; запуск только
  с префиксом окружения из «Как продолжить», п. 4. Дальше в цепочке —
  `grokw` и `grok` (недоступны), `opus-high`, `terra`, `sonnet`. С 24.09
  доступен только Codex: писатель — `writer --use terra-xhigh`, ревью —
  `review-run --use codex` (S2c2).
- reviewer — в config первым стоит `glm-5.3`. При писателе GLM это тот
  же движок, поэтому ревью идёт через `review-run --use codex`.
  2026-09-19 glm-5.3 и grok недоступны (слова владельца; glm падает с
  `unrecognized_model`), владелец указал на Codex. В S2a2, S2a3 и S2b1 ревью
  шло через `review-run --use codex`, писатель — `writer --use opus-high`;
  S2b2 — писатель GLM-5.3, ревью Codex. В S2b3 GLM упал посреди слайса
  (23.09): писатель — `writer --use opus-high` («используй то, что
  есть»), ревью — Codex. Config ролей не менялся.
- reviewer2 — fable medium.

Дефекты контроллера: `D:/Runbook/issues/issues21.md` и журнал `defect`.
Проверять фактические шаги и exit codes: статус GREEN сам по себе не
доказывает gate. Локальные коммиты — после свежей проверки, staging только
явных путей.
