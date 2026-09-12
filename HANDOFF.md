# HANDOFF — SQLplus

Обновлено 2026-09-12. S1b3 завершён на Windows и Intel iMac.
Следующий атомарный слайс — S1b4 (byte_cap/cell_cap и память).

## Проверенное состояние

- S1b1: wheel-only Python 3.13 backend и Node 24 frontend PASS на обеих
  машинах; pytest 5 passed, Ruff clean, TS 7.0.2 и 6.0.3 build clean.
- S1b2: 121 SQL case (60 accept / 61 reject), 233 pytest PASS и Ruff clean
  на обеих машинах. Все accepted прошли EXPLAIN как northwind_ro; фактический
  psycopg protocol SQL совпал с parse_sql. Pipeline p95: Windows 0,2319 мс,
  Intel Mac 0,5076 мс. Evidence: `spikes/sql_validation/README.md`.
- Финальный S1b2 Mac snapshot `~/sqlplus_spikes/sql-validation-s1b2-20260912-run1`:
  `DONE status=0`; PG16 PID 24623 и чужой PG14 PID 9086 сохранились.
- S1b3: async READ ONLY/SET LOCAL/named cursor, SQLSTATE 57014/25006,
  20+20 direct cancel, 50 pool cleanup и 20 raw-socket M-CANCEL PASS на обеих
  машинах. Socket p95: Windows 27,3578 мс, Mac 11,8627 мс; shutdown после
  30 s drain: 30,2362/30,2758 с. Evidence: `spikes/exec_runtime/README.md`.
- Финальный S1b3 Mac snapshot `~/sqlplus_spikes/exec-runtime-s1b3-20260912-run1`:
  6 passed, Ruff clean, `DONE status=0`; PG16 PID 24623 и PG14 PID 9086
  сохранились. S1c обязан использовать Selector loop на Windows,
  `cancel_safe()` и application-owned signal/drain lifecycle.
- Для Intel macOS закреплён `argon2-cffi-bindings==25.1.0`: у 26.1.0 нет
  wheel. Рекомендация для S1c — TypeScript 6.0.3; evidence и цифры в
  `spikes/toolchain/README.md`.
- Финальный Mac snapshot `~/sqlplus_spikes/toolchain-s1b1-20260912-run2`:
  `DONE status=0`; PG16 PID 24623 на 5433 и чужой PG14 PID 9086 на 55432
  сохранились.
- Полный проход семи контрактов, ARCHITECTURE, plan, CONTRACTS_INDEX и один
  focused verification: 13 findings исправлены, R1-A07 (severity 5) отложен.
- R1-A07 блокирует chart/editor реализацию S6b/S7a до exact schema;
  причина и DoD в plan S6b. Открытых high нет.
- CONTRACTS_INDEX покрывает 51 endpoint, 19 таблиц/189 полей, 21 error class.
- Review и точные доказательства: `docs/reviews/REVIEW_astra_R1.md`.
- Mac snapshot `/tmp/sqlplus-s1ar-astra.G9iy1P`, SHA-256
  `f9068c76c975e091d5817b9c6e0f9aa44db246e21dfec39f35b5a70e13f9efd6`.
- Mac `env/verify_env.py`: 13 passed, 0 failed; `tools/ddl_check.py`:
  38 passed, 0 failed (14 negatives). Red до исправления CHECK: 5 failures.
- Mac `python -m pytest -q tests`: 144 passed, 1 Windows-specific skip;
  API index: 51 endpoints/21 errors; SSH DONE status=0, PG14 listener сохранён.
- Локально Ruff check/format pass; Windows-specific psql test:
  `python -m pytest -q tests/test_s0b_repair2.py::test_fs0b6_pg_init_missing_variable_exits_nonzero`
  — 1 passed, exit 0. Полный pytest на Windows не запускать: он вызывает bash shim.
- SQL PREPARE smoke и S1b2 подтвердили typed CAST, nullable NULL и psycopg
  renderer. Product runtime ещё не реализован.
- Код продукта не создавался. Push не выполнялся; scoped commits см. git log.

## Завершённые слайсы

S0a `8abf08d`, S0b `ae64950`, S0c `3aefc0d`;
S1a1 `79496ea`, S1a2 `a3471b5`, S1a3 `3709dfe`,
S1a4 `cdfa37a`, S1a5 `315b898`, S1aR `cdf060f`, S1b1 `d29ff7c`,
S1b2 `14af3b7`, S1b3 — текущий коммит.
Описание результатов — `README.md`.

## Следующая работа: S1b4

Источник задания — S1b4 в `.myflow/tasks.json`, затем S1b5 → S1c → S1d.
Не запускать старый MyFlow writer/config: исполнитель Codex, не Grok.
S1b должен проверить уточнения R1: typed CAST, NULL и short grid blocks
40+40+20 с EOF/error/abort controls (plan S1b, EXEC §§2/4/8).
Preview metadata/CAS regression controls — S4a; reset-mode — S5b;
точная schema visualization/chart/format — обязательный gate перед S6b/S7a.
До evidence gate и go на S1c код продукта в `api/` и `web/` не создавать.

## Машины и ограничения

- Последнее указание владельца: на Windows не разворачивать WSL, Docker
  и подобное окружение; для этого использовать Mac. Не запускать локальные
  `bash`/WSL и не переносить старые shell-команды ожидания на Windows.
- Windows: уже установлен EDB PostgreSQL 16.15, порт 5432.
  Системный Node 22 не заменять; Node 24.21.0 лежит в `.tools/`.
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

## Контроллер и восстановление

Состояние вне Git: `.myflow/state.json`, `checkpoint.md`, `tasks.json`,
`blocked.md`; отчёты — `.myflow/reviews/` и `.myflow/reports/`.
Контроллер: `C:/Users/uedom/.claude/skills/myflow_new/scripts/myflow_new.py`.
Сначала сверять эти файлы с Git, затем выбирать незавершённую задачу.
Не запускать новый writer для уже закоммиченных S1a1–S1a5.

Исполнитель — Codex. Grok — только по новому явному указанию.
R1 завершён Astra xhigh по указанию владельца; R1b — по актуальному plan.

Дефекты контроллера: `D:/Runbook/issues/issues21.md`. Проверять фактические
шаги и exit codes; статус GREEN сам по себе не доказывает gate.

Локальные коммиты — после свежей проверки, staging только явных путей.
Push — только при действующем разрешении на конкретный target и после
всех требуемых проверок. Состояние remote в этой сессии не проверялось.
