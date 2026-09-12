# S1aR — независимое ревью Astra xhigh

Дата: 2026-09-12. Reviewer: `gpt-6-astra`, effort `xhigh`, агент
`/root/astra_r1`; реализация — Codex. Пользователь явно выбрал эту модель.
Полностью прочитаны ACCEPTANCE, DATA_MODEL, EXEC_PIPELINE, API, SECURITY,
SCREENS, EXTENSIONS, ARCHITECTURE, plan и CONTRACTS_INDEX. Это полный
документальный проход; reviewer не запускал product code и не менял файлы.

Итог: **R1 design gate PASS с явно отложенным R1-A07**. Полный проход и один
focused verification завершены: 13 findings исправлены, 1 medium отложен;
открытых severity ≥7 нет.

| ID | Sev | Finding | Disposition |
|---|---:|---|---|
| R1-A01 | 6 | Failed preview оставляет seal-ready metadata | Исправлено: metadata/version+1 и succeeded CAS в одной transaction, CAS loser rollback; EXEC §1.2/10.1, API, DATA_MODEL, SCREENS |
| R1-A02 | 6 | Hidden link mapping source нет в projection | Исправлено: PUT/seal требуют visible, sensitivity none; API/DATA_MODEL/EXEC |
| R1-A03 | 6 | Row link не определяет trigger cell | Исправлено: exact trigger_column в API/EXEC, группировка SCREENS |
| R1-A04 | 6 | Python int/NULL не фиксируют SQL parameter type | Исправлено: allowlisted generated CAST в bind/parse/preview/run; EXEC §2/4, controls S1b/S3a |
| R1-A05 | 6 | Short response несовместим с fixed grid block | Исправлено: adapter добирает один getRows несколькими bounded POST; EXEC §8, SCREENS, точные controls S1b/S6a |
| R1-A06 | 5 | Нет browser reset-link consumer | Исправлено: reset-mode /login, fragment token, password reset POST, active-session case; API/SCREENS, S5b |
| R1-A07 | 5 | Нет exact visualization/chart/format schema | Отложено с причиной и blocking DoD в plan S6b до реализации chart/editor S6b/S7a; reviewer признал такую отсрочку допустимой для R1 |
| R1-A08 | 5 | Secret CHECK допускает SQL NULL и string key_version | Исправлено: predicate IS TRUE, JSON number + positive integer; 6 negative sql-test в DATA_MODEL |
| R1-A09 | 4 | NL cap128 против core cap100 | Исправлено: API/EXTENSIONS/INDEX cap100 |
| R1-A10 | 4 | Extension deadline/decrypt stage неоднозначны | Исправлено: t0 до DNS, явные started_at/deadline_at, pre-audit decrypt; EXTENSIONS §6–8 |
| R1-A11 | 4 | Cancel требует исчезновения pool backend | Исправлено: SECURITY SEC-S3B-08 использует M-CANCEL |
| R1-A12 | 4 | Retired detail возвращает draft status | Исправлено: общий derived status list/detail API |
| R1-A13 | 4 | Retire не освобождает slug для create | Исправлено: ACCEPTANCE §4.5 создаёт _ui канон |
| R1-A14 | 4 | UX-7 требует journal для pre-run denied | Исправлено: pre-run HTTP/no run, journal только после INSERT; ACCEPTANCE UX-7 |

## Проверки реализации исправлений

- Mac red: DATA_MODEL с новыми negatives и исходными CHECK:
  `python /tmp/sqlplus-s1ar-ddl_check.py /tmp/sqlplus-s1ar-red-DATA_MODEL.md
  --host localhost --port 5433 --psql <PG16 psql>`:
  33 passed, 5 failed, exit 1. Пять malformed payloads приняты; env null
  уже отклонялся. Все fixtures и прежние negatives прошли; база удалена.
- Mac green: snapshot `/tmp/sqlplus-s1ar-astra.G9iy1P`, SHA-256
  `f9068c76c975e091d5817b9c6e0f9aa44db246e21dfec39f35b5a70e13f9efd6`.
  `env/verify_env.py` — 13 passed, 0 failed; `tools/ddl_check.py` —
  38 passed, 0 failed (14 negatives); `tools/api_index.py --check` —
  51 endpoints, 21 errors; `python -m pytest -q tests` — 144 passed,
  1 Windows-specific skip. Все exit 0, SSH `DONE status=0`, PG14 listener
  неизменён. После snapshot менялись только пояснения/review/state docs.
- Локально `python -m ruff check .`, `python -m ruff format --check .` — pass;
  `python -m pytest -q tests/test_s0b_repair2.py::test_fs0b6_pg_init_missing_variable_exits_nonzero`
  — 1 passed, exit 0. Полный pytest на Windows не запускался.
- SQL-level Mac read-only PREPARE smoke: `CAST($1 AS integer)` для 1/40000
  возвращает type integer; `CAST($1 AS integer) IS NULL` при NULL=true.
  psql exit 0, transaction rollback. Psycopg renderer controls остаются S1b/S3a.
- Индекс независимо сопоставлен parser-ом с DDL/API: 51 endpoint без пропусков
  и дублей, 19 таблиц/189 полей, 21 error class; ссылки разрешаются.
- Focused независимая проверка: Astra подтвердила A01/A04/A05/A06/A08/A09/A10/A14,
  CHECK predicates и 6 новых negatives; противоречий в проверенных изменениях
  не осталось. A07 и ссылки API/SCREENS/INDEX согласованы с plan S6b.
  Reviewer независимо читал документы; Mac результаты предоставлены Codex.
- `git -c core.autocrlf=false diff --check` — pass перед фиксацией.

Runtime preview/cancel/grid/auth ещё не реализован: документальные controls
переданы соответствующим слайсам и не выдаются за выполненные product tests.
