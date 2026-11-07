# SQLplus — текущая передача

Текущая сессия — 2026-11-06/07, доработка S14/S15 без агентов: «продолжи доработку», запрет параллельных агентов — глобальное правило и сессия 11-01. Работа шла в main. Push не было: PASS полного `ci_local` со штампом нет, `git log origin/main..HEAD` — 45 коммитов вместе с этим HANDOFF.

Сделано, по пунктам «Открыто» прошлой сессии:

- **П. 1. S14a3c по ревью** — `1af6c5d`: reviewed-тексты лицензий, marker для проверяемого окружения, toolchain в `provenance.py verify` ([s14a-supply.md](../s14a-supply.md)).
- **П. 2. npm** — `bcbbd4d`; **п. 3. Контракт M-SHUTDOWN** (35, 44 и 60 с) — `bc13fce`.
- **П. 4. Расхождения.** (а) и (б) — правка бюджета с тестами, `13d0ce5`: слой проверяется по своему потолку и даёт kind `min(профиль, слой)`; корневой тест потолков — `8f73dad`. (в), (г), (д) — документы под код, `88fac70`: ACCEPTANCE §4, SCREENS §2.2, ADR-001 ([s15-docs.md](../s15-docs.md), «Находки»).
- **П. 5. ADMIN** — `4ee42ac`: `sqlplus revisions export-all` (§6.2, §6.5), срок остановки §8.4 — 60 с.
- **README и CHANGELOG** — `6047b78`.
- **П. 9. M-FIRST на Windows** — `5a1cc76`. Окно с исключением Defender: Юля была у машины, оба запроса UAC подтвердила. Пороги и правило масштаба — pass, клиент +11,5 % — pass, сервер 35 → 80 мс — **fail**. Ряд ×100k оказался медленнее ряда ×1M, значит под нагрузкой машина, а не код: шли сессии других проектов, claude ×6 и codex ×3. Исключения сняты, `D:\SQLplus` на месте ([docs/PERF.md](PERF.md), [s13-load.md](../s13-load.md)).
- **П. 7. Алерты вручную на iMac** — `ceb5346`: все семь проверок дали ожидаемое состояние и exit ([s14b-ops.md](../s14b-ops.md), «Алерты вручную»). Скрипт — `.myflow/orchestrator/s14b_alerts.sh`.
- **П. 8. Гейт.**
  - Лёгкие шаги на Windows — зелёные.
  - API-набор на iMac по `5a1cc76`: 2040 passed, 1 failed, 4 skipped. Упал тест очереди S13 под чужой нагрузкой; на `73c140d`, коммите зелёного evidence, он падает так же, а отдельно проходит на обоих.
  - web-e2e: 323 passed, 5 failed. Первый тест упал по таймауту 90 с на холодном старте, остальные четыре — каскадом в спеках расширений; три эти спеки отдельно — 10 passed.
  - Полный `ci_local.py --runner linux` не стартовал: 12 попыток за час (15:53–16:57 по Windows), каждый раз «host busy» — на Mac свободно 3,2–3,5 ГБ, а VM нужно 4. Все профили colima остановлены, lock свободен, память держит компрессор macOS под чужой нагрузкой. `CI_LOCAL_VM_MEM` не снижал: это обход защиты хоста.
  - 2026-11-07: два полных прогона стартовали без «host busy», PASS со штампом ни один не дал — разбор ниже, «Первые полные прогоны `ci_local.py --runner linux`».
- **П. 6. deploy-check.** Отдельный прогон не дождался раннера: мой `timeout` в 50 мин. `deploy-check.yml` идёт на push и входит в полный `ci_local`.
- **Решения Юли 2026-11-07**, выбранные варианты дословно: ci_local — «Подождать Мак (Recommended)»; матрица PostgreSQL — «Засчитать по Маку (Recommended)»; M-FIRST — «A/B в одном окне (Recommended)»: «Сменить протокол: код S6b и HEAD подряд на одной машине в одно окно, сравнивать между собой. Ты меняешь DoD S13.»
- **S13 закрыт** — `77c9da2`. ±15 % M-FIRST по серверу — A/B кода S6b `bce9c5f` и HEAD в одном окне на Windows, `web/tests/mfirst_ab.py`: 31 → 32 мс, +3,2 % — pass; прогоном раньше 21 → 20 мс. Клиент к записи S6b +11,5 % — pass. Матрица засчитана по iMac, Windows-прогон executor-тестов снят. Правило — ACCEPTANCE §7.6; спек `S13 M-FIRST` держит ±15 % к записи S6b только по клиенту ([docs/PERF.md](PERF.md), [s13-load.md](../s13-load.md)).
- **Первые полные прогоны `ci_local.py --runner linux`**, 2026-11-07 ([s14b-ci.md](../s14b-ci.md), «Первые полные прогоны»).
  - `77c9da2` — FAIL. Новый корневой тест не был в `ci.yml`. 164 API-теста упали: хелперы пароля northwind без `PGPASSFILE` знали только pgpass из `%APPDATA%`, а на Linux он в `~/.pgpass`. В `web-e2e` контейнер не разрешил имя `cdn.playwright.dev`. Исправлено в `608c7c9`.
  - `608c7c9` — 9 job из 10 ok. Локальный `ci_local.py` потерял ssh к Mac, у которого не осталось памяти, и записал INCOMPLETE «lost» без штампа; итог прочитан из `state/summary.tsv` на Mac. `web-e2e`: 325 passed, 3 failed — серии M-FIRST вне машин §6 и вкладка теста «editor narrow», видимая на 99,3 %. Исправлено в `a35531f` (на Windows narrow — 1 passed); полного прогона по нему ещё нет.

Открыто, по порядку:

1. Полный `python C:/Users/uedom/.claude/scripts/ci_local.py --repo D:/SQlplus --runner linux` по HEAD — один раз, через `run_in_background`, когда на Mac свободен lock и есть 4 ГБ под VM. В отчёте проверить список jobs (их 10) и штамп в `.git/ci_local/`, после PASS — push. Если локальный `ci_local.py` снова запишет «lost», итог прочитать на Mac в `~/ci_local/SQLplus_<ts>/state/summary.tsv`, но штампа такой прогон не даст.
2. Evidence M-FIRST ×100k и ×1M на iMac (§7.6, S15): `imac_e2e.sh --evidence web/tests/report-performance.spec.ts`, когда Mac свободен.
3. S15: версия 1.0.0rc1 (`api/pyproject.toml`, `web/package.json`), дата записи CHANGELOG, полный ACCEPTANCE на iMac с ручным повтором `M-INSTALL`, R4 sol. Тег `v1.0.0-rc1` подписывает владелец.
4. Цепочку `OnFailure=` проверить на первом Linux-развёртывании по `docs/DEPLOY.md` §9.1.
5. Worktree `.claude/worktrees/agent-*` удалять или нет — решает владелец.

Среда, 2026-11-06/07:

- A/B M-FIRST: `python web/tests/mfirst_ab.py` клонирует S6b и HEAD в `.tmp/mfirst_ab/` с `.venv` в каждом, поднимает фикстуры на 8765 и 8766 (нужна служба `postgresql-x64-16`) и в конце удаляет свои базы `--cleanup`. Клоны остаются — удалить после прогона.
- Mac занят прогонами других проектов (VM colima, мутации nl-sql, pytest autobi). Тест очереди S13 и `test_one_user_does_not_block_the_others` падают по таймингу. На холодном старте web-e2e фикстура `slow_query` с `timeout_ms: 100` может не подняться, а первый тест — упасть по таймауту и потянуть за собой спеки расширений. Упавшее гонять отдельно.
- `ci_local` отвечает «host busy», если VM не хватает 4 ГБ: повторять позже. Не оборачивать `ci_local` в `timeout`: оборванный прогон оставляет на Mac `linux.sh` в очереди.
- В `~/.pgpass` на Mac пароль `assist_app` есть только для базы `assist`. Для своей базы — копия файла и `PGPASSFILE`, как в `s14b_alerts.sh`.

Предыдущая сессия S14 «Поставка и эксплуатация» — 2026-10-31/11-01: без агентов («Продолжи доработку, не запускай агентов параллельно»), остановлена на границе — Юля перезагружала Windows-машину. Всё сделанное — в main, push не было: `git log origin/main..HEAD` — 29 коммитов вместе с прошлой сессией.

- Интеграция трёх веток агентов: S14a3b — `6647851`, `a6ae661`, `589637c`, `3413724`; S14b2 — `991b23d`, `92fff56`; S15a — `46f5638`, `5ca7cb6`. Worktree `.claude/worktrees/agent-*` перенесены, но не удалены — удалять или нет, решает владелец.
- Доработка S14b1 по ревью — `e8289d1`.
- Юниты `sqlplus-alerts` и `sqlplus-metrics` (`.service` и `.timer`), пример уведомителя `sqlplus-notify@.service`, `OnFailure=` у всех юнитов таймеров. Документы: `docs/DEPLOY.md` (все шесть таймеров в установке, обновлении, копии, восстановлении и ротации; §9.1 «Уведомитель» с проверкой), ADMIN §8.1, OPS «Алерты» и ротация ключа, CHANGELOG — `0d50da2` ([s14b-ops.md](../s14b-ops.md) «Юниты»; 67 passed, 45 мутаций убиты).

Решения Юли 2026-11-01, выбранные варианты дословно: npm audit — «Обновить, убрать shadcn (Recommended)»; M-SHUTDOWN — «Поправить контракт (Recommended)»; админ- и UI-пробелы — «Всё в V2_GAPS (Recommended)» (сделано в `5ca7cb6`); расхождения — «Решай сам (Recommended)». Прежние решения в силе: push — сам, после PASS полного `ci_local.py --runner linux`; compose не делать; Defender-исключение — только на окно замера M-FIRST.

