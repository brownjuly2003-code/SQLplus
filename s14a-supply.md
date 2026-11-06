# S14a3c — notices поставки, provenance artifacts и wheel

Срез 2026-10-28 поверх `6a8e14d`, без MyFlow. Третья часть S14a3 (упаковка):
остаток S12-SUPPLY-01 из `docs/SECURITY.md` — provenance artifacts поставки —
и пункт «Notices поставки» из `docs/LICENSES.md`. До среза в поставке не было
файла notices, текст OFL шрифта Golos Text в `web/dist` не попадал, sdist нёс
весь `api/tests`, а `alembic -c api/alembic.ini` после non-editable install
брал миграции из `api/src` рядом с ini, а не из установленного пакета.

- [x] `tools/notices.py` (stdlib): `web` — пакеты, чьи код, стили или файлы
  production-сборка кладёт в `web/dist`, по инвентарю сборки
  (`web/scripts/bundle-inventory.mjs`); `api` — runtime closure
  `api/uv.lock` без dev group, тексты из dist-info установки; `--check` —
  drift; `locks` — сверка обоих файлов с lock-файлами без сборки.
- [x] `web/public/THIRD-PARTY-NOTICES.txt` — 77 пакетов, в корне `web/dist`,
  `sqlplus serve` отдаёт `/THIRD-PARTY-NOTICES.txt`;
  `api/THIRD-PARTY-NOTICES.txt` — 28 пакетов, в `.dist-info/licenses/` wheel
  и в корне sdist.
- [x] Текст OFL-1.1 рядом со шрифтом: plugin `sqlplus:font-licence` в
  `web/vite.config.ts` кладёт LICENSE пакета `@fontsource-variable/golos-text`
  в `assets/golos-text-OFL-<hash>.txt`.
- [x] `tools/provenance.py record|verify` — манифест release build;
  «release blocked» = exit 1.
- [x] Wheel и sdist: в `api/pyproject.toml` — `license-files`, `only-include`
  у sdist, `hatchling==1.33.0`; в `api/alembic.ini` нет `prepend_sys_path`;
  `tests/test_s14a_wheel.py`.
- [x] Повторяемость измерена: две сборки одного commit дают те же wheel, sdist
  и `web/dist`; `.gitattributes` — `eol=lf` у файлов, которые архивы копируют
  байт в байт.
- [x] `.github/workflows/delivery.yml`, job `artifacts`: две сборки,
  provenance record и verify, notices `--check`, тесты среза;
  `ci_local.py --list` его показывает.
- [x] Docs: `docs/LICENSES.md` («Notices поставки», «Не закрыто»),
  `docs/SECURITY.md` (S12-SUPPLY-01, §9), `api/README.md` («Build»),
  `web/README.md`.
- [ ] Прогон job `delivery/artifacts` в ubuntu-контейнере — у оркестратора.
- [x] Доработка по ревью Codex 2026-10-28 (1 high, 2 medium) — 2026-11-06:
  reviewed-тексты upstream у пакетов без файла лицензии, генератор падает
  без текста; `api --check` вычисляет marker; `provenance.py verify`
  проверяет toolchain манифеста и второй сборки; build-зависимости hatchling
  закреплены с хешами; правило release build.

## Решение

- Notices — отдельный инструмент, не расширение `supply_check.py`. Тот —
  офлайн-проверка сохранённого снимка: читает snapshot и locks, не выводит
  входных значений, его контракт держит 91 CLI-тест. Notices — генератор с
  другими входами (инвентарь production-сборки, тексты лицензий установленных
  пакетов) и другим циклом: переписать файл после смены lock, `--check` после
  сборки. Общие у них только версия и лицензия: `notices.py` берёт их из того
  же снимка (`web.cdx.json`, `python-licenses.json`) и записей `reviewed`
  политики, поэтому в notices та лицензия, что прошла политику.
