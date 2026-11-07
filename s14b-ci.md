# S14b2 — CI для полного локального прогона, mypy ratchet, аудит на Linux

Срез 2026-10-29 поверх `90774ea`, без MyFlow. Контракт — `plan.md` S14b
(DoD: полный `ci_local.py --runner linux` PASS) и бриф оркестратора
`s14b2-ci-brief.md`. Бюджета на GitHub Actions нет (решение владельца
2026-10-28): workflow выполняет `ci_local.py` в свежем контейнере ubuntu 24.04
на iMac, тот же файл пойдёт на GitHub, когда Actions будет доступен.

Состояние: агент остановлен WIP-коммитом; RED, мутации и проверки на main
доделал оркестратор 2026-11-01 (раздел «Прогоны», «Мутации»).

- [x] `.github/workflows/ci.yml` — пять job на `ubuntu-24.04`, у каждого свой
  `timeout-minutes`: `lint`, `api-tests`, `api-load`, `root-tests`, `web-e2e`.
- [x] `tools/ci/pg_service.py` — пароль, SCRAM, роли, `assist` и Northwind
  для service `postgres:16`; `tools/ci/web_e2e.sh` — подготовка harness для
  Playwright под Xvfb.
- [x] mypy ratchet: `tools/mypy_ratchet.py`, `tools/mypy_baseline.json`.
- [x] `fresh-audit` в `supply-snapshot.yml` — с `windows-latest` на
  `ubuntu-24.04`, шаги на bash.
- [x] Корневые тесты: `tests/test_mypy_ratchet.py` (34),
  `tests/test_ci_pg_service.py` (11), `tests/test_ci_workflows.py` (17).
- [x] Docs: `docs/LICENSES.md` (где идёт `fresh-audit`), `docs/V2_GAPS.md`
  (строка CI).
- [x] RED на `90774ea`, таблица мутаций, lint-команды job на Windows,
  `ci_local.py --list` — оркестратор на main.
- [ ] Прогоны `ci_local.py --runner linux` — оркестратор.

## Решение

- **Ruff — версия gate.** `ruff==0.15.22` пином pip, как системный ruff
  gate: `ruff format --check .` и `ruff check .` из корня
  (`.myflow/config.json`). Ruff 0.16.7 из dev group api на том же дереве даёт
  351 замечание (UP031 143, FURB167 55, I001 26, SIM117 20 и другие): это
  правила, которых gate не запускает. Переход на 0.16 — отдельный срез с
  правкой кода и пина gate.
- **mypy ratchet.** mypy 2.4.1 через
  `uv run --directory api --frozen --with mypy==2.4.1` (lock не меняется),
  `--platform linux --python-version 3.13 src`, вывод `--output json`.
  Baseline — счётчики пар (файл, код ошибки) без номеров строк. Новая пара
  или рост счётчика — FAIL с перечнем пар и их ошибок. Падение — PASS, и
  скрипт называет пары, которые можно сжать. `--update` переписывает baseline
  только вниз. Crash mypy (exit 2) или exit, противоречащий выводу, — ERROR,
  exit 2. Замер: 202 ошибки, 51 пара, 24 файла (arg-type 92, index 40,
  attr-defined 32, misc 15, assignment 8, call-overload 7, var-annotated 3,
  return-value 2, union-attr 1, operator 1, method-assign 1).
- **Service без пароля в workflow.** `POSTGRES_PASSWORD` в yml был бы
  литералом пароля для secret scan. Service стартует с
  `POSTGRES_HOST_AUTH_METHOD: trust`, но trust ломает тесты: target-подключения
  идут с `require_auth=scram-sha-256`, тесты неверного пароля ждут отказа.
  Поэтому до тестов `tools/ci/pg_service.py`:
  - генерирует пароли и пишет `~/.pgpass` (`env/pg_matrix.py`);
  - ставит пароль superuser через `\getenv` psql: пароль только в env psql,
    не в argv и не в stdin, `log_min_error_statement = panic` на сессию;
  - переписывает `pg_hba.conf` server-side `COPY … TO :'hba_file'` на две
    строки `scram-sha-256` (`local all all`, `host all all all`: клиент
    приходит с адреса docker bridge), сверяет `pg_hba_file_rules`, делает
    `pg_reload_conf()`;
  - ждёт, пока подключение без пароля получает отказ, а с паролем проходит;
  - готовит роли, `assist` и northwind ×1, ×100k, ×1M шагами harness
    (`pg_matrix.init_roles`, `northwind`, `verify`).