После перезагрузки служба `postgresql-x64-16` может стоять — `sc.exe start postgresql-x64-16`; в этой сессии она уже один раз оказалась STOPPED.

Предыдущая сессия S14 — 2026-10-28/29 (оркестратор, до трёх агентов параллельно, ревью Codex профиля cw); закрыта по просьбе Юли на границе: S14a5 сделан, работа агентов сохранена в их ветках. Решения Юли 2026-10-28: замер M-FIRST ×100k на Windows — с исключением Defender для каталогов прогона только на время замера (`.myflow/orchestrator/defender_mfirst.ps1 add|remove|status`; `D:\SQLplus` — прежнее исключение, его не трогать); compose не делать — отклонённая альтернатива (`docs/V2_GAPS.md`); push до конца проекта — сам, после каждого интегрированного слайса, если полный `ci_local.py --runner linux` дал PASS. В main с прошлого push (`git log origin/main..HEAD`): S14a3b `1c09bc0` (`deploy/`), S14a3c `5317a00` + `764c015` (notices, provenance, wheel), S14b1 `90774ea` (metrics, alerts, `docs/OPS.md`), `7ff3f7a` (форма входа называет отказ ingress 429 — `auth.rate_limited`; RED на iMac показал `common.error`), S14a4 `e9cf6e8` (`docs/DEPLOY.md`), S14a5 `6fc1e2b`. Ревью Codex (`gpt-6.1-sol`, high) S14a3b, S14a3c и S14b1 нашло high; доработки — `.myflow/orchestrator/s14a3b-followup.md`, `s14a3c-followup.md`, `s14b1-followup.md`. S14a5 на iMac по `DEPLOY.md` дословно — [s14a-install.md](../s14a-install.md): `M-INSTALL` 557 с (порог 30 мин), restore §7.4 на чистом кластере с ключом копии — RTO 157 с на журнале 1 000 000 runs, другой ключ — 503 `secrets.unavailable`, §6 на копии и `downgrade base` прошли. Скрипты репетиции — `.myflow/orchestrator/s14a5/` (на Mac — `~/sqlplus_s14a5/tools/`, HOME-песочница `~/sqlplus_s14a5/home`, свои кластеры на 5436 и 5437, остановлены `stop.sh`; `prereq.sh <commit>` начинает с чистого места). Весь API-набор на iMac по `e9cf6e8`: 1986 passed, 2 failed, 4 skipped за 1633 с при занятом swap Mac; оба падения — тайминг под нагрузкой: `test_admin_connections_s2c3.py` (504 `connection.timeout` при создании подключения) отдельно — 16 passed, `test_load_s13.py::test_one_user_does_not_block_the_others` — допуск 4,6 с при пороге 2 с. Push не сделан: полного `ci_local.py --runner linux` в сессии не было.

Среда (с сессии 2026-10-28/29). Linux-раннер `ci_local` на iMac общий с другими проектами: прогон ждёт lock (`~/ci_local/.lock_ci-local`), чужие прогоны не трогать; снятый из очереди прогон `ci_local` пометил INCOMPLETE и всё равно выдал штамп push без единого шага — штамп убран из `.git/ci_local/`, такой штамп не основание для push. `core.autocrlf=true` (системный) пишет CRLF при каждом cherry-pick, а `ci_local` и `imac_e2e.sh` упаковывают байты рабочей копии: перед прогоном — `python .myflow/orchestrator/lf_normalize.py D:/SQLplus` (переписывает только файлы, чьи LF-байты совпадают с blob индекса), затем `git add` тех же путей, чтобы обновить stat. Под чужой нагрузкой на Mac (VM colima, swap до 5 ГБ) весь API-набор идёт от 27 до более чем 50 мин вместо 11–13 и падает по таймингу в разных тестах (`test_load_s13.py` — два разных теста за три прогона, `test_admin_connections_s2c3.py`); код этих путей после S13 не менялся. Перед гейтом смотреть `cat ~/ci_local/.lock_ci-local/pid` и `sysctl -n vm.swapusage`. Сетевой сбой 2026-10-29 оборвал всех трёх агентов (ENOTFOUND); `SendMessage` по id продолжил их с того же места.

Её «Открыто» (10 пунктов) разобрано в сессии 2026-11-06, выше.

Предыдущий срез — S14a «Упаковка, миграции, бэкап, shutdown», части S14a1–S14a3a (2026-10-28). S14a1 (`0197d83`): `M-SHUTDOWN` через console script `sqlplus serve` и сигнал ОС — SIGTERM на iMac, `CTRL_BREAK_EVENT` группе процессов на Windows: 503 новым run и export, export отменён через 30 с с HTTP 499, процесс исчез через 30,4–30,7 с, код 0. Находка в продукте: клиент run, отменённого по shutdown, получал HTTP 500 `internal` — watcher теперь даёт ответу 2 с на конец; `drain()` больше не бросает `TimeoutError` — [s14a-shutdown.md](../s14a-shutdown.md). S14a2 (`f511a7a`): `sqlplus maintenance reap` и `sqlplus maintenance purge` для таймера развёртывания, пакет admin purge вынесен в `sqlplus.retention`, route S10 зовёт его же, 6 мутаций убиты — [s14a-maintenance.md](../s14a-maintenance.md). S14a3a (`2a36c7d`): при `SQLPLUS_WEB_ROOT` процесс `sqlplus serve` отдаёт HTML shell из снимка `web/dist`, сделанного при старте, с профилем `preview.headers` и HSTS по правилу API: файл сборки — по точному пути, отсутствующее под `/assets/` — 404, любой другой путь — `index.html` для клиентского роутера. Шесть браузерных спеков проходят на production-раздаче без Vite preview — 69 passed; браузерный прогон нашёл, что первое правило путей отдавало slug с точкой голым 404. HSTS preview потерял `includeSubDomains` — одна политика с API. S12-WEB-01 закрыт для production-раздачи, HSTS по настоящему TLS — `M-INSTALL` — [s14a-web-shell.md](../s14a-web-shell.md). Весь API-набор на iMac — 1932 passed и 4 skipped за 720 с, 10 мутаций `web_shell.py` убиты. Флаг `--web-root` обвязки `imac_e2e.sh` гоняет спеки против `sqlplus serve` (`SQLPLUS_WEB_URL=http://localhost:8765`: `page.request` Playwright шлёт `Secure`-cookie по HTTP только на `localhost`). MyFlow не использовался, push не сделан.

Сессия 2026-10-24 по просьбе Юли запускала агентов: два ревью (безопасность коммитов S12; авторизация и IDOR) и три заготовки следующих срезов. Находки, решения, контракт S12-TARGET-06 и пути worktree — [s12-review-2026-10-24.md](../s12-review-2026-10-24.md). Заготовки лежат только в `.claude/worktrees/agent-*`, без коммитов. Worktree не удалять до интеграции, переносить патчем (CRLF при checkout). Worktree `agent-a3eedf439d9c1efae` интегрирован в S12-TARGET-06, `agent-a221e2cf84cfc60bf` — в S12-WEB-01 часть 3, `agent-a00cc7e63bb78b9ef` — в S12-DISC-01b; все три можно удалить, решение за владельцем. Тест темы диалога экспорта теперь ждёт конца переходов темы перед axe (`38cadb3`).

Предыдущий срез — S13c–S13e «Нагрузка и бюджеты» (2026-10-28). S13c (`1220853`): evidence-прогон `test_load_s13.py` на iMac в покое — все пороги §7 pass, сводка и условия — [docs/PERF.md](PERF.md); тест `S13 M-FIRST` в `web/tests/report-performance.spec.ts` меряет в одном прогоне ×100k и ×1M (отчёт `order_lines_1m` в `web/tests/report_fixture.py`). S13d (`a3d97e0`) — по решениям Юли 2026-10-28: M-FIRST ×1M меряется на Windows, как назначает §7.6 (служба `postgresql-x64-16`), матрица PostgreSQL ставится на обе машины. M-FIRST на Windows: пороги 1000/300 мс на ×100k и ×1M и правило масштаба — pass; ±15 % ×100k к S6b — клиент +3,7 % pass, сервер 35 → 102 мс — fail. A/B без браузера на той же машине показал, что путь run не замедлился: HEAD в тихую минуту — медиана 22 и p95 33 мс, как запись S6b, а под чужой нагрузкой (Defender, `ci_local.py` и pytest других сессий) медленнее все маршруты, у кода S6b тоже; ±15 % ждёт Windows в покое. Матрица: кластеры 17.11 и 18.6 ставит `env/pg_matrix.py` (порты 5434 и 5435, без службы; архивы и SHA-256 — [env/README.md](../env/README.md)); `require_postgres()` требует версию из `SQLPLUS_TEST_PG_MAJOR` (по умолчанию 16), у `verify_env.py` — `--major`, у `imac_e2e.sh` — `--pg-major=17|18`. На iMac весь API-набор на 16, 17 и 18 — 1851 passed и 1 skipped; на Windows executor-тесты падают только по бюджетам времени под чужой нагрузкой, на 16 тоже. Находка в тестах: в PostgreSQL 17 `pg_database.daticulocale` переименован в `datlocale`, исправлены `verify_env.py` и `test_locale_case_folding.py`. Мутации `pgutil.py` — 2 из 2 убиты. Корневой `tests/test_s7a0_playwright_gate.py` падал с S13c: тест opt-in evidence ждал прежнюю структуру spec, переписан под две записи (мутации 3 из 3 убиты). S13e (`7f8a85f`) — находка в продукте: grant audit D12 не видел привилегию `MAINTAIN` PostgreSQL 17 и роль `pg_maintain` (VACUUM, REINDEX, REFRESH MATERIALIZED VIEW, LOCK TABLE в любом режиме), role с ней проходила без warning. С 17 запрос таблиц спрашивает `MAINTAIN`, на 16 запрос прежний; контракт SEC-S2C-04 не менялся, новый сценарий SEC-S2C-10. Тесты audit на Windows на 16, 17 и 18 и на iMac — pass, весь API-набор на iMac на 16 — 1853 passed и 3 skipped, мутации 6 из 6 убиты. Исправление S13e оркестратор сделал сам по действующему SEC-S2C-04, без отдельного решения Юли — [s13-load.md](../s13-load.md). MyFlow не использовался, push не сделан.

