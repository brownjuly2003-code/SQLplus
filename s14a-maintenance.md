# S14a2 — reaper и retention purge по расписанию

Срез 2026-10-28 поверх `0197d83`, без MyFlow. Часть S14a, остальной
чек-лист — [s14a-shutdown.md](s14a-shutdown.md). До среза reaper
(`reap_runs`) звали только тесты, retention purge — только admin route по
запросу (S10).

- [x] `sqlplus maintenance reap` — один проход reaper (`EXEC_PIPELINE.md`
  §11.3), печатает число прерванных runs.
- [x] `sqlplus maintenance purge [--batch-size N] [--max-batches M]
  [--dry-run]` — пакеты admin purge для `run`, затем `session`; одна строка
  canonical JSON на entity.
- [x] Пакет admin purge вынесен в `api/src/sqlplus/retention.py`
  (`purge_batch`), route `POST /api/v1/admin/retention/purge` зовёт его же;
  тесты S10 (`test_retention_s10.py`) не менялись и проходят.
- [x] `api/tests/test_maintenance_s14a.py` — 23 теста.
- [x] Docs: `docs/API.md` «Maintenance CLI», `docs/specs/operations.md`,
  `docs/EXEC_PIPELINE.md` §11.3, `docs/DATA_MODEL.md` Retention.
- [ ] Таймер развёртывания (systemd timer, cron) — S14a3, с упаковкой.

## Решение

- Расписание — таймер развёртывания, который запускает команду CLI, а не
  фоновая задача в `sqlplus serve`. Reaper нужен после падения worker, и
  таймер работает, пока api лежит или перезапускается. В процессе, который
  drain'ит при shutdown (§9.2), не появляется ещё одна задача.
- `reap` — sync psycopg, как остальные операторские команды; `reap_runs` тот
  же, что в тестах reaper (S3b): cutoff — время `assist` минус
  `reaper_grace_ms`, conditional UPDATE, `aborted/deadline_reaper`.
- `purge` — async: пакет admin purge асинхронный, CLI зовёт его через
  `asyncio.run` с `loop_factory` (selector loop для psycopg на Windows).
  Каждый пакет — своя transaction со своим cutoff, как в route.
- Цикл по entity кончается, когда eligible строк не осталось, когда пакет
  ничего не удалил или после `--max-batches` пакетов. Пакет удаляет ноль строк
  при `--dry-run` или когда все оставшиеся eligible строки держит другой
  purge: SKIP LOCKED их пропускает, `has_more` их считает, следующий пакет был
  бы тем же. По умолчанию запуск удаляет до 100 × 1000 строк entity, остаток —
  следующему запуску.
- Строка entity печатается сразу после её пакетов: если `session` упадёт (нет
  политики, обрыв соединения), удалённое по `run` остаётся в stdout журнала
  таймера.
- N и M — 1..10000 каноническими цифрами: `int()` принимает `+2`, ` 2` и
  `2_0`; граница N — та же, что у `batch_size` admin route. Неверное число —
  exit 2 строкой `SafeArgumentParser` без значения.

## Мутации

`cli.py`, по одной, файл каждый раз восстановлен, прогон
`test_maintenance_s14a.py` на Windows:

| мутация | её убивает |
|---|---|
| нет выхода по «пакет ничего не удалил» | `test_purge_dry_run_counts_one_batch_and_deletes_nothing`, `test_purge_leaves_a_row_another_purge_holds` |
| нет предела `--max-batches` | `test_purge_stops_at_max_batches_and_the_next_run_goes_on` |
| один пакет на entity | `test_purge_deletes_past_retention_in_batches`, `…_stops_at_max_batches_…`, `…_leaves_a_row_another_purge_holds` |
| нет верхней границы 10000 | `test_counts_are_canonical_digits_up_to_10000` (`10001`) |
| строки печатаются после всех entity | `test_purge_without_policy_fails_closed_after_what_it_did` |
| строки не печатаются | шесть тестов purge |

## Прогоны

- Windows: `test_maintenance_s14a.py` и `test_retention_s10.py` — 36 passed
  за 62 с; тесты, которые разбирают `API.md` и `DATA_MODEL.md`
  (`test_endpoint_stubs.py`, `test_openapi_diff.py`, `test_migrations.py`), —
  103 passed за 214 с; корневой `tests/` — 418 passed и 2 skipped за 133 с.
- iMac: весь API-набор на `0197d83` + рабочее дерево — 1882 passed и
  3 skipped за 500 с.

## Открыто

- Таймер и юниты — S14a3; периодичность и `--max-batches` для развёртывания —
  там же, в `DEPLOY.md` (S14a4).