- **Клиент 16 в BINDIR сервера.** `test_secrets_recovery_s12.py` берёт
  `pg_dump` и `pg_restore` из `BINDIR` view `pg_config` сервера
  (`/usr/lib/postgresql/16/bin` в образе `postgres:16`) и ищет их на хосте
  тестов. `apt-get install postgresql-client-16` кладёт их туда же;
  `pg_service.py` сверяет major psql и pg_dump до записи pgpass.
- **web/dist в `api-tests`.** Тест shell отдаёт настоящую сборку: `npm ci` и
  `npm run build` идут до pytest.
- **Тесты времени S13 — отдельный job `api-load` с одним повтором.**
  `test_load_s13.py` проверяет вход в слот за 2 с и окна очереди 3–7 с на
  `northwind_1m`. На машине в покое это держится (evidence S13c), под чужой
  нагрузкой — нет: на iMac 2026-10-29 файл дважды упал в разных тестах при
  работавшей VM colima другого проекта (5,8 с против < 2 с), на Windows в
  S13d вход в слот занимал 3,4–5,1 с.
  - `api-tests` идёт с `--ignore=tests/test_load_s13.py`, `api-load` — только
    этот файл, со своим service.
  - Шаг `api-load`: `pytest … && exit 0`, затем `::warning::` и
    `pytest --lf` — повторяются только упавшие тесты, второй отказ красный.
    Пороги и assert не ослаблены, `continue-on-error` нет.
  - Почему не marker: marker требует правки `pyproject.toml` или
    `conftest.py` и самого теста, а пороги теста — контракт S13. Разделение по
    файлу ничего в api не меняет.
  - Почему повтор, а не только отдельный job: штамп `ci_local.py` ставит
    только полный прогон, и разовая помеха на общем iMac стоила бы нового
    полного прогона. Регрессия, которая воспроизводится, падает и на повторе.
  - Договор держит `tests/test_ci_workflows.py`: файлы `--ignore` в
    `api-tests` совпадают с файлами `api-load` и существуют, повтор ровно
    один и только `--lf`, ни один другой pytest-шаг не выбирает и не
    повторяет тесты (`-k`, `-m`, `--deselect`, `--ignore`, `--lf`).
  - Остальные assert времени остаются в `api-tests`: `test_health_ready`
    < 3 с, `test_ops_s14b` < 6–8 с, `test_targets_s2c2` ≤ 8–9 с — дедлайны с
    запасом в секунды, на iMac не падали. Если начнут, файл переезжает в
    `api-load` правкой одной строки, корневой тест сверит обе стороны.
- **`root-tests`.** Системный Python 3.13 и `pytest==9.1.1` без пакета
  `sqlplus`, `npm ci` в `web`. 19 файлов, которых не запускает ни один другой
  workflow. `tests/test_ci_workflows.py` требует, чтобы каждый
  `tests/test_*.py` шёл ровно в одном workflow и ни один workflow не запускал
  `tests/` целиком.
- **`web-e2e`.** `tools/ci/web_e2e.sh` повторяет подготовку
  `imac_e2e.sh`: `npm ci`, `npx playwright install --with-deps chromium`,
  `uv sync --frozen`, `npm run build`, сброс переменных web-root и evidence,
  `node scripts/e2e-api.mjs --cleanup`, затем
  `xvfb-run … npx playwright test`. `headless: false` в конфиге не тронут
  (решение владельца). Канала браузера конфиг не задаёт: `Desktop Chrome`
  Playwright 1.63 — chromium без channel, ставится bundled Chromium. Ключ
  `SQLPLUS_SECRET_KEY` генерирует fixture API на каждый прогон, в скрипте
  секрета нет.
- **`fresh-audit` — на Linux.** Windows шагам не нужен: `supply_pins.py`,
  `npm audit` и `npm sbom` по lock, `pip-audit` по пинам, `supply_check.py`.
  PowerShell был обвязкой для записи UTF-8 и exit code; bash-редирект пишет
  байты npm как есть, exit code npm остаётся exit code шага. Это
  единственная правка существующего workflow: job теперь выполняет
  `ci_local.py`, раньше он давал SKIPJOB и INCOMPLETE.
- **Общий HOME у job одного прогона `ci_local.py`.** Контейнер один, и
  `~/.pgpass` из `api-tests` виден следующим job; каждый job задаёт пароли
  своему свежему service из того же pgpass.
- **Таймауты.** `lint` 20, `api-tests` 90, `api-load` 45, `root-tests` 20,
  `web-e2e` 90 минут. `ci_local.py` применяет `timeout-minutes` job к каждому
  шагу, а ждёт прогон `--max-minutes` (по умолчанию 120).