Предыдущий срез — S13a и S13b «Нагрузка и бюджеты» (2026-10-27). `api/tests/test_load_s13.py` гоняет `northwind_1m` через отдельный процесс api (`run_serve`, один воркер): `M-POOL` (10 таймаутов join без индекса, затем REF-3 через то же подключение не позже 10 с и без рестарта), очередь `max_concurrency=2` с `queue_timeout_ms=7000` (два работают, два ждут, пятый — 503 `queue_timeout`), fairness (восемь запросов A не держат B дольше первого освободившегося слота и не задерживают C на другом подключении), пять одновременных пользователей и `M-MEM-EXPORT` для одного и трёх экспортов 200 000 строк — в свежем процессе api с одним baseline до нагрузки. `api/tests/test_budget_parity_s13.py` держит дефолты бюджета равными `EXEC_PIPELINE.md` §6.1–6.2 и `ACCEPTANCE.md` §7.7. Сценарии — `docs/specs/execution.md`, `docs/specs/export.md`. На iMac под чужой нагрузкой (RAG_Support_Assistant, load average около 5) — 10 passed за 80 с, 13 мутаций убиты. Экспорт, который держит все 200 000 строк, на одном экспорте даёт 90,8 MiB при пороге 100 MiB, его ловит только тест трёх экспортов (220,7 MiB); порог не менялся. Режим `SQLPLUS_UPDATE_EVIDENCE=1` пишет `docs/evidence/s13-*-<machine>-1m.json` (3 warm-up, 20 повторов), замеров ещё нет — [s13-load.md](../s13-load.md). MyFlow не использовался, push не сделан.

Предыдущий срез — license policy S12-SUPPLY-01 и SEC-S10-06 (2026-10-26). Юля передала решение оркестратору. Модель поставки v1 — установка владельцем на своей инфраструктуре, без передачи сборки третьим лицам; при ней GPL-3.0-or-later у pglast и LGPL-3.0-only у psycopg условий не добавляют. `policy.json` v2 (`docs/security/s12-licenses/`): общий список — permissive licenses из снимка, copyleft и OFL/CC-BY — только у 20 названных пакетов, 7 Python-пакетов без `License-Expression` — записи `reviewed` по файлу license в wheel с точной версией; неиспользуемая запись — FAIL. Снимок — `PASS web=522 api=40 license-policy=PASS`. Job `verify` в `supply-snapshot.yml` перенесён на ubuntu, чтобы `ci_local.py` его выполнял. ADR-001 исправлен: pglast — GPL-3.0-or-later, не BSD. RED — 29 из 44 новых случаев, 17 мутаций убиты. Открыты provenance и notices поставки (S14a), GitHub-run и решение для передачи третьим лицам. Решение принял оркестратор — [s12-license-policy.md](../s12-license-policy.md). MyFlow не использовался.

Предыдущий срез — secret scan S12-SUPPLY-01 (2026-10-26). Secret scan не делал ни один инструмент, теперь его делает `tools/secret_scan.py` (stdlib, как `supply_check.py`): форматы ключей провайдеров, private key, JWT, пароль в URL, `SQLPLUS_SECRET_KEY` и `SQLPLUS_TARGET_PASSWORD_*` в присваивании, файлы ключей по имени — в рабочем дереве, а с `--history` в каждом blob, пути и commit message всех refs. Вывод — место, правило и SHA-256, без значения. Репозиторий: `PASS files=520 blobs=1358 commits=142 allowlisted=13` — 13 мест с 6 sentinels тестов и `EXTENSIONS.md` в `docs/security/s12-secrets/allowlist.json`, ключей и файлов ключей нет ни в дереве, ни в истории, в том числе в 44 неотправленных коммитах. Workflow `secret-scan.yml` (ubuntu, полная история) `ci_local.py` выполняет на iMac. RED — 108 из 108, 29 мутаций убиты, на iMac 113 passed; пароль в обычном присваивании не ищется — residual в `SECURITY.md` §9. Решение принял оркестратор — [s12-secret-scan.md](../s12-secret-scan.md). MyFlow не использовался.


Предыдущий срез — R3-ревью S12 и formula guard CSV (2026-10-26). Проход sol (`gpt-6.1-sol`, effort high, профиль cw) по ветке `c568338..151a74f` — high 0, medium 0, low 0, как и `/security-review` ([s12-r3-review.md](../s12-r3-review.md)). Передачу про ведущие TAB и CR проверил desktop Excel 16.0 через COM: при разделителе `,` они остаются текстом, но Excel режет файл по разделителю списка локали (`;` в русской Windows), а импорт текста — по TAB, и кавычки внутри такой ячейки не учитывает. Field `a;=1+1` давал формулу. Теперь apostrophe встаёт перед `=`, `+`, `-`, `@` и после `;`, TAB, CR, LF, в том числе через идущие подряд `"`; проба `docs/security/s12-csv-excel/` — 0 формул вместо 7 при `;` и 3 при TAB (`API.md`, `EXEC_PIPELINE.md`, `docs/specs/export.md`, `SECURITY.md` SEC-S9-04 и residual в §9). RED на `151a74f` — 10 failed, 18 мутаций убиты, весь API-набор на iMac — 1839 passed и 1 skipped. Решение принял оркестратор — [s12-csv-formula.md](../s12-csv-formula.md). MyFlow не использовался, push не сделан.

Предыдущий срез — заметки к R3-ревью S12 (2026-10-26). Перечень ошибок `GET /runs/{trace_id}` в `Op`, OpenAPI и `API.md` теперь `400`, `401`, `404`, `503`: `403 denied` недостижим при guard всех ролей, а `400` на query string не был назван; поведение прежнее, тест на query string добавлен. `409` publish без видимых reports (находка 6) редактор показывает своим текстом `publication.incompatible_contract_hidden` без списка, а не «Проверьте перечисленные отчёты» (`SCREENS.md`, `docs/specs/publication.md`). Устаревший `403` чужого trace в `docs/specs/admin.md` и `SPECS_INDEX.md` исправлен на `404`, как в `SECURITY.md` SEC-S10-02. RED на HEAD в браузере, 3 мутации редактора и 2 мутации API убиты, спеки редактора и XSS-корпус — 146 passed, весь API-набор на iMac — 1823 passed и 1 skipped. Решение принял оркестратор — [s12-r3-notes.md](../s12-r3-notes.md). MyFlow не использовался, push не сделан.

Предыдущий срез — вариант к находке 3 ревью 2026-10-24, grant audit и extensions `dblink`, `postgres_fdw` (2026-10-26). Ревью предлагало warning, когда в базе цели установлено одно из них: `DISCARD ALL` их соединения не закрывает. Решено без флага, код не менялся: run добирается до `dblink` только через функцию, которую role может выполнить, а такие функции и wrappers над ними audit уже перечисляет и ставит `write_capability_warning`; extension без доступных функций run ничего не даёт, foreign table — `SELECT` того же user mapping. Решение закреплено тестом на своей базе с обоими extensions (4 случая, 4 мутации audit убиты) и записано в `SECURITY.md` (residual S12-TARGET-02, SEC-S2C-09), `API.md` и `docs/specs/connections.md`. Решение принял оркестратор — [s12-audit-extensions.md](../s12-audit-extensions.md). MyFlow не использовался. Закоммичен локально (`1d616c3`), push не сделан.

Предыдущий срез — находка 9 ревью 2026-10-24, ротация CSRF cross-site навигацией (2026-10-26). `GET /api/v1/auth/csrf` ротировал token на любой запрос с session, а cookie `SameSite=Lax` идёт и с cross-site навигацией: ссылка на чужой странице давала открытой вкладке один `403 csrf` на следующую запись. Теперь ротирует запрос без `Sec-Fetch-Site` либо с одним значением `same-origin` или `none`; другое значение или два заголовка — `403 csrf` после session stage, token прежний (`SECURITY.md` §5.3 и SEC-S2B-09, `docs/specs/auth.md`, `API.md`). Остаток — браузер без Fetch Metadata. RED на HEAD в API и в браузере (ссылка со страницы `127.0.0.1` на `localhost`), 10 мутаций убиты, весь браузерный набор — 325 passed, весь API-набор на iMac — 1819 passed и 1 skipped. Решение принял оркестратор — [s12-csrf-fetch-site.md](../s12-csrf-fetch-site.md). MyFlow не использовался. Закоммичен локально (`9e487a4`), push не сделан.

