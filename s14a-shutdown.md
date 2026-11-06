# S14a — упаковка, миграции, бэкап, shutdown (S14a1)

Срез 2026-10-28 поверх `d9f538b`, без MyFlow. S14a1 — `M-SHUTDOWN`
(`docs/ACCEPTANCE.md` §7.5) через процесс, который запускает развёртывание:
console script `sqlplus serve` и сигнал ОС. Остальное из S14a — в «Открыто».

- [x] `api/tests/test_shutdown_s14a.py`: `sqlplus serve` отдельным процессом,
  SIGTERM на iMac, `CTRL_BREAK_EVENT` группе процессов на Windows. Export без
  первой строки и view на 3 с; через секунду второй сигнал; новые run и
  export — 503 и через 1 с, и через 25 с; выход в окне 30–35 с, код 0, в
  логе нет `http.unhandled` и traceback.
- [x] Находка: export, отменённый по shutdown, отдавал HTTP 500 `internal`
  вместо 499 `cancelled`. Исправлено в `api/src/sqlplus/execution/watch.py`.
- [x] `drain()` больше не бросает `TimeoutError`, если cleanup после отмены
  дольше 4 с: выход идёт, run остаётся `running` для reaper.
- [x] Сценарии — `docs/specs/operations.md`, `docs/specs/execution.md`;
  `docs/EXEC_PIPELINE.md` §9.2, §12 и п. 11 evidence; `docs/API.md`.
- [x] S14a2 — maintenance по расписанию: `sqlplus maintenance reap` и
  `purge` для таймера — [s14a-maintenance.md](s14a-maintenance.md).
- [x] S14a3a — статика frontend: HTML shell из `sqlplus serve` при
  `SQLPLUS_WEB_ROOT` — [s14a-web-shell.md](s14a-web-shell.md).
- [x] S14a3b и S14a3c — остальная упаковка: `deploy/` (env-пример, юниты,
  таймеры maintenance, nginx с ограничением частоты входа) —
  [s14a-deploy.md](s14a-deploy.md); notices, provenance, wheel и sdist —
  [s14a-supply.md](s14a-supply.md). Compose отклонён владельцем 2026-10-28
  (`docs/V2_GAPS.md`). Доработки по ревью Codex — в работе.
- [x] S14a4 — `docs/DEPLOY.md` (`e9cf6e8`): ключ, копия и восстановление
  `assist`, репетиция миграций на копии, таймеры; экспорт ревизий в Git по
  расписанию — с доработкой `deploy/`.
- [x] S14a5 — DoD: restore на чистом кластере с ключом (RTO 157 с),
  `M-INSTALL` — 557 с при пороге 30 мин — [s14a-install.md](s14a-install.md).

## Решение

- Процесс — console script `sqlplus` из venv, как его запустит systemd, а не
  `run_serve` в потоке теста: сигнал доставляет ОС. На Windows это дерево
  `sqlplus.exe` (trampoline uv) → python venv → базовый python; на macOS
  console script — скрипт с shebang, и его pid — сам интерпретатор. `exit_s` —
  до исчезновения последнего процесса дерева; тест печатает время каждого.
- Windows: эквивалент SIGTERM — `CTRL_BREAK_EVENT` группе, созданной с
  `CREATE_NEW_PROCESS_GROUP`. `taskkill /F` и `Popen.terminate` дают
  `TerminateProcess`, который §7.5 запрещает. uvicorn ловит SIGBREAK тем же
  `handle_exit`, что SIGTERM.
- В core нет X1: ask всегда 503 `extension_unavailable` (S10), ему нечего
  дожидаться. Active ask проверяет X1.
- `/health/ready` во время drain не менялся: 503 новым операциям даёт
  admission.
- Контракт уточнён 2026-11-06 по решению владельца 2026-11-01 («Поправить
  контракт»), код не менялся: 35 с — когда отмены укладываются в своё
  ожидание; жёсткий предел по таймаутам кода — 44 с (раскладка —
  [s14a-deploy.md](s14a-deploy.md)); systemd добивает группу через
  `TimeoutStopSec=60`. Правки — `docs/ACCEPTANCE.md` §7.5 и сводка,
  `docs/specs/operations.md`, `docs/EXEC_PIPELINE.md` §9.2,
  `docs/CONTRACTS_INDEX.md`. Тест M-SHUTDOWN по-прежнему требует 30–35 с:
  его export отменяется сразу.

