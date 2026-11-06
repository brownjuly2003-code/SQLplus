# S13 — нагрузка на ×1M и регрессия бюджетов (S13a–S13e)

Срез 2026-10-27 поверх `77d5487`, без MyFlow. Повод — п. 3 HANDOFF: S13 по
`plan.md`. Здесь тесты нагрузки через настоящий процесс api и защита
дефолтов бюджета тестом. S13c (2026-10-28, `1220853`) — замеры на iMac,
`docs/PERF.md` и серия M-FIRST ×1M. S13d (2026-10-28) — M-FIRST на Windows и
матрица PostgreSQL 16/17/18, раздел «S13d». S13e — grant audit видит
привилегию `MAINTAIN` PostgreSQL 17, раздел «S13e».

- [x] `api/tests/test_load_s13.py` на `northwind_1m`: `M-POOL`, очередь
  `max_concurrency=2`, fairness, пять одновременных пользователей,
  `M-MEM-EXPORT` для одного и трёх экспортов.
- [x] Регрессия бюджетов: `api/tests/test_budget_parity_s13.py` — код равен
  `EXEC_PIPELINE.md` §6.1–6.2 и `ACCEPTANCE.md` §7.7.
- [x] Сценарии в `docs/specs/execution.md` и `docs/specs/export.md`.
- [x] Замеры по протоколу §7 (3 warm-up, 20 повторов) на iMac в покое и
  `docs/PERF.md` — S13c.
- [x] M-FIRST ×1M в браузере: серии ×100k и ×1M в одном прогоне, пороги
  Windows и правило масштаба — pass (S13d).
- [ ] ±15 % M-FIRST к записи S6b: на Windows под чужой нагрузкой сервер
  +191 %, без браузера путь run не медленнее S6b; нужен повтор в покое.
- [x] Матрица PostgreSQL 16/17/18 (S13d): на iMac весь API-набор pass на
  трёх версиях; на Windows падений по версии нет, бюджеты времени тестов под
  чужой нагрузкой падают и на 16.
- [x] Grant audit видит `MAINTAIN` PostgreSQL 17+ и даёт warning (S13e,
  SEC-S2C-10).

## Решение

- Процесс api — отдельный процесс `run_serve` с одним воркером (§7.1). Его
  pid пишет сам интерпретатор: на Windows python из venv — launcher, и RSS
  и «без рестарта» у launcher были бы чужими.
- База — `northwind_1m` (§4.5), роль `northwind_ro`. Модуль проверяет
  1 002 075 строк и отсутствие индекса по `unit_price`, `quantity`;
  недоступная база — FAIL, не skip.
- Тяжёлый запрос — self-join `order_details` по `unit_price` и `quantity`.
  В нём не меньше 465 × 1 002 075 строк, а групп не больше 77, меньше
  страницы: первому FETCH нужен весь join, и план с быстрым стартом его не
  обходит. Preview при публикации (`max_order_id = 10248`) соединяет три
  строки с тремя.
- Отчёты публикуются через API S4b: draft, preview, seal, publish, ACL.
  Текст REF-3 тот же, что в `web/tests/report_fixture.py`, это проверяет
  отдельный тест.
- Очередь (§7.7): подключение с `max_concurrency=2` и
  `queue_timeout_ms=7000` в своём `default_budget`, пять пользователей с шагом
  0,3 с. С дефолтными 10 000 мс пятый дождался бы слота около 10 с и не
  получил бы `queue_timeout`. Активные backend цели считает
  `pg_stat_activity` каждые 50 мс.
- Fairness (`EXEC_PIPELINE.md` §7.1): A шлёт восемь тяжёлых запросов с
  `timeout_ms=3000` в подключение F (`max_concurrency=4`), B через 0,6 с —
  короткий в F, C через 1 с — короткий через другое подключение. B обязан
  войти не позже 1,5 с после первого освобождения слота F: при FIFO
  запросов он ждал бы ещё около 3 с, за остатком A.
- Пять пользователей одновременно открывают первую страницу REF-3 на ×1M.
  В режиме evidence p95 худшего `duration_ms` раунда сравнивается с
  серверным порогом M-FIRST машины (§7.6: iMac 600 мс, Windows 300 мс).
  Обычный прогон проверяет только страницы: время держится лишь на машине
  в покое.
- Память (§7.2). Каждый тест памяти поднимает свежий процесс api над той же
  базой. Baseline снимается один раз, до первого экспорта; warm-up и повторы
  меряют peak от него. Почему так — в разделе «Тесты и мутации».