Предыдущий срез — находка 8 ревью 2026-10-24, token extension при смене origin (2026-10-26). PATCH extension с новым `base_url` без `auth` сохранял `auth_ref`: с адаптером X1 bearer token ушёл бы на новый адрес. Теперь перенос `base_url` row с сохранённым token на другой origin (scheme, host, порт; 80 и 443 по умолчанию) без `auth` — `400 invalid_request` с `extension.auth_required`, ничего не записано; другой path или query того же origin token сохраняет, row без token переносится свободно. Форма реестра до запроса выбирает «Заменить» и показывает ключ (`SECURITY.md` SEC-S10-07, `docs/specs/admin.md`, `API.md`, `EXTENSIONS.md` §8, `SCREENS.md` §8.4). RED на HEAD, 8 мутаций убиты, весь API-набор на iMac — 1809 passed и 1 skipped. Решение принял оркестратор — [s12-extension-origin.md](../s12-extension-origin.md). MyFlow не использовался. Закоммичен локально (`6d05d27`), push не сделан.

Предыдущий срез — находка 6 ревью 2026-10-24, links без ACL цели (2026-10-26). `PUT draft` принимал любой существующий `target_report_id`, seal сравнивал mapping с параметрами невидимой цели (`400` против `201`), а `409` publish называл slug и trigger column источников, которых publisher не видит. Теперь автор видит цель, как `GET report`: с `can_edit` в любом состоянии, с `can_view` — опубликованную (`sees_report` в `report_access.py`). Новая цель, которую автор не видит, — тот же `400 invalid_request`, что неизвестный id; цель, уже сохранённая в draft, остаётся после потери права. Seal отвечает невидимой цели тем же `409`, что stale hash, до проверки mapping; `409` publish называет только видимые reports, список может быть пустым (`SECURITY.md` SEC-S4B-07 и §9, `docs/specs/publication.md`, `API.md`). Фикстуры четырёх прежних тестов выдают автору право на цель. RED на HEAD, 5 мутаций убиты, весь API-набор на iMac — 1796 passed и 1 skipped. Решение принял оркестратор — [s12-link-target-acl.md](../s12-link-target-acl.md). MyFlow не использовался. Закоммичен локально (`3747dfa`), push не сделан.

Предыдущий срез — находка 7 ревью 2026-10-24, slug oracle viewer (2026-10-26). `GET /api/v1/reports/{slug}` отвечал viewer `404` на неизвестный slug и `403` на закрытый report: по разнице viewer перебирал slugs. Теперь viewer получает один `403 denied` на неизвестный slug, unpublished report и published без `can_view`, как run; author и admin сохраняют `404` — author и так узнаёт занятый slug по `409` create (`SECURITY.md` SEC-S4A-05 и §9). Requirement и scenario — `docs/specs/catalog.md`, scenario S12-WEB-01 в `ui-shell.md` и `API.md` под код; в браузере viewer на `/r/<неизвестный slug>` теперь видит `/403` (`SCREENS.md` §10, `foundation.spec.ts`). Весь API-набор на iMac — 1793 passed и 1 skipped. Решение принял оркестратор — [s12-slug-oracle.md](../s12-slug-oracle.md). MyFlow не использовался. Закоммичен локально (`43baf17`), push не сделан.

Предыдущий срез — документы по находкам 3 и 10 ревью 2026-10-24 (2026-10-26). Проба на PostgreSQL 16.15 подтвердила находку 3: `DISCARD ALL` снимает advisory lock, но named и unnamed соединения `dblink` и кэш `postgres_fdw` остаются и отвечают; закрывают их только `dblink_disconnect()` и `postgres_fdw_disconnect_all()`. `EXEC_PIPELINE.md` §7.1, `SECURITY.md`, комментарий reset в `targets.py` и docstring теста S12-TARGET-02 утверждали обратное — исправлены, в `SECURITY.md` записан residual. Находка 10: чужой trace — `404`, как неизвестный (код, тест и `execution.md`); `SECURITY.md` SEC-S10-02 и `API.md` исправлены. Поведение кода не менялось. Решение принял оркестратор — [s12-review-docs.md](../s12-review-docs.md). Закоммичен локально (`f20a21f`), push не сделан.

Предыдущий срез S12-DISC-01b (2026-10-26): заготовка агента из `agent-a00cc7e63bb78b9ef` доведена до зелёного. Кэш матчей TanStack Router переживал конец session: следующий читатель вкладки получал страницу прежнего из данных загрузчика без запроса к серверу — Back после logout, Forward после logout-all. Теперь при показе `/login`, куда ведёт каждый конец session, `web/src/router.tsx` сбрасывает матчи router, queries, блок drill и notice отката. Спека нашла ещё два дефекта `redirect` после 401. Одновременные 401 уводили вкладку дважды, второй раз — с `redirect=/`; теперь уводит только первый. `stringifySearch` кодировал заново state, который router прочитал из URL, и `redirect` вёл на отклоняемый state; теперь прочитанный текст, и повторённый ключ тоже, пишется обратно как пришёл. Маскирование pii и secret во вкладке — DOM, accessibility tree, адреса, storage, CSV — подтверждено без исправлений: `web/tests/disclosure-browser.spec.ts`, 3 теста. Решение принял оркестратор. RED на HEAD, убиты 4 мутации, 2 выжившие эквивалентны, весь браузерный набор на iMac — 323 passed — [s12-disclosure-web.md](../s12-disclosure-web.md). Закоммичен локально (`f69861c`), push не сделан.

Предыдущий срез S12-WEB-01, часть 3 (2026-10-25): XSS-корпус агента из `agent-a221e2cf84cfc60bf` доведён до зелёного — `web/tests/xss-corpus.spec.ts`, 10 тестов: враждебные строки в metadata, гриде, графике, связях, палитре, меню, admin-списках и ошибках остаются текстом, без вызова `__xss`, CSP-нарушений и `on*`-атрибутов. Небезопасных sinks в `web/src` нет. Корпус нашёл два дефекта. `message_key` из prototype (`constructor`, `__proto__`) печатал в баннере исходник функции — теперь только собственный ключ таблицы (`Object.hasOwn`). Модальные overlay Radix вставляли `<style>` блокировки прокрутки, CSP его отклонял (наблюдение S8): `react-style-singleton` подменён через alias модулем `web/src/lib/style-singleton.ts` на constructed stylesheet, CSP не ослаблен, прокрутка за overlay теперь блокируется — новый тест в `foundation.spec.ts`. Спека корпуса создаёт свою connection с `can_use` только для своего автора, ACL seed не трогает. Весь браузерный набор вскрыл поломку тестов с `eb1d55a`: с `no-store` Chromium не отдаёт через DevTools тело потока NDJSON из нескольких chunk — десять тестов семи спек читают теперь запись потока в странице (`web/tests/stream-body.ts`), а дочитанный поток Preview отмечает как `ERR_ABORTED`, и `finished()` Playwright висит — два теста ждут теперь `settled()`. `no-store` не ослаблен. Тесты прокрутки 100k не прокручивают дальше, когда блок уже запрошен: медленный блок уводил нужную строку из отрисовки. Набор нашёл и дефект S10: форма подключения монтировалась заново по каждому refetch и теряла ввод — теперь только после своего сохранения и сравнивает со строкой, из которой заполнена. Решение принял оркестратор. RED на HEAD, убиты 2 мутации корпуса и 2 мутации формы, весь браузерный набор на iMac — 319 passed — [s12-web-xss.md](../s12-web-xss.md). Закоммичен локально (`4054f1d`, `d384c37`, `2bbac18`), push не сделан.

Предыдущий срез S12-TARGET-06: `env_var` принимал любую переменную процесса API (`SQLPLUS_SECRET_KEY`, `SQLPLUS_DATABASE_URL`), а PATCH host или port без secret отдавал сохранённый secret новому endpoint (находки 1 и 2 ревью). Теперь имя — только `SQLPLUS_TARGET_PASSWORD_[A-Z0-9_]+` до 128 символов: create и PATCH с другим — `400 request.invalid`, строка со старым именем отказывает `SecretsUnavailable` до чтения окружения, триггер `connection_env_var_trg` (Alembic `0003`, после обновления нужен `alembic upgrade head`) не даёт записать такое имя в обход API. Триггер, а не `CHECK NOT VALID` из решения ревью: CHECK не дал бы переименовать старую строку. Новый host или port — только вместе с secret (`400 connection.secret_required`); веб-часть перенесена из `agent-a3eedf439d9c1efae`, форма просит секрет до запроса. Env в фикстурах и тестах переименованы под префикс (`SQLPLUS_TARGET_PASSWORD_E2E` и т. д.). Решение принял оркестратор. 25 новых случаев, RED на HEAD, 16 мутаций убиты, весь API-набор на iMac — 1793 passed и 1 skipped, спеки connections в браузере — 16 passed — [s12-target-env.md](../s12-target-env.md). Закоммичен локально (`bbf03dc`), push не сделан.

Предыдущий срез S12-TARGET-05: профиль target connect `require_auth=!gss,!sspi` отдавал пароль открытым текстом или md5 серверу, который его просит, и пускал сервер, который пароля не спрашивает (trust, peer). Ревью нашли два пути. Admin с `env_var=SQLPLUS_SECRET_KEY` и своим сервером с публичным сертификатом получал master key. Connection на локальный кластер с trust или peer открывала `assist` под identity процесса API. Теперь каждый target connect требует завершённого обмена SCRAM-SHA-256 (`require_auth=scram-sha-256`), и target role нужен SCRAM-пароль. Решение принял оркестратор. 11 новых случаев, RED на HEAD, 5 мутаций убиты, весь API-набор на iMac — 1768 passed и 1 skipped — [s12-target-auth.md](../s12-target-auth.md). Закоммичен локально (`793cf09`), push не сделан.