- Состав web — по сборке, а не по дереву зависимостей. Vite/rolldown даёт
  `renderedLength` каждого модуля чанка: 0 — вырезан tree-shaking, у CSS —
  стили извлечены в `.css`, такой модуль считается. Модули `\0vite/…` и
  `\0rolldown/runtime.js` с длиной больше 0 — код vite и rolldown в bundle;
  `@import 'tailwindcss'` собственного CSS — preflight и utilities
  tailwindcss. Asset — по `originalFileNames`; `src/assets/ag-grid-quartz.woff2`
  — файл ag-grid-community. Модуль без известного источника — FAIL, а не
  пропуск. Итог — 77 пакетов: MIT 70, Apache-2.0 2, 0BSD 2, ISC, BSD-3-Clause
  и OFL-1.1. По флагам `dev` npm lock runtime-пакетов 122: часть их до bundle
  не доходит, а vite, rolldown и tailwindcss из dev-зависимостей доходят.
- Инвентарь пишет `web/scripts/bundle-inventory.mjs`: та же сборка с
  `vite.config.ts` и ещё одним plugin, который в `writeBundle` только читает
  bundle. Её вывод равен `npm run build` байт в байт (27 из 27 файлов).
  Отдельный скрипт, а не plugin в конфиге: обычная сборка ничего лишнего не
  пишет.
- Тексты: файлы `LICENSE*`, `LICENCE*`, `COPYING*`, `NOTICE*` в корне
  npm-пакета; у Python — `License-File` из METADATA, без них — файлы с такими
  именами в dist-info. Текст приводится к LF, пробелы в конце строк убраны:
  это разметка, а не текст, и без них файлы проходят обязательный шаг гейта
  `git diff --check`. Пакет без файла лицензии сначала оставался в списке со
  строкой «The package ships no licence file» (react-remove-scroll-bar 2.3.8 и
  pglast 8.4); с доработки по ревью у него reviewed-текст upstream, без
  текста notices не пишутся — «Доработка по ревью» ниже. Копии одной версии
  (tslib 2.3.0 под echarts и zrender) — одна секция.
- Где лежат. Web — `web/public/`: Vite копирует его в корень `dist`,
  `web_shell.py` отдаёт `.txt` с профилем shell и `no-store`. OFL-1.1 требует
  copyright и лицензию с каждой копией шрифта, поэтому LICENSE пакета —
  asset рядом с woff2 в `assets/`, с hash в имени, как всё под `assets/`
  (там `immutable`). `src/assets/LICENSE.ag-grid.txt` в `dist` не копируется:
  MIT ag-grid-community с его файлом лицензии уже в notices. API —
  `license-files` в `[project]` (PEP 639): hatchling кладёт файл в
  `.dist-info/licenses/` wheel и в корень sdist. `uv.lock` от этого не
  изменился: `uv lock --check --offline` — exit 0, SHA-256 прежний, снимок и
  политика не трогаются — новых пакетов нет.
- Пакет с marker, который здесь не ставится (tzdata — только
  `sys_platform == 'win32'`), остаётся в notices с текстом, записанным там,
  где он установлен; `--check` на другой платформе этот текст не сверяет и
  называет пакет `kept=`. Пакет без marker обязан быть установлен.
- `notices.py locks` не требует ни сборки, ни установки: строка `Lock:`
  равна SHA-256 текущего lock, каждый пакет списка есть в lock в той же
  версии. Его вызывает корневой `tests/test_notices.py`, поэтому смена lock
  без перегенерации роняет корневой набор сразу; тексты сверяет job
  `delivery`. Там же тест держит правило OFL: у пакета OFL-1.1 среди файлов
  `web/dist` — текст лицензии в том же каталоге, что его woff2.