## Прогоны

На Windows, в worktree агента.

- **Корневые тесты среза.** `tests/test_mypy_ratchet.py` 34 passed,
  `tests/test_ci_pg_service.py` 10 passed, `tests/test_ci_workflows.py`
  16 passed.
- **Ratchet по-настоящему.** `python tools/mypy_ratchet.py` —
  `PASS mypy ratchet (mypy==2.4.1): 202 errors in 51 pairs, baseline 202`,
  около 9 с.
- **`pg_service.py` на throwaway-кластере.** PostgreSQL 16.15, порт 55990,
  trust, свой pgpass через `APPDATA` и `PGPASSFILE`: exit 0 за 198 с,
  `verify_env` — 37 passed, 0 failed. В `pg_hba.conf` ровно две строки
  `scram-sha-256`, в pgpass 10 строк. В server log ни одного вхождения
  паролей и ни одной строки со словом password.
- **API-тесты на этом кластере после SCRAM.** `test_targets_s2c2.py`,
  `test_target_auth_s12.py`, `test_secrets_recovery_s12.py`: 47 passed за
  62 с.
- **Шаг `api-load` по ci.yml на этом кластере.** Текст шага взят из ci.yml
  парсером корневого теста и выполнен как bash-шаг. На Windows в это время
  шли прогоны двух других агентов. Первый проход: 4 failed, 3 passed за
  447 с — очередь, fairness (вход в слот 3,1 с при пороге < 2 с), оба теста
  `M-MEM-EXPORT` (экспорт оборван на 164 002 строках из 200 001). Повтор
  `--lf`: те же 4 failed за 295 с, fairness 15,0 с. Шаг — exit 1 за 780 с.
  Устойчивая чужая нагрузка повтором не снимается, второй отказ красный, как
  и задумано. Под нагрузкой падают и тесты экспорта: бюджет statement режет
  экспорт, поэтому в `api-load` идёт весь файл.
- **Логика повтора.** Тот же шаг на синтетическом файле под
  `bash --noprofile --norc -eo pipefail`: зелёный — exit 0 без повтора;
  разовый отказ — `::warning::`, повторён только упавший тест, exit 0;
  постоянный отказ — exit 1.
- **Шаги `fresh-audit` локально.** `supply_pins.py` PASS, 40 пакетов;
  `npm audit` exit 1, 7 advisories: high — undici, systeminformation;
  moderate — seroval, fast-uri; low — deepmerge, shadcn, @shadcn/registry.
  `npm sbom` exit 0, `pip-audit` 2.10.1 — уязвимостей нет. `supply_check` —
  FAIL. Контроль с сохранённым `npm-audit.json` снимка —
  `PASS web=522 api=40 license-policy=PASS`: FAIL даёт только advisories.
- **Шаги job раньше в срезе.** `uv sync` OK, `npm ci` — 478 пакетов за
  36 с, `npm run build` PASS за 50 с. 16 корневых файлов: 201 passed,
  1 skipped, 1 failed — `test_lf_endings[env/NORTHWIND_LICENSE.md]`, CRLF
  worktree агента, не продукт.

### На main (оркестратор, 2026-11-01)

Срез перенесён cherry-pick'ом поверх доработки S14a3b (`991b23d`), CRLF
worktree снят `lf_normalize.py`. Агент остановлен до этих пунктов, их сделал
оркестратор.

- **Ratchet после S14a3b.** `revisions export-all` ошибок mypy не добавил:
  `PASS ... 202 errors in 51 pairs, baseline 202`.
- **RED на `90774ea`.** `git archive` базы во временный каталог плюс три
  новых тестовых файла: 45 failed, 10 errors, 5 passed. Прошли самопроверка
  разбора `run:` (`test_run_blocks_reads_inline_literal_and_folded_commands`),
  правила, которые база уже выполняла (`test_no_workflow_runs_the_root_tests_directory_whole`,
  `test_every_action_is_pinned_by_commit`, `test_tool_pins_are_the_same_in_every_workflow`),
  и `test_a_missing_baseline_is_an_error`: без `tools/mypy_ratchet.py` запуск
  тоже даёт ненулевой exit.
- **Lint-команды job на Windows.** `ruff format --check .` (219 файлов) и
  `ruff check .` чисто (ruff 0.15.22), `tools/api_index.py --check docs/API.md`
  — `OK: 51 endpoints, 21 error classes`, `uv sync --directory api --locked`
  OK.