Предыдущий срез S12-WEB-01, часть 2: у session cookie не было префикса, и соседний subdomain мог подложить свою session — Starlette брал последнее из двух значений. Теперь cookie называется `__Host-sqlplus_session`, а session stage читает поля `Cookie` сам: имя побайтно, два значения — `401`. Одного префикса мало: Chromium 153 принимает от соседнего subdomain имя с U+00A0 впереди, а Starlette срезает его `str.strip()`. Решение принял оркестратор. RED на HEAD, 11 мутаций убиты, весь API-набор на iMac — 1757 passed и 1 skipped, `foundation.spec.ts` в браузере — 29 passed — [s12-web-cookie-scope.md](../s12-web-cookie-scope.md). Закоммичен локально (`d0d941f`), push не сделан.

Предыдущий срез S12-WEB-01, часть 1: `Cache-Control: no-store` несли только ответы auth; теперь `TraceAccessMiddleware` ставит его на каждый response API. CORS не включён: ни одного `Access-Control-*` при чужом `Origin`, preflight — `404 not_found` без `Allow` — [s12-web-cache-cors.md](../s12-web-cache-cors.md). Закоммичен локально (`eb1d55a`), push не сделан.

Предыдущий срез S12-DISC-01 (API): malformed `SQLPLUS_DATABASE_URL` раскрывал своё содержимое — ошибка разбора libpq цитирует token, в том числе password, и `serve` печатал её в traceback старта; теперь `load_settings` проверяет строку разбором libpq и отказывает одной строкой stderr с именем переменной, alembic — так же; остальные каналы корпус sentinel подтвердил без исправлений, web-часть — S12-DISC-01b — [s12-disclosure.md](../s12-disclosure.md). Закоммичен локально (`03dc95a`), push не сделан.

Предыдущий срез S12-TARGET-04: reset `DISCARD ALL` удалял на сервере statements, которые psycopg сам готовит при шестом выполнении текста, и lease без транзакции на седьмом выполнении падал с `InvalidSqlStatementName`; runs это не затрагивало — их `rollback()` очищает cache psycopg. Target pool connections больше не готовят statements автоматически (`prepare_threshold=None`) — [s12-target-reset.md](../s12-target-reset.md). Закоммичен локально (`95b7aa3`), push не сделан.

Предыдущий срез S12-TARGET-03: grant audit — снимок прав на `checked_at`; его обновляют только create и явный `POST grant-audit`, PATCH connect-полей и запись secret его очищают, run по снимку не блокируется (SI-03); PATCH и deactivate доходят до каждого процесса API через committed row; lease не выдаётся на pooled session старше часа (`POOL_MAX_LIFETIME_S`), поэтому отзыв логина на target доходит до runs не позже чем через час; residual — нет проверки живости перед lease — [s12-target-grants.md](../s12-target-grants.md). Закоммичен локально (`c882932`), push не сделан.

Предыдущий срез S12-TARGET-01: удалённый host (не `localhost`, не loopback IP и не каталог Unix socket) сохраняется и подключается только с `verify-full` по `SQLPLUS_TARGET_SSLROOTCERT` (`system` по умолчанию или PEM-файл CA): create и PATCH отвечают `400 invalid_request` с `connection.tls_required`, строка, сохранённая до среза, на test и audit — `503 connection`, TLS profile connect задан явно, и PG* переменные процесса его не меняют — [s12-target-tls.md](../s12-target-tls.md). Закоммичен локально (`c0a91d5`), push не сделан.

Предыдущий срез S12-AUTH-02: ротация CSRF, закоммиченная во время запроса, пропускала старый token, reset link оживала после реактивации, `revoke-all` ссылки не гасил; idle refresh и auth handlers сверяют `csrf_hash` под блокировкой строки session, MAC ссылки связывает `app_user.reset_epoch` (Alembic `0002`, после обновления нужен `alembic upgrade head`) — [s12-auth-races.md](../s12-auth-races.md). Закоммичен локально (`103df64`), push не сделан.

Предыдущий срез S12-AUTH-01: lock входа отвечает тем же `401`, что неверный пароль и неизвестный login (класса `423 locked` больше нет), Argon2id — одна проверка на attempt и без блокировки строки user; решение о контракте принял оркестратор по делегированию владельца, ingress rate-limit записан в S14a — {[s12-auth-uniform.md](../s12-auth-uniform.md)}. Закоммичен локально (`b0e9588`), push не сделан.

Предыдущий срез S12-TARGET-02: built-ins с SQL-текстом (`query_to_xml*`, `cursor_to_xml*`, `ts_stat`, `ts_rewrite`) обходили deny-list — на PG16 preview автора оставлял session advisory lock в target pool и обрывал чужую сессию той же роли. Они добавлены в deny-list, pool делает `DISCARD ALL` при возврате соединения. Весь API-набор на iMac — 1612 passed и 1 skipped; весь браузерный — 303 passed и 1 failed (`report-export.spec.ts:445`, axe contrast после смены темы; отдельно 3 из 3) — [s12-target-side-effects.md](../s12-target-side-effects.md). S10 и первые срезы S12 закоммичены локально 2026-10-24 (`16a9e14`, `58ba08f`), push не сделан.

Предыдущий срез S12-CRYPTO-02: сбой посреди `secrets rotate` (убитый процесс и завершённый backend) ничего не фиксирует, envelope чужой строки отклоняется, файловый `pg_dump`/`pg_restore` без keyring секретов не даёт, с keyring — даёт; 4 новых теста `api/tests/test_secrets_recovery_s12.py`, весь API-набор на iMac — 1578 passed и 1 skipped, корневые — 253 passed и 1 skipped, две мутации убиты. Границы — SECURITY.md §7.2. Commit/push и MyFlow не выполнялись.

Предыдущий срез S12: после исправления authenticated JSON в secrets.open на iMac/PostgreSQL 16 прошли 114 тестов codec/adversarial/rotation/repair, exit 0. Restore проверен через TEMPLATE с подходящим keyring. Границы и прежний lint UP012 — SECURITY.md §7.2. Предыдущие log и supply срезы — §6.2 и [s12-supply-check.md](../s12-supply-check.md).

Предыдущий срез S12: audit зависимостей и SBOM — [s12-supply.md](../s12-supply.md).

Текущий срез S12: adversarial SQL — [s12-sql-adversarial.md](../s12-sql-adversarial.md).

S12 начат: защитные заголовки API и 120 passing tests — [s12-api-headers.md](../s12-api-headers.md).

Актуальный срез: функциональный DoD S10 подтверждён — [s10-acceptance.md](../s10-acceptance.md).
Предыдущий срез S10 extensions UI — [s10-extensions-ui.md](../s10-extensions-ui.md).
Предыдущий срез S10 discovery UI — [s10-discovery-ui.md](../s10-discovery-ui.md).
Предыдущий срез S10 extension guard — [s10-extension-guard.md](../s10-extension-guard.md).
Предыдущий срез S10 extensions CRUD API — [s10-extensions-api.md](../s10-extensions-api.md).
Предыдущий срез S10 discovery API — [s10-discovery.md](../s10-discovery.md).
Предыдущий срез S10 retention UI — [s10-retention-ui.md](../s10-retention-ui.md).
Предыдущий срез S10 retention API — [s10-retention.md](../s10-retention.md).
Предыдущий срез S10 runs UI на 2026-10-23 — [s10-runs-ui.md](../s10-runs-ui.md).
Предыдущий срез S10 runs API — [s10-runs.md](../s10-runs.md).
Предыдущий срез S10 connections — [s10-connections.md](../s10-connections.md).
Предыдущий срез S10 users — [s10-users.md](../s10-users.md).
Предыдущий завершённый срез S9b — [s9b-export.md](../s9b-export.md).
Ниже сохранена передача предыдущих срезов на 2026-10-05.

Обновлено 2026-10-05. Последний слайс — S9a, коммит `b29a7a0` (локальный,
push не сделан): сервер экспорта CSV — `POST /api/v1/reports/{slug}/export`
отдаёт опубликованную ревизию потоком `text/csv` под `export_budget`, с
правами `can_export` и `export_allowed`, маскированием, защитой от формул
и `run.kind=export`; слайс сделан вне контроллера MyFlow, проверки шли на
iMac: весь API-набор 1310 passed и 1 skipped, 17 мутаций из 17 убиты
(`HANDOFF.md`, «S9a: результат»). S9 этим не завершён: интерфейс и приёмка
UX-6 — S9b. На S9a сессия остановлена по указанию владельца: из десяти
взятых слайсов сделаны шесть, S9b и S10 не начаты. Перед ним S8 завершён:
приёмка S8c — коммит `526bd55`
(локальный, push не сделан): `web/tests/report-drill-acceptance.spec.ts`
выполняет сценарий §3.2 и процедуры UX-3, UX-4 и UI-5 S8 на трёх носителях
`_s8`; продуктовый код слайс не менял; сделан вне контроллера MyFlow,
проверки шли на iMac: спек 8 из 8, весь браузерный набор 239 из 239
(`HANDOFF.md`, «S8c: результат»). Перед ним S8b — коммит `d485665`
(локальный, push не сделан):
интерфейс drill на экране отчёта — действие в ячейке trigger-колонки, меню
нескольких связей, breadcrumb и `path` в URL; слайс сделан вне контроллера
MyFlow, проверки шли на iMac: спек drill 8 из 8, весь браузерный набор
231 из 231 (`HANDOFF.md`, «S8b: результат»). Перед ним S8a — коммит
`48724ef` (локальный, push не сделан): сервер drill — `POST /api/v1/reports/{slug}/drill` и descriptors
`links[]` в строках результата; слайс сделан вне контроллера MyFlow,
проверки шли на iMac: весь API-набор 1270 passed и 1 skipped, 11 мутаций из
11 убиты (`HANDOFF.md`, «S8a: результат»). Перед ним S7b завершён: приёмка
S7b4 — коммит `0b458d8`
(локальный, push не сделан): связи канона REF-1 → REF-2 → REF-3 созданы в
редакторе связей на носителях `_s7b`, три контроля DoD, четыре снимка;
слайс сделан вне контроллера MyFlow, проверки шли на iMac, весь браузерный
набор — 216 из 218 (`HANDOFF.md`, «S7b4: результат»). Перед ним S7b3 —
коммит `7bb38fc` (локальный, push не сделан): экран истории ревизий
`/authoring/$slug/history` с diff и откатом; слайс сделан вне контроллера
MyFlow, проверки шли на iMac, весь браузерный набор целиком зелёным не
прошёл (211 из 213, `HANDOFF.md`, «S7b3: результат»). Перед ним ACL1 — коммит `f1bb089` (локальный, push не
сделан): предусловие `PUT /acl` и отказ `acl.changed`; проверки шли на iMac
вне контроллера MyFlow, весь браузерный набор целиком зелёным не прошёл
(см. ниже). Перед ним S7b2 — `8484c24`, полный gate GREEN без повторов;
S7b1 — `56222ba` и LOC1 — `e247479` (оба gate GREEN без повторов). S7a
завершён раньше: последний слайс S7a5 — `65cf8d2`, перед ним S7a4 —
`22fbad9` и TPORT1 — `3e44ecd` (оба gate GREEN без повторов), S7a3 —
`137ca48` (один шаг gate прошёл со второй попытки). В `origin/main` всё
до `c568338` включительно; `f1bb089`, `7bb38fc`, `b3f99e6`, `0b458d8`,
`48724ef`, `d485665`, `526bd55`, `b29a7a0` и коммиты документов — только
локально. Ветка `main`.