- Provenance. `record` пишет манифест: commit и чистота дерева; Python, uv,
  Node, npm, build backend из `WHEEL` и платформа; SHA-256 `api/uv.lock`,
  `web/package-lock.json`, wheel, sdist и каждого файла `web/dist`. Release
  blocked — exit 1 без манифеста: грязное дерево (изменённый, staged или
  неотслеживаемый не-ignored файл), Python вне `requires-python`, Node вне
  `engines`, в каталоге не ровно один wheel и один sdist, в `web/dist` нет
  `index.html`. `verify` пересчитывает всё по другой сборке и падает на
  манифесте грязного дерева, другом commit, грязном дереве сейчас, другом lock
  и любом отсутствующем, лишнем или другом файле. `--allow-dirty` пишет
  манифест с `clean: false` для пробы — он никогда не проходит `verify`. Точные
  версии uv и npm записаны для разбора расхождений, блокирует только контракт.
- Release build — job `artifacts` на чистом checkout: две сборки,
  `record` по первой, `verify` по второй, манифест — artifact
  `delivery-provenance`. Красный job = release blocked. `ci_local.py`
  выполняет job без истории: `git init` и commit `ci_local` скопированного
  дерева. Дерево там чистое, повторяемость и notices проверяются, но commit в
  манифесте такого прогона синтетический; манифест с настоящим commit даёт
  только job на свежем clone.
- Повторяемость (Windows): две сборки рабочего дерева дали те же wheel, sdist
  и 27 файлов `web/dist`. hatchling пишет фиксированные timestamps и права,
  rolldown — hash содержимого в именах. Байты зависят от line endings
  checkout: CRLF в `script.py.mako`, `api/pyproject.toml` и корневом
  `.gitignore` (hatchling кладёт его в sdist всегда, `ignore-vcs` не помогает)
  меняли wheel и sdist, CRLF в `web/index.html` — `dist/index.html` (800 байт
  против 786). `.gitattributes` закрепляет `eol=lf` у них и у файлов notices;
  после этого сборка из LF-копии дерева (как checkout на Linux) совпала со
  сборкой рабочего дерева Windows, а тест держит `eol=lf` у всего, что архивы
  копируют, и LF рабочей копии. Копия, выписанная в CRLF до правила, так и
  остаётся CRLF: `git status` её не видит, `git checkout --` неизменённый
  файл не переписывает (проверено на пробном repo), архивы берут её байты.
  Так было в worktree этого среза (`core.autocrlf=true` из системного
  gitconfig), помогли удаление и `git checkout --`; в основном дереве эти
  файлы уже LF. `hatchling==1.33.0` закреплён в `[build-system]`: backend
  пишет архивы, другая версия может их изменить.
- Wheel до среза уже нёс `env.py`, `script.py.mako` и все три revision, но не
  notices. Sdist нёс 158 файлов, весь `api/tests`; теперь
  `only-include = ["src/sqlplus", "uv.lock"]`, hatchling добавляет
  `pyproject.toml`, `PKG-INFO`, notices и корневой `.gitignore` — файл без
  секретов, точный состав держит тест. В обоих архивах теперь по 67 файлов:
  те же 62 файла пакета и по 5 служебных — у wheel `.dist-info` с notices, у
  sdist `pyproject.toml`, `PKG-INFO`, `uv.lock`, notices и `.gitignore`.
- `prepend_sys_path = %(here)s/src` в `api/alembic.ini` прятал сломанный
  wheel: alembic брал миграции из `api/src` и при non-editable install.
  Удалён: `script_location = sqlplus:alembic` всегда разрешается в
  установленный пакет — editable в `api/.venv`, wheel после
  `uv sync --frozen --no-dev --no-editable`. Тест ставит проект так в
  отдельное окружение и ждёт от `alembic -c api/alembic.ini heads -v` один
  head с путём внутри этого окружения.
- Проверка архивов — корневой тест, а не только шаг workflow: она идёт в
  каждом корневом прогоне, где есть uv и git, и в job `delivery`. Тест не
  импортирует `sqlplus`, только собирает и ставит.
