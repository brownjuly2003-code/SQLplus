# HANDOFF — SQLplus

Обновлено 2026-09-12 по Git и `.myflow/checkpoint.md`. S1a1–S1a5 завершены.
Текущая работа — подготовка S1aR (сквозная сверка контрактов и design gate R1).

## Проверенное состояние

| Поле | Значение |
|---|---|
| Последний завершённый слайс | `315b898` — S1a5; затем обновление документации `2bd6206` |
| MyFlow | `READY`, `current_task=null`, 8 завершённых слайсов |
| Последний checkpoint | S1a5, `2026-09-12T10:09:10` |
| Последний сохранённый gate | full GREEN, дерево `54bea2b35d13`, S1a5 |
| Последнее сохранённое review | S1a5: 0 actionable findings |
| Открытая задача | S1aR, `passes=false`; исправления контрактов не закрывают R1 |

Gate и review выше — результаты предыдущей сессии, не свежий прогон R1.
В текущей сессии исправлены `ACCEPTANCE.md`, `SECURITY.md` и `plan.md`:
ранние ACL-проверки отделены от полного HTTP preview в S4a; cancellation
согласован с M-CANCEL; железо iMac уточнено по S0b без изменения порогов.
Исправлены направление link mapping, отказ `/run` для draft всех ролей,
различие drill ACL 403 и DTO 400, три поля upstream NL request.
Полная сверка семи контрактов и независимое ревью R1 ещё не выполнены.

Свежая проверка 2026-09-12 на iMac, snapshot в
`/tmp/sqlplus-s1ar-doc-fixes.MkzsoL`:
- `python env/verify_env.py --host localhost --port 5433 --psql <PG16 psql>`:
  13 passed, 0 failed.
- `python tools/ddl_check.py docs/DATA_MODEL.md` с теми же PG16 flags:
  26 passed, 0 failed; временная база удалена checker-ом.
- `python tools/api_index.py --check docs/API.md`: 51 endpoints, 21 errors.
- `python -m pytest -q tests`: 144 passed, 1 skipped, exit 0.
  Пропущен штатный тест Windows psql на localhost:5432
  `test_fs0b6_pg_init_missing_variable_exits_nonzero`.
- SSH завершился `DONE status=0`; listener чужого PG14 не изменился.

Локальный общий pytest ранее ошибочно вызвал Windows `bash.exe` shim:
140 passed, 5 failed из-за Unix paths. Не повторять его на Windows;
полный набор запускать на Mac. Пропущенный тест отдельно проверен на Windows:
`python -m pytest -q tests/test_s0b_repair2.py::test_fs0b6_pg_init_missing_variable_exits_nonzero`
— 1 passed, exit 0; Unix shell этот тест не вызывает.
Этот прогон проверяет инструменты и DDL, но не доказывает design gate R1.

## Завершённые слайсы

S0a `8abf08d`, S0b `ae64950`, S0c `3aefc0d`;
S1a1 `79496ea`, S1a2 `a3471b5`, S1a3 `3709dfe`,
S1a4 `cdfa37a`, S1a5 `315b898`. Описание результатов — `README.md`.

## Следующая работа: S1aR

Источник полного задания — запись S1aR в `.myflow/tasks.json`.

1. Сверить целиком `ACCEPTANCE`, `DATA_MODEL`, `EXEC_PIPELINE`, `API`,
   `SECURITY`, `SCREENS`, `EXTENSIONS` с архитектурой и планом.
2. Создать `docs/CONTRACTS_INDEX.md`: словарь сущностей, полей, enum,
   ошибок, прав и бюджетов с владельцем определения; матрицу
   endpoint → таблицы → конвейер → security → экран → приёмка.
3. Исправить найденные несогласованности в документах-владельцах.
   Три исходных долга (F-S0a-16, M-CANCEL, железо iMac) уже исправлены
   и записаны в журналах. Продолжить сверку остальных требований;
   `CONTRACTS_INDEX.md` ещё не создан.
4. Выполнить проверки DDL, индекса API, тесты и полный релевантный gate.
5. R1 требует независимого `gpt-5.6-sol` xhigh review всего набора,
   а не только diff: нет открытых severity ≥ 7; medium исправлены,
   опровергнуты с доказательством либо перенесены в `plan.md` с причиной
   и целевым слайсом. До выполнения этого DoD S1aR не закрывать.

Порядок после R1: S1b1 → S1b2–S1b5 → S1c → S1d.
До evidence gate и go на S1c код продукта в `api/` и `web/` не создавать.

## Машины и ограничения

- Последнее указание владельца: на Windows не разворачивать WSL, Docker
  и подобное окружение; для этого использовать Mac. Не запускать локальные
  `bash`/WSL и не переносить старые shell-команды ожидания на Windows.
- Windows: уже установлен EDB PostgreSQL 16.15, порт 5432.
  Системный Node 22 не заменять.
- iMac: `julia@192.168.1.133`, macOS 13.7.8, Intel Core i5-7500 3.40 GHz,
  RAM 8 GiB (`hw.memsize=8589934592`), системный Python 3.9.6.
- Наш кластер iMac: Postgres.app 16.15, порт 5433,
  `~/Library/Application Support/Postgres/var-16-sqlplus`;
  бинарники `/Applications/Postgres.app/Contents/Versions/16/bin`.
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
Ревью R1/R1b — sol xhigh.

Дефекты контроллера: `D:/Runbook/issues/issues21.md`. Проверять фактические
шаги и exit codes; статус GREEN сам по себе не доказывает gate.

Локальные коммиты — после свежей проверки, staging только явных путей.
Push — только при действующем разрешении на конкретный target и после
всех требуемых проверок. Состояние remote в этой сессии не проверялось.