## S7a: состояние и продолжение

- S7a0 — `90fc167`; `f40ead8` обеспечивает свежий build перед focused E2E.
- S7a1 — `47a0837`: `/authoring/new`, `/authoring/$slug`, CodeMirror 6
  PostgreSQL, Save/Ctrl+S с optimistic version, конфликт с локальным и
  серверным SQL, подтверждение ухода с несохранёнными изменениями, вкладки
  в URL. Viewer и author без can_edit получают 403; slug `new` зарезервирован.
- S7a2 — `7ba3d8a`: редактор параметров на Design (тот же full-replacement
  PUT), Preview и Ctrl+Enter с сохранением, ограниченный NDJSON в AG Grid с
  маскированием до React state, captured columns и fingerprint из черновика
  (переживают reload), позиции `sql_rejected` в CodeMirror, ключевые состояния,
  сброс устаревшего захвата, `params` в URL. Плюс контраст hover-строки отчёта
  и загрузка компонента отчёта параллельно с metadata.
- S7a3 — `137ca48`: вкладка «Колонки» по захваченным колонкам (подпись,
  закрытые форматы по `pg_type`, visible/sortable/is_key, sensitivity),
  упорядоченный sort contract с tie-breaker только на ключевой колонке,
  «Визуализация» с закрытым `chart_config` и предпросмотром через общий
  `ReportChart`, бюджеты и экспорт под параметрами. Один full-replacement
  PUT; Save одной презентации сохраняет захват.
- Полный gate S7a3, дерево `906cf12190`: **194 корневых, 1226 API и 127
  браузерных тестов прошли**; Ruff, format, typecheck, API contract, env,
  DDL и build прошли. API-набор разделён: 1124 теста на iMac и 102 на
  Windows (шаг `api-pytest-win`). Этот шаг прошёл со второй попытки: первая
  потеряла три теста `test_targets_s2c2.py` на бюджете аренды 1 с под
  нагрузкой Windows; слайс `api/` не менял. Таймауты и пороги сохранены.
- Ревью S7a3: Codex, пять проходов; новые находки по проходам
  2 → 1 → 0 → 0 → 0, максимум severity 7, исправлено три.
- Три существующих браузерных теста больше не зависят от общих данных и
  времени: `catalog.spec.ts` выбирает папку после статуса, а
  `report-results.spec.ts` и `report-integration.spec.ts` прокручивают
  сетку через `web/tests/grid-scroll.ts` (`scrollBottomUntil`). Стресс на
  iMac, 12 повторов трёх тестов: 10 падений из 36 до правки, 0 после.
- TPORT1 — `3e44ecd`: API-тесты берут host и port цели Northwind из
  `SQLPLUS_TEST_ADMIN_URL` (`target_host_port()` в `api/tests/pgutil.py`).
  Полный gate, дерево `3a1184ba23`, без повторов: 194 корневых, весь
  API-набор на iMac (1225 passed, 1 skipped), `test_loop.py` на Windows,
  127 браузерных тестов.
- S7a4 — `22fbad9`: действие `Seal ▾` в шапке редактора (немодальное меню
  Seal, Publish, Retire), подтверждение с примечанием, один
  `Idempotency-Key` на подтверждённое действие, отказы сервера по-русски
  с фокусом на месте исправления, строка статуса с опубликованной ревизией
  и версией черновика. Retire при уже снятой публикации не открывает
  подтверждение и ничего не отправляет.
- Полный gate S7a4, дерево `514f40129a`, без повторов: **194 корневых,
  весь API-набор на iMac (1225 passed, 1 skipped), `test_loop.py` на
  Windows и 138 браузерных тестов** (11 новых в
  `web/tests/authoring-publish.spec.ts`).
- Ревью S7a4: Codex, два прохода; новые находки 1 → 0, максимум
  severity 6, исправлена одна.
- Браузерные тесты и API-набор gate выполняет на iMac через
  `.myflow/orchestrator/imac_e2e.sh`; подробности — раздел «Gate: что где
  выполняется» в [HANDOFF.md](../HANDOFF.md).
- S7a5 — `65cf8d2`: `web/tests/authoring-acceptance.spec.ts` доказывает UX-1/UI-9.
  Создание REF-3 → REF-2 → REF-1
  с `_ui` slug на conn_nw в Northwind идёт через UI без связей;
  API пишет только ACL в отдельной сессии. Viewer проверяет каталог,
  грид REF-1, chart toggle и masked ship_name REF-2. DoD negatives:
  Seal без sort и без revision, позиция парсера, 409 второго editor
  с SQL победителя. UI-9 проверяет имена и содержимое web/src, равенство
  SHA-256 дерева web/ и git status до/после. afterEach восстанавливает ACL и выполняет
  UI Retire даже после ошибки, чтобы не менять общий каталог.
- Статус, ссылка на отчёт и ошибка publication занимают отдельные строки под
  действиями; spec проверяет выравнивание статуса с Save на desktop/mobile.
  Снимки `docs/img/s7a-authoring-{light,dark,mobile}.png` находятся в docs/img
  и перезаписываются только с `SQLPLUS_UPDATE_SCREENSHOTS=1` через S7a0 helper.
- Viewport-тест `web/tests/report-integration.spec.ts` задаёт позицию через
  `scrollTopUntil` (`web/tests/grid-scroll.ts`): одиночное присваивание терялось,
  пока полоса прокрутки AG Grid оставалась скрытой. Стресс на iMac,
  12 повторов на одном дереве: 8 падений до правки, 0 после.
- Полный gate S7a5, дерево `4ad8e81c40`, без повторов: **194 корневых,
  весь API-набор на iMac (1225 passed, 1 skipped), `test_loop.py` на
  Windows и 144 браузерных теста** (6 новых в
  `web/tests/authoring-acceptance.spec.ts`).
- Ревью S7a5: Codex, один проход; одна находка severity 4 (изменён
  существующий тест вопреки правилам слайса) отклонена: оба файла были
  разрешены `scope allow` до правки, причина гонки измерена.

- LOC1 — `e247479`: `assist` и тестовые базы создаются с явной локалью
  ICU `und` (`LOCALE_PROVIDER icu ICU_LOCALE 'und' LOCALE 'C' TEMPLATE
  template0` в `env/pg_init.sql` и `api/tests/pgutil.py`), поэтому поиск
  каталога, уникальность login и имени подключения, вход и порядок каталога
  одинаковы для латиницы и кириллицы на Windows и macOS. Проверка
  `assist_icu_locale` в `env/verify_env.py`, раздел «ICU locale for assist»
  в `env/README.md`, 8 тестов в `api/tests/test_locale_case_folding.py`
  (с контролем на libc `C`). Пустые `assist` на Windows и на iMac
  пересозданы: `verify_env.py` — 14 passed, 0 failed на обеих машинах.
- Полный gate LOC1, дерево `8aec714908`, без повторов: **194 корневых,
  весь API-набор на iMac (1233 passed, 1 skipped), `test_loop.py` на
  Windows и 144 браузерных теста**. Ревью Codex: замечаний нет.
- S7b1 — `56222ba`: вкладка «Связи» редактора автора
  (`/authoring/$slug?tab=links`): таблица связей и форма в диалоге (trigger,
  поиск опубликованной цели, mapping параметров цели на колонки, подпись).
  Связи входят в общий Save; `is_link_trigger` следует за связями. При
  загрузке, открытии вкладки, перед Save и перед Seal каждая связь сверяется
  с текущим контрактом цели (`param_contract_hash`, параметры, видимость и
  чувствительность колонок): несовместимая связь — ошибка на вкладке, запрос
  не уходит, «Обновить контракт» перечитывает цель. Backend и контракт API
  не менялись. 25 тестов в `web/tests/authoring-links.spec.ts`.