## Находка: 500 вместо 499 у клиента отменённого run

`TraceAccessMiddleware` (`BaseHTTPMiddleware`) запускает route отдельной
задачей. На shutdown watcher после `cancel_safe()` сразу отменял эту задачу,
`call_next` падал, middleware отдавал 500 `internal` и писал `http.unhandled`.
При disconnect этого не видно: клиента уже нет. При shutdown клиент ещё ждёт
ответа. Теперь shutdown, как deadline, даёт body окно закончить ответ —
2 с (`_SHUTDOWN_SETTLE_SECONDS`): 499 `cancelled` до начала ответа или
trailer `cancelled` после NDJSON header. Не уложился — задача отменяется.
Окно меньше 4 с ожидания в `drain()` (`_CANCEL_WAIT_SECONDS`), у disconnect
окна нет.

RED: первый прогон нового теста на Windows — export HTTP 500 `internal`
через 30,49 с, `http.unhandled` в логе.

## Замеры

| машина | сигнал | процессы исчезли | export 499 | view |
|---|---|---|---|---|
| iMac, macOS 13.7.8 | SIGTERM | 30,42 с | 30,02 с | 3,00 с |
| Windows 11 | `CTRL_BREAK_EVENT` | 30,53–30,66 с, четыре прогона | 30,09–30,13 с | 2,96–3,05 с |

Процесс без операций выходит сразу (порог теста — 5 с).

Выброс: один прогон на Windows под тяжёлой чужой нагрузкой (сессия pytest —
225 с) — 499 через 31,6 с, выход через 49,6 с. Диагностический launcher с
метками шагов показал в трёх прогонах shutdown приложения через 30,2–32,0 с
и быстрые шаги; следующие прогоны — 30,5–30,6 с. Причина выброса не найдена,
вероятно Defender. Запасного выхода по таймеру в процессе нет: тест печатает
время по каждому процессу, следующий выброс будет видно.

Второй провал на Windows (S14a3a): общий прогон семи файлов шёл 382 с вместо
86 с в повторе, тест реального процесса упал; замер потерян — сводку обрезал
`tail`. Отдельно и в повторе процессы исчезли через 30,56–30,63 и
31,28–31,36 с. Полный вывод таких прогонов писать в файл.

## Мутации

`watch.py`, по одной, файл каждый раз восстановлен:

| мутация | её убивает |
|---|---|
| у shutdown нет окна, как у disconnect | `test_cancel_lets_active_body_end_its_response[shutdown]`, `test_signal_drains_rejects_new_run_and_preserves_active_outcome[4-1.0-cancelled]`, тест реального процесса |
| `drain()` снова бросает `TimeoutError` | `test_drain_goes_on_when_cleanup_outlasts_the_wait` |
| одно окно 4 с у deadline и shutdown | `test_cancel_cancels_body_that_does_not_settle[shutdown-…]` |
| окно и у disconnect | `test_cancel_cancels_body_that_does_not_settle[disconnect-None]` |

## Прогоны

- iMac: `test_shutdown_s14a.py` и `test_run_s3b5.py` — 26 passed за 54 с;
  повтор `test_shutdown_s14a.py -rP` — 2 passed, замер выше; весь API-набор —
  1859 passed и 3 skipped за 518 с.
- Windows: те же два файла — 26 passed за 66 с, `test_run_s3b5.py` отдельно —
  24 passed за 22 с. Один прогон двух файлов шёл 12 мин 51 с и дал 3 failed
  при 23 passed; тест реального процесса в нём прошёл (выход 30,57–30,63 с).
  Какие тесты упали, не сохранилось: ключ `-rP` заменил сводку падений. В
  двух повторах падений нет, на iMac тоже.

## Открыто

- Reaper (`reap_runs`) в production никто не запускает: тесты зовут его
  напрямую. Run, чей cleanup пережил выход, останется `running`, пока reaper
  не встанет по расписанию — S14a2, вместе с purge. Команда есть с S14a2
  ([s14a-maintenance.md](s14a-maintenance.md)), таймер — S14a3.
- Active extension ask во время shutdown — X1.