- Режим evidence (`SQLPLUS_UPDATE_EVIDENCE=1`): 3 warm-up и 20 повторов,
  JSON `docs/evidence/s13-*-<machine>-1m.json` с SHA-256 исходников, load
  average и swap машины. Вне iMac и Windows — FAIL. Обычный режим — 1 warm-up
  и 1 повтор. `.myflow/orchestrator/imac_e2e.sh --evidence` (локальный
  инструмент, вне git) копирует записанные файлы обратно и после
  проваленного прогона.
- Parity бюджетов — равенство в обе стороны: более строгий дефолт тоже
  меняет замеры S13, поэтому он меняется только вместе с `EXEC_PIPELINE.md`
  §6.1 и `ACCEPTANCE.md` §7.7. Тест сверяет `PROFILE_DEFAULTS` с таблицей
  §6.1, дефолты `resolve_budget` и DDL `connection.max_concurrency` — с её
  строками admission, потолки 32 и 16 — с §6.2, а шесть строк §7.7 — с
  профилями view, drill, preview и export.

## Результат на iMac

Обычный режим под чужой нагрузкой. Процесс RAG_Support_Assistant держал
370–384 % CPU и 1,3 GB RSS, load average был 4,7–5,5 на четырёх ядрах. Это
проверка поведения, а не замер.

- `test_load_s13.py` и `test_budget_parity_s13.py` на итоговом рабочем
  дереве — 10 passed за 80,1 с. Дольше всех три экспорта (34,1 с) и один
  (18,3 с), затем очередь (11,0 с) и fairness (6,8 с).
- RSS свежего api до нагрузки — 146,5 MiB. Один экспорт 200 000 строк — peak
  на 1,8 MiB выше baseline (warm-up 1,5), три одновременно — на 3,5 MiB
  (warm-up 2,9). Числа — из прогона с временной печатью, в тесте её нет.

## Тесты и мутации

Мутации на iMac, по одной на прогон, после каждой — откат через git:

| мутация | где | результат |
|---|---|---|
| слот пользователя не ждёт | `admission.py` | fairness FAIL: B вошёл через 3,1 с после первого завершения A, граница 1,5 с |
| предел подключения ×10 в admission и в pool registry | `admission.py`, `targets.py` | очередь FAIL: пятый получил `timeout` вместо `queue_timeout`; fairness FAIL: B вошёл через 0,035 с, тест ждёт больше 1 с |
| `queue_timeout_ms` не действует, остаётся overall deadline | `admission.py` | очередь FAIL: пятый получил `timeout` |
| соединение не возвращается в pool | `targets.py`, `_release` | `M-POOL` FAIL: третий запуск получил `queue_timeout`, два соединения pool ушли на preview фикстуры |
| экспорт держит все полученные строки до конца | `stream.py` | три экспорта FAIL: 220,7 MiB; один экспорт проходит: 90,8 MiB |

Pool registry держит тот же предел (`max_size=max_concurrency`,
`EXEC_PIPELINE.md` §7.1), поэтому мутация предела снимает его в обоих слоях.

Parity — 8 мутаций локально, каждая роняет тест: view `timeout_ms` 6000;
export `row_cap` 250 000; view `queue_timeout_ms` 20 000; view `cell_cap`
32 KiB (строже); `MAX_USER_CONCURRENT_RUNS` 32; `MAX_CONNECTION_CONCURRENCY`
64; дефолт `connection_max_concurrency` 8; export `row_cap` 250 000 только в
таблице §6.1.

Протокол памяти нашла мутация «экспорт держит все строки». В первой версии
baseline снимался перед каждым повтором в общем процессе api, и один экспорт
под мутацией дал delta 4,0 MiB. Warm-up уже поднял RSS, освобождённая память
осталась в процессе, и повтор её переиспользовал; утечка между экспортами
так не видна совсем. Теперь baseline один, до первой нагрузки свежего
процесса — «baseline RSS процесса api до нагрузки» (§7) и шаги 1–2 §7.2.
Та же мутация даёт 90,8 MiB на одном экспорте и 220,7 MiB на трёх.

Порог `M-MEM-EXPORT` (baseline + 100 MiB, `ACCEPTANCE.md` §7.2 по
`plan.md` S9) сам по себе не отличает
потоковый экспорт (1,8 MiB) от экспорта, который держит все 200 000 строк
REF-3 (90,8 MiB). Такую регрессию ловит тест трёх экспортов. Порог не
менялся, решение за владельцем.