- Полный gate S7b1, дерево `a0fff06297`, без повторов: **194 корневых,
  весь API-набор на iMac (1233 passed, 1 skipped), `test_loop.py` на
  Windows и 169 браузерных тестов**. Ревью Codex: два прохода, две находки
  severity 6 исправлены с тестами, во втором проходе замечаний нет.
- S7b2 — `8484c24`: вкладка «Права доступа» редактора автора
  (`/authoring/$slug?tab=acl`) — редактор ACL отчёта только при
  `can_manage_acl`. Без права — текст `run.denied` и ни одного запроса ACL;
  с правом `GET /acl` читается при первом открытии вкладки. Записи ролей и
  пользователей, шесть прав, поиск пользователя по справочнику, отдельное
  «Сохранить ACL» с диалогом, который называет добавленных, удалённых и
  изменённых и полную замену. После сохранения права перечитываются: без
  `can_manage_acl` вкладка становится отказом, без `can_edit` редактор
  закрывается на `/403`. Отказ 409 показан под ключом `acl.last_manager`
  с настоящей причиной; отказы не меняют ни загруженное состояние, ни
  правки. Несохранённые правки ACL входят в подтверждение выхода. Backend
  и контракт API не менялись. 27 тестов в `web/tests/authoring-acl.spec.ts`.
- Полный gate S7b2, дерево `4bcf8b74fd`, без повторов: **194 корневых,
  весь API-набор на iMac (1233 passed, 1 skipped), `test_loop.py` на
  Windows и 196 браузерных тестов**. Ревью opus-cli: два прохода, шесть
  находок severity 3–5 — пять исправлены с тестами, одна отложена в ACL1;
  во втором проходе замечаний нет. Первый проход Codex был пустым (отказ
  роли, записанный как чистый проход) и снят — подробности в `HANDOFF.md`.
- ACL1 — `f1bb089` (локальный коммит, push не сделан): предусловие
  `PUT /acl`. До него `PUT /acl` заменял список безусловно, и форма,
  загруженная раньше, молча затирала правки другого управляющего (находка
  ревью S7b2). Теперь запрос принимает необязательное поле
  `expected_entries` — ACL, который клиент загрузил. После блокировки
  строки отчёта и повторной проверки `can_manage_acl` сервер сравнивает его
  с сохранёнными строками без учёта порядка: principals и шесть прав
  каждого. Несовпадение — `409 conflict` с ключом `acl.changed`, ничего не
  записано; без поля замена безусловна, как прежде. Тела ответов `GET` и
  `PUT /acl` не изменились, миграции нет. Вкладка «Права доступа»
  отправляет загруженный список с каждым сохранением, на `acl.changed`
  показывает свой текст и хранит правки до «Перечитать»; остальные 409
  по-прежнему `acl.last_manager`. 26 случаев в
  `api/tests/test_authoring_acl1_precondition.py`, три новых теста в
  `web/tests/authoring-acl.spec.ts` (в спеке 30, в наборе 199).
- Проверки ACL1 шли на iMac вне контроллера MyFlow (указание владельца):
  **корневые 193 passed и 1 skipped, весь API-набор 1259 passed и
  1 skipped, спек ACL 30 из 30**; RED на исходном HEAD (10 failed,
  7 passed) и четыре мутации с ожидаемыми падениями; статические шаги на
  Windows без замечаний. Ревью — один независимый проход (Opus), не
  ревьюер контроллера: единственная существенная находка, о полноте
  тестов, закрыта семью случаями. **Весь браузерный набор целиком зелёным
  не прошёл**: три прогона под чужой нагрузкой на iMac дали 197 из 198,
  190 из 199 и 198 из 199 — падения на таймаутах в прежних тестах, код
  ACL1 они не затрагивают, каждый тест прошёл хотя бы в одном прогоне.
  Полного gate контроллера не было; `test_loop.py`, env-verify, ddl-check
  и API-набор на Windows не выполнялись (локальный PostgreSQL не
  запускался). Id сценариев безопасности для ACL1 не заведены (счётчик
  остался 69) — решение за владельцем. Подробности, наблюдения ревью и
  порядок выкладки (сначала API, затем web) — в `HANDOFF.md`, раздел
  «ACL1: результат».
- S7b3 — `7bb38fc` (локальный коммит, push не сделан): экран истории
  ревизий `/authoring/$slug/history`. Список ревизий страницами по 20,
  выбранная ревизия с событиями публикации, unified diff SQL и отличия
  параметров, колонок, связей и настроек против предыдущей или выбранной
  ревизии, откат в новый черновик с подтверждением, которое называет
  версию заменяемого черновика; выбор, сторона сравнения и cursor хранятся
  в URL. Сервер не менялся. 14 сценариев в
  `web/tests/authoring-history.spec.ts`; спек 14 из 14, корневые
  193 passed и 1 skipped, весь браузерный набор 211 из 213 под чужой
  нагрузкой (`HANDOFF.md`, «S7b3: результат»).
- S7b4 — `0b458d8` (локальный коммит, push не сделан): приёмка S7b.
  `web/tests/authoring-links-acceptance.spec.ts` (5 тестов, в наборе 218)
  создаёт через API три носителя `_s7b` с содержимым `ACCEPTANCE.md`
  §4.1–§4.3 без связей, а связи REF-2 → REF-3 и REF-1 → REF-2 делает в
  редакторе связей: Save, Seal, Publish; API подтверждает каноническую
  связь у published-ревизии источника. Три контроля DoD: цель с
  изменённым до Seal контрактом блокирует Seal; автор без
  `can_manage_acl` получает отказ вкладки ACL без запросов; откат REF-1 к
  r1 даёт черновик без связи при опубликованной r2. Продуктовый код не
  менялся. **Спек 5 из 5, корневые 193 passed и 1 skipped, весь
  браузерный набор 216 из 218**: упали клавиатурный тест истории (гонка в
  самом тесте, исправлена коммитом `b3f99e6`) и прокрутка грида в
  `report-integration.spec.ts:193`; оба отдельно прошли по два раза
  (`HANDOFF.md`, «S7b4: результат»).
- S8a — `48724ef` (локальный коммит, push не сделан): сервер drill.
  `POST /api/v1/reports/{slug}/drill` принимает ревизию источника, id
  связи и раскрытые значения строки, применяет сохранённый mapping и
  выполняет цель как `kind=drill`; любой отказ по самой связи — один
  неразличимый `403 denied` без run. Строки view-результата несут
  descriptors `links[]` только тех связей, которые пользователь может
  исполнить; NULL или обрезанный trigger и обрезанный источник mapping
  убирают только свой descriptor. 11 тестов в
  `api/tests/test_drill_s8a.py`; **весь API-набор 1270 passed и
  1 skipped, корневые 193 passed и 1 skipped, 11 мутаций из 11 убиты**
  (`HANDOFF.md`, «S8a: результат»).
- S8b — `d485665` (локальный коммит, push не сделан): интерфейс drill.
  Ячейка с `links[]` своей колонки — кнопка: одна связь исполняется
  сразу, несколько открывают немодальное меню; `Enter` на ячейке делает
  то же, что клик. Ответ `/drill` — первый блок цели и передаётся её
  гриду один раз (`web/src/lib/drill-block.ts`); Back, Forward, reload и
  URL в другой сессии идут через `/run`. Покидаемое состояние становится
  frame в `path`, breadcrumb «Путь переходов» ведёт на те же URL, что
  Back. Глубина больше 5 и state больше 64 KiB отклоняются до запроса.
  8 сценариев в `web/tests/report-drill.spec.ts`, три снимка;
  **спек 8 из 8, корневые 193 passed и 1 skipped, весь браузерный набор
  231 из 231** — первый целиком зелёный прогон набора после S7b2
  (`HANDOFF.md`, «S8b: результат»).
- S8c — `526bd55` (локальный коммит, push не сделан): приёмка drill,
  продуктовый код не менялся. `web/tests/report-drill-acceptance.spec.ts`
  создаёт через API три носителя `_s8` со связями §4.1–§4.2 и проверяет
  (шесть сценариев под `acc_viewer`, два — в редакторе под `acc_author`):
  три уровня из каталога с сортировкой и `offset=40`,
  Back дважды и breadcrumb; скопированный адрес REF-3 в другой сессии и
  `/403` без `can_view`; отказ той же ссылки после снятия `can_view` с
  цели; `403 denied` для чужого `link_id` и `400 invalid_request` для
  полей `target`, `target_slug`, `mapping`; NULL-триггер; цепочку одной
  клавиатурой с точным списком остановок Tab; `409` при публикации цели с
  другим контрактом; отсутствие `pii`-колонки среди триггеров.
  **Спек 8 из 8, весь браузерный набор 239 из 239 за 783 с**
  (`HANDOFF.md`, «S8c: результат»).
- S9a — `b29a7a0` (локальный коммит, push не сделан): сервер экспорта CSV.
  `POST /api/v1/reports/{slug}/export` проверяет `can_view`, затем
  `can_export` и `export_allowed` опубликованной ревизии (каждый отказ —
  `403 denied` без run) и выполняет её под `export_budget` как
  `kind=export`. Поле CSV: маска → текст типа → защита от формул →
  `cell_cap` → кавычки RFC 4180. Preflight `byte_cap` до первого байта:
  файл, который не может начаться, — JSON `422 byte_cap` и run `failed`;
  пустой источник — один заголовок. Строки уходят частями по выборке или
  по 64 KiB, trailer нет, итог читается из `GET /runs/{trace_id}`; разрыв
  соединения — `cancelled`. 26 тестов (40 случаев) в
  `api/tests/test_export_s9a.py`; **весь API-набор 1310 passed и
  1 skipped, корневые 193 passed и 1 skipped, 17 мутаций из 17 убиты**.
  Интерфейса экспорта нет: кнопка, уведомление и приёмка UX-6 — S9b
  (`HANDOFF.md`, «S9a: результат»).

