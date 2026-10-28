# S14a3a — HTML shell из процесса `sqlplus serve`

Срез 2026-10-28 поверх `f511a7a`, без MyFlow. Первая часть S14a3 (упаковка),
остальной чек-лист — [s14a-shutdown.md](s14a-shutdown.md). До среза HTML
shell отдавал только Vite preview: production-раздачи не было, и профиль
заголовков shell браузер проверял только на preview (SI-19, S12-WEB-01).

- [x] `SQLPLUS_WEB_ROOT` (`api/src/sqlplus/config.py`): абсолютный путь к
  `web/dist` с `index.html`. Не задан или пуст — процесс отдаёт только API;
  иное значение останавливает старт и CLI строкой без значения.
- [x] `api/src/sqlplus/web_shell.py`: снимок сборки при старте и ASGI-диспетчер
  `ShellOrApi` — `/api` и `/health` (и lifespan) остаются у API, остальное
  отдаёт shell. `run_serve` оборачивает приложение, только если web root
  задан.
- [x] Профиль shell равен `preview.headers` файла `web/vite.config.ts`; HSTS —
  по правилу API, только при HTTPS `SQLPLUS_PUBLIC_ORIGIN`. HSTS preview
  потерял `includeSubDomains`: одна политика с API и `docs/SECURITY.md`.
- [x] `api/tests/test_web_shell_s14a.py` — 51 тест.
- [x] Браузерные тесты на production-раздаче: шесть спеков против
  `sqlplus serve` без Vite preview; `foundation.spec.ts` там ждёт отсутствия
  HSTS (origin fixture — HTTP).
- [x] Docs: `api/README.md`, `docs/specs/ui-shell.md`, `docs/API.md`
  (конвенции), `docs/SECURITY.md` (SI-19, S12-WEB-01).

## Решение

- Статику отдаёт процесс API. Один процесс закрывает `M-INSTALL` без прокси,
  и у shell один профиль заголовков, который проверяют и unit-тесты, и
  браузер. nginx остаётся примером production ingress: TLS, обязательное
  ограничение частоты входа (§5.1), журнал без query string — S14a3b. Ему
  проще проксировать в `sqlplus serve` всё, чем повторять профиль у себя.
- Сборка (~3 МБ) читается в память при старте. Путь запроса не доходит до
  файловой системы: traversal, symlinks и имена устройств Windows разрешать
  нечему. Новая сборка видна после рестарта.
- Пути: файл сборки — по точному пути. Отсутствующий файл под `/assets/` —
  404: устаревший hashed-ресурс не превращается в HTML. Любой другой путь —
  `index.html`, и неизвестный маршрут, slug с точкой тоже, показывает
  клиентский роутер страницей «Страница не найдена», как под Vite preview.
- Media types явные: тип не выбирает реестр Windows. Кэш: `index.html` —
  `no-store`, `assets/` — `public, max-age=31536000, immutable` (hash в
  имени).
- Метод, кроме GET и HEAD, — 404, как неизвестный маршрут API. Префиксы API
  — с границей сегмента: `/apiary` отдаёт shell.

## Находки браузерного прогона

- Первое правило путей — «путь без точки в последнем сегменте получает
  `index.html`, остальное 404» — ломало `foundation.spec.ts:392`: `/r/not.exists`
  получал голый 404 вместо страницы роутера. Правило заменено на описанное
  выше; мутацию «точка снова решает» убивает тест пути `/r/not.exists`.
- Обвязка: с `SQLPLUS_WEB_URL=http://127.0.0.1:8765` десять тестов получили
  401. Браузер принял `Secure`-cookie `__Host-sqlplus_session` по HTTP и на
  `127.0.0.1`, а `page.request` Playwright шлёт её по HTTP только на
  `localhost`. Прогон идёт на `http://localhost:8765`, как и дефолтный
  `http://localhost:4173`. Для `docs/DEPLOY.md` (S14a4): локальная установка
  открывается по `http://localhost:<port>`.

## Мутации

`web_shell.py`, по одной, файл каждый раз восстановлен, прогон
`test_web_shell_s14a.py` на Windows:

| мутация | её убивает |
|---|---|
| `index.html` и для отсутствующего под `/assets/` | `test_what_is_not_a_build_file_under_assets_is_404` (8 случаев), `test_a_link_out_of_the_build_is_not_served` |
| точка в последнем сегменте снова даёт 404 | `test_every_path_outside_assets_gets_the_shell_with_its_profile` (`/r/not.exists` и ещё 7) |
| префикс API без границы сегмента | тот же тест, `/apiary` |
| ссылка за пределы сборки отдаётся | `test_a_link_out_of_the_build_is_not_served` |
| скрытые файлы отдаются | `/.cache/a.js` и `/assets/.hidden.js` |
| HEAD с телом | `test_head_has_the_headers_of_get_without_the_body` |
| POST разрешён | `test_only_get_and_head` |
| HSTS всегда | 17 тестов |
| `assets/` без `immutable` | `test_build_files_by_exact_path` |
| нет CSP | 26 тестов |

## Прогоны

- Windows: `test_web_shell_s14a.py` — 51 passed за 3 с. До смены правила
  путей тот же файл с `test_config.py`, `test_config_s2b3.py`,
  `test_security_headers_s12.py`, `test_shutdown_s14a.py`,
  `test_endpoint_stubs.py` и `test_openapi_diff.py` — 242 passed за 86 с;
  смена правила тронула только `web_shell.py` и его тесты. Первый такой
  прогон шёл 382 с под нагрузкой машины и дал 1 failed — тест реального
  процесса `M-SHUTDOWN`; его сводку обрезал `tail`. Отдельно и в повторе тест
  прошёл: процессы исчезли через 30,56–30,63 и 31,28–31,36 с. Без
  `SQLPLUS_WEB_ROOT` uvicorn получает тот же объект приложения, что до среза.
- Windows: корневой `tests/` — 418 passed и 2 skipped за 849 с.
- iMac, `imac_e2e.sh --web-root` (локальная обвязка): `foundation.spec.ts`,
  `catalog.spec.ts`, `csrf-fetch-site.spec.ts`, `report-export.spec.ts`,
  `report-stream.spec.ts` и `admin-users.spec.ts` против `sqlplus serve` с
  `SQLPLUS_WEB_ROOT=web/dist` — 69 passed за 1,8 мин. Два прогона до этого
  дали 10 failed (401, обвязка на `127.0.0.1`) и 1 failed (`/r/not.exists`) —
  находки выше.
- iMac: весь API-набор на `f511a7a` + рабочее дерево — 1932 passed и
  4 skipped за 720 с. Новый skip — `test_the_real_build_is_served_whole`:
  обвязка API-набора не собирает `web/dist`; на Windows тест прошёл.

## Открыто

- S14a3b — `deploy/`: пример env, systemd-юниты `sqlplus serve` и таймеров
  maintenance, пример nginx с ограничением частоты входа.
- HSTS в браузере по настоящему TLS — с nginx в `M-INSTALL` (S14a5); здесь
  HTTPS-случай проверяют unit-тесты.