Корневой `tests/test_specs_coverage.py` — 13 passed. Secret scan рабочего
дерева — PASS: присваивание `SQLPLUS_SECRET_KEY` в env процесса api
переписано через индекс словаря, литерала там не было.

## S13d — M-FIRST на Windows и матрица PostgreSQL 17/18 (2026-10-28)

Решения владельца 2026-10-28. M-FIRST ×1M меряется на Windows, как назначает
§7.6, на нативной службе `postgresql-x64-16`; §7.6 не меняется. Матрица
PostgreSQL ставится на обе машины.

**M-FIRST.** Evidence-прогон на Windows (`1220853`): пороги машины на ×100k
и ×1M и правило масштаба — pass. ±15 % к S6b: клиент +3,7 % — pass, сервер
+191 % (35 → 102 мс) — fail. A/B без браузера показал, что путь run не
замедлился. HEAD в тихую минуту — медиана 22 и p95 33 мс, как запись S6b.
Под чужой нагрузкой медленнее все маршруты, у кода S6b — в десять раз.
Таблицы — [docs/PERF.md](docs/PERF.md). `docs/evidence/s13-m-first-windows-1m.json`
— запись этого прогона, `passed: false`.

Повтор 2026-11-06 (`6047b78`) с исключением Defender на время окна:
пороги и масштаб — pass, клиент +11,5 % — pass, сервер 35 → 80 мс — fail.
Ряд ×100k медленнее ряда ×1M (медианы 63,5 и 41 мс): под нагрузкой идёт
машина, а не код, на ней работали сессии других проектов. Запись
`s13-m-first-windows-1m.json` теперь от этого прогона, тоже
`passed: false`.

**Матрица.**

- Кластеры 17 и 18 ставит `env/pg_matrix.py` (stdlib, Python 3.9,
  идемпотентный): pgpass, `initdb`, старт, роли и `assist`, три базы
  northwind, `verify_env.py --major`. Бинарники и данные лежат в домашнем
  каталоге, порты 5434 и 5435, службы нет. Архивы и SHA-256 —
  `env/README.md`, раздел «Матрица PostgreSQL 17/18».
- `require_postgres()` требует версию из `SQLPLUS_TEST_PG_MAJOR`, по
  умолчанию 16: прогон матрицы, попавший на dev 16, падает, а не проходит
  молча. У `verify_env.py` для этого `--major`. `imac_e2e.sh
  --pg-major=17|18` поднимает кластер на время прогона и задаёт обе
  переменные.
- Находка. В PostgreSQL 17 `pg_database.daticulocale` переименован в
  `datlocale`. Первая установка 17 и 18 на обеих машинах упала на
  `assist_icu_locale` в `verify_env.py`, а `test_locale_case_folding.py`
  читал ту же колонку. Теперь оба выбирают колонку по версии сервера.
  Продуктовый код `pg_database` не читает.

| машина | набор | 16 | 17 | 18 |
|---|---|---|---|---|
| iMac | весь API-набор, 1852 теста | 1851 passed, 1 skipped, 483 с | 1851 passed, 1 skipped, 581 с | 1851 passed, 1 skipped, 477 с |
| Windows | executor-тесты, 21 файл, 777 тестов | 776 passed, 1 failed, 26 мин | 772 passed, 5 failed, 28 мин | 773 passed, 2 failed, 2 errors, 39 мин |

Executor-тесты — файлы `test_sqlcheck_s3a`, `test_execution_s3b1`
(и `_repair1`), `test_execution_s3b2`, `test_execution_s3b3`,
`test_run_s3b4`, `test_run_s3b5`, `test_targets_s2c2`, пять
`test_target_*_s12`, `test_link_target_acl_s12`,
`test_sql_adversarial_s12`, `test_preview_s4a`, `test_drill_s8a`,
`test_export_s9a`, `test_load_s13`, `test_locale_case_folding`,
`test_pg_major_s13`.

Падения Windows — бюджеты времени под чужой нагрузкой, а не версия сервера:

- admin-подключение тестов не уложилось в `connect_timeout=3`;
- пул api не уложился в свой таймаут — 503 на входе через 3,4 с;
- lease не уложился в 5 с;
- первые запросы очереди и fairness `test_load_s13.py` входили в слот дольше
  2 с: в полном прогоне на 17 — 5,1 и 3,4 с, на 18 — 5,1 и 4,9 с.