- Workflow `delivery.yml` — по образцу `supply-snapshot.yml` и
  `secret-scan.yml`: ubuntu-latest, те же pinned SHA действий,
  `concurrency` с `cancel-in-progress`, `paths-ignore: ['**.md']`,
  `timeout-minutes: 30`; `pull_request`, `push` в main, `workflow_dispatch`.
  Шаги: `npm ci`, `npm run build`, `uv build`, `provenance record`; вторая
  сборка (`bundle-inventory.mjs`, `uv build` в другие каталоги) и
  `provenance verify` — повторяемость на Linux; `notices web --check` по
  инвентарю второй сборки, `notices api --check` по `uv sync --no-dev
  --no-editable` в отдельное окружение; тесты среза.

### Доработка по ревью (2026-11-06)

Ревью Codex по `5317a00` и `764c015` — 1 high, 2 medium; задача —
`.myflow/orchestrator/s14a3c-followup.md`. Сделано в основном дереве, без
агентов.

- (high) Текст лицензии, которого пакет не несёт, — reviewed-текст upstream:
  `docs/security/s12-licenses/notice-texts.json` (экосистема, имя, точная
  версия, заголовок, URL источника на commit, SHA-256, причина) и файлы в
  `texts/` рядом. SHA-256 считается по байтам, поэтому у `texts/**` в
  `.gitattributes` — `eol=lf`. Генератор сверяет SHA-256, добавляет текст в
  секцию пакета со строкой `Source:` и падает, если у пакета нет ни своего
  файла, ни reviewed-текста; запись для пакета, которого нет в notices её
  экосистемы, — тоже ошибка, как неиспользуемая запись политики. `locks`
  проверяет то же без сборки: SHA-256 и что пакет записи есть в списке.
  - react-remove-scroll-bar 2.3.8: в tarball файла лицензии нет, gitHead
    публикации `b3b1287` на GitHub нет, теги кончаются v2.3.7. MIT LICENSE
    upstream добавил позже, коммитом `7301c16` (2025-05-21); он и взят, файл
    целиком.
  - pglast 8.4: в репозитории тега v8.4 (commit `d8d9aa9`) нет LICENSE и
    COPYING; лицензия и copyright — строки 1–6 README.rst (выдержка). Текст
    GPL-3.0 — канонический COPYING из gnulib (`doc/COPYINGv3`, SHA-256
    `3972dc97…`); gnu.org 2026-11-06 отсюда не отвечал. В `pglast/parser`
    собран libpg_query (submodule `6ced8d4` тега): его LICENSE
    (BSD-3-Clause), COPYRIGHT парсера PostgreSQL и заголовки protobuf-c и
    xxHash (BSD-2-Clause, выдержки комментариев) — тоже в notices. Все семь
    файлов скачаны заново по закреплённым URL и совпали с собранными
    1 ноября. Политика прежняя: GPL допустим при установке владельцем
    (`docs/LICENSES.md`), сам текст передачу третьим лицам не разрешает.
- Найдено при перегенерации: в `web/node_modules` основного дерева стояли
  vite 8.3.0 при 8.3.5 в lock и shadcn 4.21.0 при 4.22.1. Генератор брал
  версию из lock, а текст — из `node_modules`, и секция vite получила
  LICENSE.md другой версии без всякого FAIL. Теперь `package.json` пакета в
  `node_modules` обязан нести версию lock, как dist-info у API. `npm ci`
  вернул дерево к lock; после него notices web изменились только в секции
  react-remove-scroll-bar.
- (medium) Marker. `api --check` вычисляет marker PEP 508 для Python,
  который его запускает. Пакет может отсутствовать, только если все его
  marker здесь ложны; истинный marker без установленного пакета — FAIL.
  Вычислитель — stdlib, как весь инструмент: переменная против строки через
  `==` и `!=`, у `python_version` и `python_full_version` ещё `<`, `<=`, `>`,
  `>=`; `and`, `or`, скобки. Больше `uv.lock` не пишет; иное — ошибка, а не
  догадка. Job `delivery` запускает `notices.py api` питоном установки
  (`$RUNNER_TEMP/runtime/bin/python`), чтобы marker считались для неё. В
  fixture пакет «только где-то ещё» теперь с marker
  `sys_platform == 'emscripten'`: прежний `win32` на Windows истинен.
