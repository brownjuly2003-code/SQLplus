# S14b2 — CI для полного локального прогона, mypy ratchet, аудит на Linux

Срез 2026-10-29 поверх `90774ea`, без MyFlow. Контракт — `plan.md` S14b
(DoD: полный `ci_local.py --runner linux` PASS) и бриф оркестратора
`s14b2-ci-brief.md`. Бюджета на GitHub Actions нет (решение владельца
2026-10-28): workflow выполняет `ci_local.py` в свежем контейнере ubuntu 24.04
на iMac, тот же файл пойдёт на GitHub, когда Actions будет доступен.

Состояние: WIP-коммит, сессия оркестратора закрылась до конца среза.
Сделанное и проверенное — ниже, недоделанное — в «Осталось».

- [x] `.github/workflows/ci.yml` — пять job на `ubuntu-24.04`, у каждого свой
  `timeout-minutes`: `lint`, `api-tests`, `api-load`, `root-tests`, `web-e2e`.
- [x] `tools/ci/pg_service.py` — пароль, SCRAM, роли, `assist` и Northwind
  для service `postgres:16`; `tools/ci/web_e2e.sh` — подготовка harness для
  Playwright под Xvfb.
- [x] mypy ratchet: `tools/mypy_ratchet.py`, `tools/mypy_baseline.json`.
- [x] `fresh-audit` в `supply-snapshot.yml` — с `windows-latest` на
  `ubuntu-24.04`, шаги на bash.
- [x] Корневые тесты: `tests/test_mypy_ratchet.py` (34),
  `tests/test_ci_pg_service.py` (10), `tests/test_ci_workflows.py` (16).
- [x] Docs: `docs/LICENSES.md` (где идёт `fresh-audit`), `docs/V2_GAPS.md`
  (строка CI).
- [ ] RED на `90774ea`, таблица мутаций, lint-команды job на Windows,
  `ci_local.py --list` — раздел «Осталось».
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

## Осталось

- RED на `90774ea`: три новых тестовых файла на базе без файлов среза.
- Мутации: ratchet (сравнение, новые пары, notes, нормализация путей, exit
  code, `--update` вверх), `pg_service.py` (строка trust, пропуск проверки
  SCRAM, пароль в argv, проверка major после pgpass), workflow (сирота
  `tests/test_zz.py`, файл дважды, `windows-latest`, action без SHA,
  `--ignore` без `api-load`), gate (нарушение ruff, новая ошибка mypy,
  сжатый счётчик).
- Lint-команды job на Windows: `ruff format --check .`, `ruff check .`,
  `tools/api_index.py --check docs/API.md`, `uv sync --directory api --locked`;
  19 корневых файлов одним прогоном.
- `ci_local.py --repo <worktree> --list --event pull_request`: id job и что
  `fresh-audit` больше не SKIPJOB.
- Throwaway-кластер остановлен и удалён; настоящий pgpass и dev-кластер
  (порт 5432) срез не трогал.

## Прогоны для оркестратора

`--event pull_request` на ветке не из main. Порядок и риск первого прогона:

1. `ci/lint` — `uv sync --locked` с uv 0.8.23, загрузка mypy 2.4.1;
   на Linux нет win32-пакетов tzdata и colorama, src их не импортирует.
2. `ci/root-tests` — допущения Linux в тестах s0b и s13.
3. `supply-snapshot/fresh-audit` — ожидаемый FAIL на 7 npm advisories.
4. `ci/api-tests` — `postgresql-client-16` из noble в buildpack-deps,
   health и порт service, загрузка Northwind, время на 3 CPU и память VM,
   assert времени.
5. `ci/api-load` — пороги S13 в VM; один повтор на месте.
6. `ci/web-e2e` — `playwright install --with-deps` через sudo, Xvfb,
   память headful, старт fixture 180 с, шрифты Linux.
7. Полный `--runner linux --max-minutes 240` ради штампа.

## Открыто

- `fresh-audit` красный, пока не обновлены 7 пакетов. Обновление меняет
  lock, снимок `s12-supply`, notices и проверку политики — решение владельца
  или оркестратора, не этого среза.
- Счётчик mypy у `api/src/sqlplus/cli.py` (attr-defined 2) после интеграции
  среза S14a3b может сдвинуться: рост — FAIL ratchet.
- Новые корневые тесты параллельных срезов надо внести в `root-tests` или в
  свой workflow: иначе красный `tests/test_ci_workflows.py`.
- `docs/ADR-001-platform.md` называет CI-матрицу 16/17/18; `ci.yml` гоняет
  16, матрица 17/18 остаётся локальной (S13). Строка ADR не менялась.
- Режим web-root и `git diff --check` в CI не входят.
- Prettier и `api:check` красные в worktree агентов из-за CRLF; в чистом
  checkout CI — LF.