Контроль на dev 16 падает тем же. Полный прогон на 16 уронил тест TLS
(503 на входе). Затем восемь упавших тестов перезапущены отдельно на каждой
версии. На 16 и 18 упали очередь и fairness, на 17 не прошли пять из восьми.
Набор упавших меняется от прогона к прогону. На 16 очередь и fairness прошли
в полном прогоне и упали в перезапуске, тест TLS — наоборот. В те же часы на
Windows шли gate, pytest с coverage и mypy других сессий, `MsMpEng` занимал
до двух ядер. PostgreSQL заводит процесс на каждое соединение, а запуск
процесса на этой Windows утром занимал 1,4–4,3 с. Поэтому API-набор с
2026-10-03 идёт на iMac.

Мутации `api/tests/pgutil.py`, обе убиты `test_pg_major_s13.py` на dev 16:
версия 16 зашита вместо `SQLPLUS_TEST_PG_MAJOR`; неизвестная версия не
отклоняется. RED `verify_env.py` — первая установка 17 и 18 до исправления
колонки.

## S13e — grant audit и привилегия MAINTAIN PostgreSQL 17 (2026-10-28)

Вторая находка матрицы, уже в продукте. PostgreSQL 17 добавил привилегию
таблицы `MAINTAIN` и роль `pg_maintain`: VACUUM, ANALYZE, CLUSTER, REFRESH
MATERIALIZED VIEW, REINDEX и LOCK TABLE в любом режиме. Grant audit D12
(`api/src/sqlplus/targets.py`) перечислял привилегии таблиц до `TRIGGER` и
`MAINTAIN` не спрашивал. Проба на 17 и 18 в откатываемой транзакции: у role
только с `MAINTAIN` `has_table_privilege` даёт `t`, а audit не возвращает ни
одной строки, warning нет. Та же role в read-only транзакции взяла LOCK
ACCESS EXCLUSIVE и выполнила REFRESH MATERIALIZED VIEW. PostgreSQL 16 такого
имени не знает: «unrecognized privilege type».

Контракт не меняется: SEC-S2C-04 уже требует `write_capability_warning=true`
для write capability. С `server_version_num` 170000 запрос таблиц спрашивает
`MAINTAIN` и в списке привилегий, и в фильтре строк; на 16 запрос байт в
байт прежний. Warning считается как раньше: любая привилегия таблицы, кроме
`SELECT`. Новый сценарий SEC-S2C-10 — в `docs/specs/connections.md`, строки
— в `docs/SECURITY.md`, `docs/API.md` и `docs/SPECS_INDEX.md`.

Тесты — `api/tests/test_grant_audit_maintain_s13.py`:

- role только с `SELECT` — без warning, на всех версиях;
- `MAINTAIN` на одном materialized view — в списке и warning (17+);
- членство в `pg_maintain` — `MAINTAIN` на каждой таблице и warning (17+);
- запрос спрашивает `MAINTAIN` только с 17 — без базы.

На 16 два теста 17+ пропускаются. RED на Windows 17 до исправления — 3
failed, 1 passed.

| прогон | 16 | 17 | 18 |
|---|---|---|---|
| Windows: новый модуль, `test_grant_audit_extensions_s12.py`, два теста audit из `test_targets_s2c2.py` | 8 passed, 2 skipped | 10 passed | 10 passed |
| iMac: на 16 весь API-набор, на 17 и 18 — девять файлов с grant audit | 1853 passed, 3 skipped, 464 с | 263 passed, 67 с | 263 passed, 70 с |

Мутации `targets.py`, 6 из 6 убиты новым модулем: `MAINTAIN` убран из
фильтра строк; убран из списка привилегий; спрашивается с 16 (прогон на 16);
спрашивается только с 18; версия сервера не учитывается; warning не
учитывает `MAINTAIN`.

## Открыто

- ±15 % M-FIRST к S6b на Windows в покое: команда — в
  [docs/PERF.md](docs/PERF.md), `-g "S13 M-FIRST"` обязателен. Повтор
  2026-10-28 в 16:21 UTC снова не в покое: `MsMpEng` держал 50–207 % ядра,
  ×1M по клиенту 1114 мс — выше порога; запись осталась от 09:36, разбор —
  PERF.md. Нужен выбор Юли: тихое окно, исключение Defender или другой
  протокол.
- Executor-тесты на Windows на 16, 17 и 18 в тихое окно: под чужой нагрузкой
  падают бюджеты времени, и чистого прогона на Windows пока нет.
- Кластеры 17 и 18 остаются на обеих машинах: около 280 MiB данных на
  кластер; на iMac ещё по 390–403 MiB Postgres.app. На iMac они остановлены и
  поднимаются `imac_e2e.sh --pg-major` на время прогона. На Windows
  остановка — `python env/pg_matrix.py ... --stop`.