- (medium) Provenance. Контракт toolchain: Python — `requires-python`, Node —
  `engines.node`, build backend — пин `==` в `[build-system] requires`
  (`Generator: hatchling 1.33.0` в `WHEEL`). `record` проверяет по нему
  текущий toolchain, теперь и backend. `verify` требует в манифесте раздел
  `toolchain` ровно с шестью полями, версии Python и Node вида `N.N.N` и
  внутри контракта, а у второй сборки — тот же контракт: Python, Node, npm и
  uv этой машины, backend её wheel. uv и npm записываются, но не
  сравниваются: контракт их не закрепляет.
- Release build — правило. Выпуск собирается в отдельном чистом clone тега:
  в контейнере ubuntu 24.04 или с полной `.git`. До сборки HEAD сверяется с
  commit тега (`git rev-parse HEAD` против `git rev-parse <тег>^{commit}`),
  затем шаги job `artifacts` из `delivery.yml`; манифест `provenance.py
  record` хранится вместе с artifacts выпуска. Прогон `ci_local.py` копирует
  байты рабочего дерева и коммитит их заново: его `clean: true` и commit
  относятся к синтетическому repo, это проверка среза, а не provenance
  выпуска. Ссылка — `docs/DEPLOY.md` §2.2.
- Build-зависимости. `uv build` 0.8.23 принимает `--build-constraints` с
  `--require-hashes`: `api/build-constraints.txt` закрепляет hatchling 1.33.0
  и всё, что он тянет (packaging, pathspec, pluggy, tomlkit,
  trove-classifiers), с SHA-256 PyPI; с ним идут оба `uv build` job
  `artifacts` и сборка `tests/test_s14a_wheel.py`. Неверный hash и пакет без
  пина останавливают сборку; wheel и sdist с constraints байт в байт равны
  прежним. Корневой тест держит пин hatchling равным `[build-system]`, hash у
  каждого пина и флаги в обоих `uv build`. `uv sync` установки (DEPLOY) такого
  флага не имеет — «Открыто».
- psycopg-binary: wheel SQLplus его не включает, владелец ставит его из PyPI;
  notices его native-библиотек не нужны, пока поставка не включает venv,
  образ или набор сторонних wheels (фраза в `docs/LICENSES.md`). tzdata —
  заявленный предел: его текст сверяется только на Windows. Подпись
  манифеста — вне v1, строка в `docs/V2_GAPS.md`.

## Мутации

По одной, файл каждый раз восстановлен, прогон названного теста на Windows
(`.tmp/mutate.py`, `-k` по тесту):

