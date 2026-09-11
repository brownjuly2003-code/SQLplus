# HANDOFF — SQLplus

Обновлено 2026-09-11. Остановились после закрытия слайса S0c: среда фазы 0 готова на обеих машинах. Следующая сессия начинает с S1a1.

## Где остановились

| Задача | Итог | Коммит |
|---|---|---|
| S0a — контракт приёмки `docs/ACCEPTANCE.md` | PASS | 8abf08d |
| S0b — PostgreSQL 16 на Windows и iMac, роли, гранты, `env/verify_env.py` | PASS | ae64950 |
| S0c — Northwind и варианты ×100k/×1M на обеих машинах | PASS | 3aefc0d |

S0c ревьюил codex в три прохода: находок 4 → 1 → 0, максимальная severity 9 → 6 → 0. Все находки исправлены, полный гейт зелёный. Реальный вывод обеих машин лежит в `env/README.md`.

Открыто 13 задач фазы 0, порядок:

1. S1a1 → S1a2 → S1a3 → S1a4 → S1a5.
2. S1aR — ревью R1.
3. S1b1, затем пробы S1b2–S1b5.
4. S1c — evidence gate, R1b, go/no-go.
5. S1d.

Задачи фаз 1–3 регистрируются после go на S1c. До go код продукта (`api/`, `web/`) не пишется.

### Что сделано после коммита S0c

- **Гейт.** В `gate.steps` добавлен шаг `pytest` (level full, `{python} -m pytest -q tests`).
  - Раньше полный гейт тестов не запускал: verify_cmd задач S0b и S0c — это `verify_env.py`, поэтому `status` показывал `OK-NO-TESTS`.
  - Fast-гейт, как и раньше, гоняет focused-тесты из дельты.
  - Сейчас в `tests/` 126 тестов, прогон занимает 2–3 с, живую базу они не трогают.
- **Устаревшие подсказки.** `plan-validate` предупреждал о 12 задачах: их файлы (`docs/ACCEPTANCE.md`, `env/README.md`, `env/verify_env.py`) изменились в S0a–S0c. Detail каждой задачи перечитан.
  - В S1a2 дописано: отмена идёт по `M-CANCEL` (ACCEPTANCE §7.3), дефолты бюджетов берутся из таблицы §7.7. Прежняя формулировка «запрос исчезает из `pg_stat_activity`» противоречила §7.3.
  - В S1a5 дописано: пункты и критерии ACCEPTANCE — это UX-1…UX-8 и UI-1…UI-9 (§13.1).
  - Остальные 10 задач верны. Подсказка снята через `task-edit --hint-ok`, в журнале есть пометка.
- **Ложный совет `status`.** `status` предлагает `close S1aR --commit 8abf08d` и `close S1c --commit 8abf08d`. Причина в том, что S0a создал `docs/ACCEPTANCE.md`, а этот файл есть в `files_hint` обеих задач. Задачи не выполнены, закрывать их нельзя (дефект 9 ниже).

## Как продолжить

1. Открыть новую сессию в `D:\SQLplus`: старую после паузы не продолжать. В новой сессии заработают и субагенты `myflow-*`: в этой они не резолвятся, потому что записаны после её старта. Прочитать этот файл, `README.md` и `plan.md`.
2. Выполнить `/myflow_new продолжи`. `myflow_new continue` покажет последний чекпоинт и `next eligible`.
3. Запустить `myflow_new next --new-turn --task S1a1` и дальше идти обычным циклом:
   - `writer --detach`;
   - `done --detach`;
   - `review-run --detach`, при exit 7 — ремонт;
   - `gate --full --detach`;
   - scoped `git add` + `git commit`;
   - `attach-commit <T> --summary-file …`;
   - `git push origin main`.

Контроллер вызывается так: `python C:/Users/uedom/.claude/skills/myflow_new/scripts/myflow_new.py`. Команды запускаются из корня проекта. Состояние лежит в `.myflow/`, эта папка вне git.

## Роли и бюджет

- Писатель — `grokw` (grok-4.6 xhigh). Запасные: grok, opus high, terra-xhigh через Codex, opus xhigh, sonnet-субагент.
- Ревьюер — `codex` (companion, `CODEX_HOME=C:\Users\uedom\.codex-work`, профиль cw), effort high.
  - Первый запасной, glm-5.3, на 2026-09-11 недоступен.
  - Второй голос: fable medium → terra-xhigh.
- S1aR (ревью R1) по плану проводит gpt-5.6-sol xhigh через Codex. Ревьюера нужно переключить перед S1aR: кандидата или ключ смотреть в `myflow_new roles` и help_new.md §9.2. После S1aR вернуть: `roles set reviewer --candidate codex --effort high`.
- Бюджет прогона `limits.run_tokens` — 30 000 000 billable, решение по делегированию владельца.
  - Потрачено 5,07 млн billable за 3 слайса: писатель 4,40 млн, ревьюер 0,68 млн. По отчётам CLI это $4,78.
  - Средний слайс стоит 1,69 млн. Прогноз контроллера — ещё около 22 млн на 13 задач, итого около 27 млн.
  - Это выше порога 80 % (24 млн): по среднему `next` откажет в районе S1c–S1d. Тогда оркестратор по делегированию поднимает бюджет командой `config set limits.run_tokens N --note …`, решение попадает в журнал.