- **Job `root-tests` на Windows.** 19 файлов из `ci.yml` одним прогоном —
  264 passed, 1 skipped за 11,6 с (после двух тестов из мутаций ниже).
- **Web.** `tools/web_gate.py static` (Prettier и `api:check`) и
  `tools/web_gate.py build` — rc 0: в чистом LF-дереве Prettier зелёный.
- **`ci_local.py --list`** (push main): runner — Linux-контейнер (в CI есть
  services), 10 job — `ci/lint`, `ci/api-tests`, `ci/api-load`,
  `ci/root-tests`, `ci/web-e2e`, `delivery/artifacts`,
  `deploy-check/examples`, `secret-scan/scan`, `supply-snapshot/verify`,
  `supply-snapshot/fresh-audit`; 58 шагов run, 0 непокрытых.
  `fresh-audit` больше не SKIPJOB.
- Throwaway-кластер агента остановлен и удалён; настоящий pgpass и
  dev-кластер (порт 5432) срез не трогал.

### Первые полные прогоны `--runner linux` (2026-11-07)

Оба стартовали сразу, без «host busy».

- **`77c9da2`: FAIL, 54 шага прошли, 4 упали.** `root-tests` — новый
  `tests/test_s13_mfirst_ab.py` не был в списке job. `api-tests` и `api-load`
  — 164 теста: хелперы пароля northwind в `test_targets_s2c2.py` и
  `test_admin_connections_s2c3.py` без `PGPASSFILE` читали только
  `%APPDATA%\postgresql\pgpass.conf`, а `tools/ci/pg_service.py` на Linux
  пишет `~/.pgpass`. `web-e2e` — контейнер не разрешил имя
  `cdn.playwright.dev` (ENOTFOUND), Chromium не скачался; сам Mac это имя
  разрешает. Исправлено в `608c7c9`: путь по умолчанию — как у libpq для
  платформы.
- **`608c7c9`: 9 job из 10 — ok, `web-e2e` — 325 passed, 3 failed.** Локальный
  `ci_local.py` потерял ssh к Mac (на нём не осталось свободной памяти) и
  записал INCOMPLETE «lost» без штампа; прогон на Mac дошёл до конца, итог
  прочитан из его `state/summary.tsv`. Упали:
  - два теста `report-performance.spec.ts` (M-FIRST ×100k и ×1M) — проверка
    платформы `win32`/`darwin`. Пороги M-FIRST заданы только для машин §6:
    теперь обычный прогон вне Windows и iMac эти серии пропускает, а
    evidence-прогон там по-прежнему падает на проверке платформы;
  - `authoring.spec.ts` «editor narrow» — после `scrollIntoViewIfNeeded`
    вкладка `links` видна на 99,3 % (шрифты Linux): доля пикселя, обрезанная
    полосой вкладок, не считалась скрытой. Тест теперь прокручивает вкладку
    в центр полосы; на Windows — 1 passed.

## Мутации

По одной в рабочем дереве main, файл восстанавливается из байтов, хэши
сверяются в конце (`.myflow/orchestrator/s14b2_mutate.py`). Проверка — три
корневых файла среза; для строк gate — сама команда gate. Первый проход: 29
мутаций, выжили P4 и W7, 1041 с. Добавлены тесты, повтор P4, W7 и новых W10,
W11 — все убиты, 69 с.