| мутация | её убивает |
|---|---|
| вырезанный модуль (длина 0) попадает в notices | `test_web_lists_what_the_bundle_renders_styles_or_copies` |
| извлечённый CSS не считается | тот же |
| `@import` собственного CSS не читается | тот же |
| `@import` в комментарии CSS считается | тот же |
| helpers vite и rolldown (`\0…`) не считаются | тот же |
| vendored woff2 не приписан ag-grid-community | тот же |
| CR и CRLF текста лицензии остаются | тот же |
| пробелы в конце строк текста остаются | тот же |
| модуль без известного источника пропускается | `test_web_refuses_a_module_it_cannot_attribute` |
| extras зависимостей не раскрываются | `test_api_lists_the_runtime_closure_with_markers_and_without_dev` |
| dev group входит в closure | тот же |
| текст сохраняется и у пакета без marker | `test_api_keeps_only_the_text_of_a_package_its_marker_excludes` |
| установленная версия не сравнивается с lock | `test_api_check_fails_on_another_version_or_text` |
| строка `Lock:` не сверяется с SHA-256 lock | `test_locks_fail_when_a_lock_or_a_package_line_drifts` |
| строки списка не сверяются с lock | тот же |
| plugin `sqlplus:font-licence` убран | `notices web --check` по сборке; после перегенерации — `test_an_ofl_font_ships_with_its_licence_text_next_to_it` |
| манифест грязного дерева записывается | `test_a_dirty_tree_blocks_the_release` |
| неотслеживаемые файлы не считаются | тот же, `untracked` |
| манифест грязного дерева проходит `verify` | тот же |
| Node вне `engines` проходит | `test_a_toolchain_outside_the_contract_blocks_the_release` |
| Python вне `requires-python` проходит | тот же |
| два wheel в каталоге проходят | `test_an_incomplete_artifact_set_blocks_the_release`, `second wheel` |
| лишний файл `web/dist` не замечается | `test_verify_blocks_any_other_build`, `web extra` |
| commit не сравнивается | тот же, `commit` |
| нет `license-files` | `test_the_wheel_holds_the_package_its_migrations_and_the_notices` |
| sdist без `only-include` | `test_the_sdist_holds_only_what_the_wheel_is_built_from` |
| wheel без `*.mako` | `test_the_wheel_holds_the_package_its_migrations_and_the_notices` |
| `prepend_sys_path` возвращён | `test_a_non_editable_install_finds_the_migrations_through_alembic_ini` |
| `*.mako`, `/web/index.html` или `/api/pyproject.toml` без `eol=lf` | `test_every_file_the_archives_copy_is_lf_in_every_checkout` |
| CRLF-копия `web/index.html` в рабочем дереве (до правки теста проходила) | тот же, `w/crlf` |

Доработка по ревью (2026-11-06) — 24 мутации, все убиты
(`.tmp/s14a3c_dl/mutate.py`, pytest `-x`; в таблице — первый упавший тест):

| мутация | её убивает |
|---|---|
| reviewed-текст не добавляется в секцию | `test_web_lists_what_the_bundle_renders_styles_or_copies` |
| пакет без файла и без reviewed-текста проходит | `test_a_package_without_a_licence_file_needs_a_reviewed_text` |
| неиспользуемая запись проходит генератор | `test_a_reviewed_text_must_match_its_digest_and_be_used`, `unused` |
| SHA-256 reviewed-текста не сверяется | тот же, `edited` |
| путь с `..` за пределы `texts/` проходит | тот же, `outside` |
| экосистема записи не учитывается | `test_web_lists_what_the_bundle_renders_styles_or_copies` |
| `locks` пропускает неиспользуемую запись | `test_a_reviewed_text_must_match_its_digest_and_be_used`, `unused` |
| версия в `node_modules` не сравнивается с lock | `test_web_check_fails_when_a_text_or_a_lock_version_drifts` |
| marker отсутствующего пакета не вычисляется | `test_api_keeps_only_the_text_of_a_package_its_marker_excludes` |
| `and` вычисляется как `or` | `test_a_marker_is_evaluated_for_the_checked_environment` |
| `!=` вычисляется как `==` | тот же |
| версии сравниваются как строки | тот же |
| `<` у переменной не-версии проходит | `test_a_marker_it_cannot_evaluate_is_an_error` |
| хвост marker после выражения игнорируется | тот же |
| `verify` не проверяет toolchain манифеста | `test_verify_blocks_a_manifest_toolchain_outside_the_contract` |
| `verify` не проверяет toolchain второй сборки | `test_verify_blocks_a_second_build_outside_the_contract` |
| манифест без раздела `toolchain` проходит | `test_verify_blocks_a_manifest_toolchain_outside_the_contract`, `no toolchain` |
| состав полей toolchain не проверяется | тот же |
| формат версий Python и Node не проверяется | тот же, `malformed` |
| build backend не сверяется | `test_a_build_backend_other_than_the_pinned_one_blocks_the_release` |
| пин `[build-system]` не читается (контракт пуст) | тот же |
| второй `uv build` в `delivery.yml` без constraints | `test_the_build_dependencies_are_pinned_with_hashes` |
| hatchling в constraints не равен `[build-system]` | тот же |
| пин без hash в constraints | тот же |