Дальше: S9b (интерфейс экспорта и приёмка UX-6; заметки — в `HANDOFF.md`,
«S9a: результат»), затем S10. Сессия 2026-10-05 остановлена владельцем
после S9a: из десяти взятых слайсов сделаны шесть (S7b3, S7b4, S8a, S8b,
S8c, S9a), S9b и S10 не начаты. S7b3, S7b4, S8a, S8b, S8c и S9a сделаны
вне контроллера MyFlow, `.myflow/` не менялся: там слайс ACL1 числится
открытым, а S7b3 и S7b4 — незакрытыми, хотя изменения всех слайсов уже в
HEAD (`HANDOFF.md`, «Следующий слайс»). До возврата к контроллеру нужно
две вещи: решение владельца о push и сведение состояния контроллера с
HEAD; зелёный прогон всего браузерного набора получен 2026-10-05 на
дереве S8c, на дереве S9a набор не запускался (интерфейс не менялся).
Обычный путь работы — MyFlow (`/myflow_new`, состояние в `.myflow/`):
писатель glm-5.3 xhigh (решение владельца), при закрытом лимите z.ai —
запасной sol-high; ревьюер Codex (gpt-6-astra), для слайса с отказом
роли — opus-cli (см. `HANDOFF.md`). Перед `next` сверить detail задачи с
HEAD и убедиться, что в нём сказано: писатель не запускает pytest на
Windows (тесты идут на iMac).

## Реализовано

- S5a/S5b foundation: React/TypeScript strict, Router/Query, auth/CSRF в памяти,
  темы, Ctrl+K, каталог с URL-фильтрами и пагинацией, reset flow.
- S6a: единый `/r/$slug`, форма по metadata и wire bounds;
  bigint/numeric остаются строками, поддержаны Unicode/enum/boolean/date/uuid.
- Canonical JSON/base64url `params/sort/offset/path`: ≤64 KiB, path ≤5,
  metadata validation до запуска; new tab, reload и Back сохраняют состояние.
- AG Grid Community/React 36.1.0, Infinite Row Model; sort reset и abort.
  Дефолтный view cap 500, меньший бюджет ревизии учитывается. Short byte-pages
  добираются по row count; row cap и cell-only truncation terminal.
- NDJSON принимается только после trailer и EOF; terminal error дочитывается.
  Footer считает уникальные row indices; empty/invalid/timeout/denied различны.
- Golos Text и AG Grid icon font локальны, CSP без `data:`/`unsafe-inline`.
  Theme vars задаются на внутреннем `.ag-theme-quartz`; лицензия в assets.

Исторические детали schema gate S6b сохранены в коммите `75529e0`.

## График/formats S6b

Коммит `bce9c5f`: ECharts bar/line и stacking по закрытому mapping, точное
форматирование bigint/numeric, masked/null = `—`, ISO date/datetime. График
использует загруженные строки; unsafe/nonfinite и duplicate pairs поясняются.
Light/dark/mobile captures и исторические результаты — в `docs/img/` и приёмке ниже.

## Историческая приёмка S6b

- `npm test -- --global-timeout 420000`: **81 passed**, exit 0, 242,83 с.
  Каталог, auth/reset, URL/grid, charts, keyboard и все WCAG A/AA audits pass.
- `report-results.spec.ts`: семь отдельных состояний — empty, truncated,
  timeout, denied, invalid_parameter, schema_drift, queue_timeout.
  Drift/queue используют второй guarded `sqlplus_test_*`; ACL восстанавливается.
  Исправлен текст `run.queue_timeout` по SCREENS после красного browser test.
- `report-performance.spec.ts`: M-FIRST ×100k Windows, `acc_viewer` до таймера,
  пустой order_id, default PK sort; 3 прогрева +20, nearest-rank 19-е значение.
  Baseline: **101 285** order_details, PostgreSQL 16.15, `northwind_ro`, read-only.
  **Клиент p95 621,8212 мс ≤1000; сервер p95 35 мс ≤300.** Сервер — terminal
  `GET run.duration_ms` первого view offset=0; между прогонами active_runs=0.
  Выборка/железо/версии/SHA256 — [JSON](evidence/s6b-m-first-windows-100k.json).
- Build/typecheck, `format:check`, `api:check`, Ruff трёх fixtures прошли.
  Новые light/dark/mobile captures просмотрены; overlap/page overflow нет.
  Служебные пересозданные PNG исключаются из коммита. На этапе S6b полный backend gate
  не запускался; текущий полный gate S7a1 — выше.

## Журнал axe incomplete

axe-core 4.13.0, теги `wcag2a`, `wcag2aa`, `wcag21a`, `wcag21aa`,
`wcag22a`, `wcag22aa`; правила не отключены. Полные JSON и результаты проверки
фокуса сохраняются в `web/test-results/` и attachments Playwright.

| Сцена | Результат incomplete | Разбор |
|---|---|---|
| Login/catalog light/dark; mobile catalog dark | Пусто | Pass |
| Palette light/dark; mobile Sheet dark | `aria-hidden-focus` / `focusable-modal-open` | Pass после явной проверки ниже |
| Редактор автора, открытое меню `Seal ▾`, light/dark (S7a4) | `aria-valid-attr-value` / `controlsWithinPopup` на триггере | Pass после проверки «Меню» ниже |
| Редактор автора, диалог подтверждения Seal, light/dark (S7a4) | `aria-hidden-focus` / `focusable-modal-open`; `color-contrast` / `elmPartiallyObscuring` | Pass после проверок «Диалог» ниже |
| Экран отчёта со ссылками в ячейках и цель drill с breadcrumb, light/dark/mobile (S8b) | Пусто | Pass; до правки ширины кнопки — `target-size` на кнопках уже 24px |

При открытой модалке axe не проверяет event-driven удержание фокуса и
возвращает incomplete для скрытого `#root` и двух focus guards Radix.
Тест допускает только этот check на этих hidden nodes, перебирает Tab и
Shift+Tab через границы модалки и пробует `.focus()` на каждом target и
каждом relatedNode. Фокус остаётся внутри видимого dialog. Все прочие
incomplete, новые checks или выход фокуса делают тест красным.

Меню (S7a4, `auditMenu` в `web/tests/authoring-publish.spec.ts`). axe 4.13
возвращает `aria-valid-attr-value` с `messageKey = controlsWithinPopup` для
любого триггера с `aria-haspopup` и `aria-controls`, существует id или нет.
Тест допускает только этот результат и только на триггере, затем проверяет,
что `aria-controls` — id ровно одного элемента, видимого `role="menu"`.
Меню немодальное (`modal={false}`): модальное меню Radix даёт нарушение
`aria-hidden-focus`.

Диалог (S7a4, `auditDialog` там же). На странице редактора Radix не скрывает
`#root` целиком: области `aria-live` остаются доступными, остальное
скрывается по частям (`aria-hidden="true"` и `data-aria-hidden="true"`;
10 узлов, один related node — внутри shadow root CodeMirror). Тест допускает
`focusable-modal-open` только на таких узлах вне диалога, перебирает Tab и
Shift+Tab и пробует `.focus()` на каждом узле. `color-contrast` /
`elmPartiallyObscuring` относится к описанию диалога, перенесённому на две
строки: строки лежат над разными элементами страницы. Тест проверяет, что
поверхность диалога непрозрачна (opacity 1, фонового изображения нет,
alpha 255), затем скрывает страницу под диалогом (`visibility: hidden` на
`#root`) и повторяет аудит по `[role="dialog"]`: нарушений и incomplete
нет, описание проходит `color-contrast` (6,57:1 в светлой теме, 7,81:1 в
тёмной; порог 4,5:1). Любой другой incomplete делает тест красным.

## Следующий атомарный этап

Следующий этап — S9b (интерфейс экспорта и приёмка UX-6; сервер S9a
готов), затем S10 (раздел выше); открытыми остаются
решение о push коммитов сессий 2026-10-04 и 2026-10-05 и сведение состояния
контроллера MyFlow с HEAD.
×1M и приёмочные замеры на iMac остаются S13/S15, их показатели не проверены. Cap 500; пользователь
задаёт действующий бюджет проверок в AGENTS.md. Drill готов (S8), у экспорта готов
сервер (S9a); интерфейс экспорта и admin позднее, `/ask` скрыт.
Production deployment не настроен: CSP/HSTS доказаны на Vite preview;
проверка реального HTTPS входит в последующие deployment/security гейты.

Рабочее окружение: Windows PowerShell 5.1, UTF-8/LF, локальный PostgreSQL 16,
Node 24.21.0 в `.tools/node-v24.21.0-win-x64`. Fixture создаёт и удаляет только
guarded `sqlplus_test_*`, Northwind читает через `northwind_ro`. При аварии — из `web/`
`node scripts/e2e-api.mjs --cleanup`. API и браузерные тесты запускать
последовательно. В S6b Grok, MyFlow, агенты, push и deploy не использовались;
S7a1 завершён Codex через сохранённый legacy gate. S7a2, S7a3 и S7a4 прошли
через MyFlow; коммиты S7a1 и S7a2 отправлены в `origin/main` 2026-10-02,
S7a3, TPORT1 и S7a4 — 2026-10-03; deploy не выполнялся. ACL1 (2026-10-04)
открыт через MyFlow и закончен вне контроллера; его проверки шли только на
iMac: по указанию владельца на Windows не поднимаются WSL, Docker и
подобное, а локальный PostgreSQL в ту сессию не запускался.