| Id | Мутация | Убита |
|---|---|---|
| M1 | рост на 1 допускается | шесть тестов роста `test_mypy_ratchet.py` |
| M2 | равные счётчики — «уменьшились» | `test_equal_counts_pass`, два теста `--update` |
| M3 | пути Windows без нормализации | `test_windows_paths_are_the_same_pairs` |
| M4 | notes считаются ошибками | `test_notes_do_not_count` |
| M5 | рост даёт exit 0 | шесть тестов роста |
| M6 | `--update` поднимает baseline | `test_update_never_raises_a_count` |
| M7 | exit code mypy не сверяется с выводом | `test_an_exit_code_that_contradicts_the_output_is_an_error` |
| M8 | baseline принимает счётчик 0 | `test_a_bad_baseline_is_an_error` |
| M9 | mypy для win32 | `test_mypy_runs_pinned_in_the_locked_api_environment` |
| M10 | exit 2 mypy принимается | `test_a_mypy_crash_is_an_error` |
| P1 | `trust` для TCP остаётся | `test_hba_is_scram_for_every_role_database_and_address`, `test_secure_script_sets_the_password_from_the_environment` |
| P2 | нет ожидания SCRAM после reload | `test_main_switches_to_scram_before_the_roles_and_never_prints_a_password` |
| P3 | пароль в argv psql | `test_the_password_reaches_psql_only_in_its_environment` |
| P4 | клиент новее сервера принимается | выжила; добавлен случай psql 17 при сервере 16 — убита `test_a_client_of_another_major_stops_before_the_service` |
| P5 | ошибка пишет statement в лог | `test_secure_script_sets_the_password_from_the_environment` |
| P6 | `trust` после reload не проверяется | `test_require_scram_fails_when_trust_stays_or_the_password_fails` |
| P7 | major проверяется после pgpass | `test_main_switches_to_scram_before_the_roles_and_never_prints_a_password` |
| W1 | корневой тест-сирота | `test_every_root_test_file_runs_in_exactly_one_workflow` |
| W2 | один файл в двух workflow | то же |
| W3 | `root-tests` на windows-latest | `test_ci_has_the_five_jobs_on_ubuntu_2404`, `test_every_job_runs_on_ubuntu_with_its_own_timeout` |
| W4 | checkout по тегу, не по SHA | `test_every_action_is_pinned_by_commit` |
| W5 | `api-tests` гоняет и нагрузку | два теста `api-tests`/`api-load` |
| W6 | повтор всего файла вместо `--lf` | `test_api_load_runs_those_files_and_retries_only_the_failed_ones` |
| W7 | второй `runs-on: windows-latest` перед настоящим | выжила: текстовые проверки находят первый ключ, YAML берёт последний, GitHub отвергает файл; добавлен `test_no_workflow_repeats_a_job_or_a_job_key` — убита |
| W8 | `api-tests` отбирает тесты через `-k` | `test_api_tests_run_the_api_suite_but_the_load_tests` |
| W9 | второй повтор `api-load` | `test_api_load_runs_those_files_and_retries_only_the_failed_ones` |
| W10 | `fresh-audit` на windows-latest | `test_every_job_runs_on_ubuntu_with_its_own_timeout`, `test_fresh_audit_runs_on_linux_with_the_same_commands` |
| W11 | job без `runs-on` | `test_every_job_runs_on_ubuntu_with_its_own_timeout` |
| G1 | нарушение ruff в `tools/` | `ruff check .` exit 1 |
| G2 | новая ошибка mypy в `strict_json.py` | `tools/mypy_ratchet.py` exit 1 |
| G3 | счётчик baseline меньше факта | `tools/mypy_ratchet.py` exit 1 |

## Прогоны для оркестратора

`--event pull_request` на ветке не из main. Порядок и риск первого прогона:

1. `ci/lint` — `uv sync --locked` с uv 0.8.23, загрузка mypy 2.4.1;
   на Linux нет win32-пакетов tzdata и colorama, src их не импортирует.
2. `ci/root-tests` — допущения Linux в тестах s0b и s13.
3. `supply-snapshot/fresh-audit` — FAIL, пока не обновлены npm-пакеты
   (12 advisories на 2026-11-01, «Открыто»).
4. `ci/api-tests` — `postgresql-client-16` из noble в buildpack-deps,
   health и порт service, загрузка Northwind, время на 3 CPU и память VM,
   assert времени.
5. `ci/api-load` — пороги S13 в VM; один повтор на месте.
6. `ci/web-e2e` — `playwright install --with-deps` через sudo, Xvfb,
   память headful, старт fixture 180 с, шрифты Linux.
7. Полный `--runner linux --max-minutes 240` ради штампа.

## Открыто

- `fresh-audit` красный: к 2026-11-01 npm advisories уже 12. Решение
  владельца 2026-11-01 — `npm audit fix` без смены major, убрать
  devDependency `shadcn`, minimatch для `@redocly` через `overrides`.
  Сделано 2026-11-06 ([s12-supply.md](s12-supply.md), «Обновление
  2026-11-06»): advisories npm 0, override не понадобился; локально шаги
  `fresh-audit` зелёные, прогон в контейнере — с полным `ci_local.py`.
- `docs/ADR-001-platform.md` называет CI-матрицу 16/17/18; `ci.yml` гоняет
  16, матрица 17/18 остаётся локальной (S13). Строку ADR правит оркестратор
  под код (решение владельца 2026-11-01: расхождения документов — под код).
- Режим web-root и `git diff --check` в CI не входят.
- `ci_local.py` не смотрит на фильтры `paths:`: `supply-snapshot` и
  `deploy-check` идут в каждом полном прогоне.
- Полные прогоны `ci_local.py --runner linux` по job и целиком — после
  npm-обновления.