## Прогоны

Windows 11, Python 3.13, uv 0.8.23, Node 24.21.0 и npm 11.19.0 из `.tools`;
машина нагружена соседними сессиями, длительности это показывают.

- RED на `6a8e14d`: `tests/test_s14a_wheel.py` — 3 failed за 54,5 с (sdist с
  `api/tests`, нет notices в wheel, alembic берёт `api/src/…/0003_connection_env_var.py`);
  тест `eol=lf` против `.gitattributes` из `6a8e14d` — failed на корневом
  `.gitignore`; `test_notices.py` и `test_provenance.py` без инструментов —
  23 failed.
- GREEN: `test_notices.py` — 11 passed за 16,8 с; `test_provenance.py` —
  первый прогон нашёл ошибку (обрезка stdout съедала пробел первой строки
  `git status --porcelain`, путь `pi/uv.lock`), после исправления 12 passed
  за 120,9 с; `test_s14a_wheel.py` — 3 passed за 32,3 с.
- После всех правок: `test_notices.py`, `test_provenance.py`,
  `test_s14a_wheel.py` (с тестом `eol=lf`), `test_s2a2_migration_static.py`,
  `test_specs_coverage.py` и `test_s0b_env.py::test_gitattributes_forces_lf` —
  45 passed за 140 с. Затем добавлены тест OFL и правило пробелов в конце
  строк: `test_notices.py` — 12 passed за 27 с, notices перегенерированы.
  Мутаций 32, все убиты; у выборочных (dev group, helpers,
  `prepend_sys_path`, CR) причина — assertion теста, а не падение
  инструмента. Мутация «CRLF остаётся» после правила пробелов сначала выжила:
  `rstrip` снимает и `\r` перед `\n`; её убил текст с одиночными CR в
  fixture.
- API, `uv run --directory api --frozen pytest`: `test_migrations.py` и
  `test_target_env_s12.py -k "round_trip or keeps_a_row_with_another_name"`
  без `prepend_sys_path` — 2 passed за 186 с; `test_web_shell_s14a.py` с
  реальной сборкой (notices в корне, OFL в `assets/`) — 51 passed за 23 с.
- `npm run build` (typecheck с `vite.config.ts` и сборка) — exit 0 за 340 с;
  `bundle-inventory.mjs` — 17 chunks, 9 assets, вывод равен `web/dist`
  (27/27); `notices.py web --check` — `PASS … packages=77`, `api
  --site-packages api/.venv/Lib/site-packages --check` — `PASS …
  packages=28`, `locks` — `PASS web/public/THIRD-PARTY-NOTICES.txt=77
  api/THIRD-PARTY-NOTICES.txt=28`.
- Повторяемость API (`uv build`): две сборки рабочего дерева (46 и 16 с) —
  wheel и sdist равны; сборка из LF-копии (14 с) — равна им; из копии с CRLF в
  `script.py.mako`, `pyproject.toml` и `.gitignore` (14 с) — wheel и sdist
  другие.
- Повторяемость web: две сборки (7 и 7 с) — 27/27 равны; LF-копия со своим
  `npm ci` (610 с) до правила `eol=lf` отличалась только `index.html`, после
  — 27/27 равны.
- Шаги `delivery.yml` по очереди на чистом дереве `bf669df` (Windows,
  `.tmp/delivery_local.py`): `npm run build` — 292 с; `uv build` — 99 с;
  `provenance: RECORDED bf669dfe9151 clean api=2 web=27`; сборка с
  инвентарём — 83 с; второй `uv build` — 89 с;
  `provenance: PASS bf669dfe9151 api=2 web=27`; notices web — PASS 77, api по
  окружению `uv sync --frozen --no-dev --no-editable` — PASS 28; тесты среза —
  28 passed за 199 с; после прогона дерево чистое. В манифесте: hatchling
  1.33.0, Python 3.13.7, uv 0.8.23, Node 24.21.0, npm 11.19.0, win32-AMD64.