## iMac-часть (писатель её не выполняет)

- grok не может выполнять ssh/scp: это запрещено политикой агента. iMac-часть слайса выполняет оркестратор скриптами из `.myflow/orchestrator/` (вне git):
  - `imac_s0b.sh` — кластер;
  - `imac_s0c.sh` — сборка Northwind и verify;
  - `imac_init.py`.

  Реальный лог уходит писателю через `writer --note`, писатель переносит его в `env/README.md`.
- Наш кластер на iMac: Postgres.app 16.15, порт 5433, `~/Library/Application Support/Postgres/var-16-sqlplus`, python3 3.9.6.
- **Не трогать**: чужой PostgreSQL 14 (EDB, 127.0.0.1:55432) и бота `~/atv2`. Скрипты печатают слушателей до и после прогона: pid PG14 должен совпадать.
- Windows: служба `postgresql-x64-16` (EDB 16.15), порт 5432. Docker на Windows не используется.
- Пароли хранятся только в pgpass (`%APPDATA%\postgresql\pgpass.conf`, `~/.pgpass`) и в вывод не попадают.
  - Строки `northwind_ro` заведены на каждую базу и на оба хоста (`localhost`, `127.0.0.1`).
  - Строки для новых баз Northwind сборка дописывает сама, по правилу первой совпавшей строки libpq.
  - Пароль выбирает только libpq: `verify_env.py` pgpass не читает и `PGPASSWORD` не задаёт.
- Данные Northwind (`env/data/`) в git не попадают. Команды:
  - сборка: `python env/build_northwind.py [--port 5433]`;
  - проверка: `python env/verify_env.py --northwind` (37 проверок) и без флага (13 проверок S0b).

## Ожидание фоновых задач

`job wait` и `job status` для ожидания ненадёжны: см. дефекты 3–5 ниже.

- Ждать одним Monitor: `bash D:/SQLplus/.myflow/orchestrator/wait_mf.sh <job-id> 30`. Скрипт читает `.myflow/jobs/<id>.json` и печатает одну строку, когда job завершится.
- Запускать и ждать тоже можно одним Monitor: `bash D:/SQLplus/.myflow/orchestrator/mf_launch_wait.sh review-run` (или `gate --full`). Скрипт сам добавляет `--detach`, печатает `STARTED: <id>` и ждёт этот job.
- Строки итога гейта в логах: у быстрого — `GATE GREEN (fast)`, у полного — `GATE FULL: GREEN`.
  - Полный гейт печатает GREEN, даже если ни один тест не выполнялся (дефект 8).
  - Проверять стоит `status` (`last gate`) или строку шага `[PASS] pytest`.

## Дефекты контура MyFlow

Все записаны через `myflow_new defect`. `myflow_new issues` собирает их в отчёт в `D:/Runbook/issues/`.

1. roles, sev 5: ответ grok «free Grok Build usage limit» не распознаётся как лимит обращений — 5 пустых ретраев.
2. roles, sev 5: писатель grok не выполняет ssh/scp, поэтому iMac-часть делает оркестратор.
3. controller, sev 3: `job status <id>` печатает все job'ы, а не только запрошенный.
4. controller, sev 4: `job status` показывает 10 «newest» job'ов по имени файла, поэтому done-* выпадают.
5. docs, sev 3: правило 3 навыка (фоновый `job wait`) конфликтует с тем, что фоновые wait-джобы снимаются первыми при нехватке памяти.
6. repair, sev 4: в S0b открылся «REPAIR pass 3/2» сверх `max_repair`.
7. gate, sev 2: у fast и full разный формат строки итога гейта.
8. gate, sev 3: `gate --full` печатает `GATE FULL: GREEN`, хотя ни один тест не выполнялся. `status` того же гейта показывает `OK-NO-TESTS`.
9. controller, sev 3: эвристика «задачу затронул чужой коммит» срабатывает на общих файлах. Из-за неё идут предупреждения `attach-commit` для S1b1–S1d и совет `status` закрыть S1aR и S1c коммитом S0a.

## Решения, принятые по делегированию

- Владелец делегировал 2026-09-10: «Все решения на тебе. Комиты и пуши тоже на тебе». Одобрения, которые `plan.md` отдаёт владельцу, принимает оркестратор с пометкой «по делегированию».
- Northwind:
  - источник — дамп pthom/northwind_psql cd0ef28d, SHA-256 закреплён;
  - клоны: `order_id + k·100000`, даты `+ k·21` день, потолок дат 2026-06-30;
  - базы создаются с `LOCALE 'C'`, чтобы сортировка совпадала на обеих машинах;
  - `northwind_ro` проверяется каталогом: нет прав на запись ни на одно отношение.
- В detail задачи S1aR дописаны три пункта: сверка F-S0a-16, формулировка M-CANCEL в S3b `plan.md`, железо iMac в ACCEPTANCE §6.2.
- 2026-09-11 оркестратор добавил шаг `pytest` в полный гейт и уточнил detail S1a2 и S1a5 по ACCEPTANCE (см. «Что сделано после коммита S0c»).
- Правила владельца:
  - без Docker на Windows;
  - iMac — машина для экспериментов;
  - системный Node 22 не заменять;
  - данные и секреты — не в git;
  - процессы `codex app-server` не убивать списком;
  - качество важнее «галочки».