- Затем тест `eol=lf` стал проверять и рабочую копию (`.tmp/mutate_wcopy.py`):
  с CRLF-копией `web/index.html` прежний тест — 1 passed, новый — failed,
  `web/index.html is w/crlf here`; после восстановления — 1 passed. Здесь
  `git status` показал ` M` (у файла новый размер); у копии из старого
  checkout он молчит (пробный repo). `test_s14a_wheel.py` целиком — 4 passed
  за 204 с.
- `uv lock --check --offline` — exit 0, `api/uv.lock` прежний.
- Prettier 3 (`--end-of-line auto`, CRLF рабочего дерева): `vite.config.ts` —
  чисто, `bundle-inventory.mjs` переформатирован (два переноса строк).
- `ci_local.py --repo <worktree> --list`: на push `delivery` в план не входит
  (триггер push — только main); с `--event pull_request` — `delivery/artifacts`,
  все шаги RUN, `setup-node` — проверка `node`, upload-artifact — noop.
- Доработка по ревью, 2026-11-06, та же машина. RED на `913cb35` с новыми
  тестами (`test_notices.py`, `test_provenance.py`, `test_s14a_wheel.py` без
  трёх долгих: `non_editable`, `uv_export`, `committed_notices`) — 35 failed,
  2 errors, 22 passed за 26 с. GREEN — 58 passed за 33 с. После проверки
  версии в `node_modules`: `test_notices.py` без двух долгих — 32 passed за
  21 с.
- `npm ci --no-audit --no-fund` в `web/` — 81 с, дерево по lock (до него vite
  8.3.0 и shadcn 4.21.0 при 8.3.5 и 4.22.1 в lock); процессов на
  `web/node_modules` перед этим не было. Перегенерация: `notices.py web
  --check` — PASS 77, `api --site-packages api/.venv/Lib/site-packages
  --check` питоном `api/.venv` — PASS 28, `locks` — PASS 77/28.
- `uv build --directory api --build-constraints build-constraints.txt
  --require-hashes`: wheel `2228c190…` и sdist `363d953e…` — те же, что без
  constraints; испорченный hash — exit 2; пакет без пина — exit 2 («all
  requirements must be pinned upfront»).

## Открыто

- Прогон `delivery/artifacts` в ubuntu-контейнере:
  `ci_local.py --repo D:/SQLplus --runner linux` (на ветке — с
  `--event pull_request`). Он впервые сверит тексты лицензий API с
  Linux-wheels и повторяемость на Linux; Node там — последний 24.x образа, не
  точно 24.21.0.
- Передача pglast третьим лицам требует нового решения по GPL: reviewed-текст
  в notices его не заменяет.
- Текст tzdata сверяется только на Windows (marker `sys_platform == 'win32'`).
- `uv sync` установки по `docs/DEPLOY.md` собирает пакет из checkout сам, и
  build-зависимости hatchling хешами не закреплены: у `uv sync` 0.8.23 нет
  `--build-constraints`. Манифест не подписан, attestation нет (V2_GAPS).
  Сборка на одной ОС против сборки на другой не сравнивалась.
- Правило release build записано («Доработка по ревью»), выпуска по нему ещё
  не было: GitHub Actions не будет (решение 2026-10-28), а `ci_local.py`
  коммитит копию дерева заново.
- S14a4 (`docs/DEPLOY.md`): установка собирает wheel на хосте; сверить такую
  сборку с манифестом release build — `provenance.py verify`.
- Лицензии native libraries внутри psycopg-binary не видны; юридической
  проверки не было.
