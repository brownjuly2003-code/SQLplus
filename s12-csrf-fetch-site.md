# S12 — ротация CSRF cross-site навигацией (находка 9 ревью 2026-10-24)

Срез 2026-10-26 поверх `6d05d27`, без MyFlow. Находка —
[s12-review-2026-10-24.md](s12-review-2026-10-24.md).

- [x] Решить, какие запросы `GET /api/v1/auth/csrf` ротируют token.
- [x] Исправить handler, показать RED в API и в браузере, мутации.
- [x] Привести `API.md`, спецификацию и `SECURITY.md` к коду.

## Находка

`GET /api/v1/auth/csrf` ротирует CSRF secret session, а cookie session —
`SameSite=Lax`, то есть идёт и с top-level cross-site навигацией. Ссылка на
чужой странице на `/api/v1/auth/csrf` меняла token, и следующая запись
открытой вкладки получала один `403 csrf`: клиент сбрасывает token и не
повторяет запрос. Token чужая страница не читает — это порча, не утечка.

## Решение

Решение принял оркестратор, вариант из ревью.

- Ротирует запрос без `Sec-Fetch-Site` либо с одним заголовком, равным
  `same-origin` или `none`. `none` браузер ставит, когда адрес набран
  пользователем или открыт из закладки. Запрос без заголовка — не страница
  браузера: curl, тесты, `page.request` Playwright.
- Любое другое значение — `cross-site`, `same-site`, другой регистр, пустая
  строка, список через запятую — и два заголовка дают `403 csrf` с
  `details.message_key=auth.csrf`, token не меняется. Значения из спецификации
  Fetch Metadata браузер пишет строчными, поэтому регистр не нормализуется.
- `same-site` тоже отказ: SPA ходит в API со своего origin, а соседний
  subdomain — уже другой сайт для `__Host-` cookie.
- Порядок прежний: session stage первым (без cookie — `401`), затем проверка
  заголовка, затем блокировка session и запись нового hash.

## Исправление

- `api/src/sqlplus/routes/auth.py`: `_ROTATING_FETCH_SITES` и проверка в
  начале `csrf`; в `Op` этого маршрута добавлен `403`.
- `web/src/api/generated.ts`: перегенерирован под новый `Op`.
- `docs/API.md`: правило после guard order, `403 csrf` в двух таблицах.
- `docs/SECURITY.md`: §5.3 и строка SEC-S2B-09 в §7.1.
- `docs/specs/auth.md`: requirement «CSRF проверяется до role и resource
  ACL» и scenario SEC-S2B-09.
- `docs/SPECS_INDEX.md`: строка SEC-S2B-09; `tests/test_specs_coverage.py`:
  во вселенной SEC 73 ID.

## Тесты

`api/tests/test_csrf_fetch_site_s12.py`:

- `cross-site`, `same-site`, `Same-Origin`, пустое значение, два заголовка
  `same-origin` и `same-origin, cross-site` одним заголовком — `403 csrf`,
  без `csrf_token` и `set-cookie`, `csrf_hash` равен hash token из login,
  logout с этим token — `204`;
- `same-origin`, `none` и без заголовка — `200`, новый token, hash записан;
- `cross-site` без cookie — `401`.

`web/tests/csrf-fetch-site.spec.ts`: автор входит на `localhost`, страница на
`127.0.0.1` (другой сайт) содержит ссылку на `/api/v1/auth/csrf`. Клик —
навигация с `Sec-Fetch-Site: cross-site` и cookie: ответ `403 csrf`, не
`401`. Затем вкладка выходит через меню, logout несёт token из ответа login и
получает `204`. Preview слушает только `localhost`, поэтому страницу на
`127.0.0.1` отдаёт route, и он снимается до клика: через перехват Playwright
`allHeaders()` навигации не показывал `sec-fetch-site`.

## Проверки 2026-10-26

- RED на HEAD (`6d05d27`): 6 из 10 случаев API упали — все отказы дали
  `200` и новый token. Браузерный тест на HEAD API упал на статусе: `200`
  вместо `403`, то есть ссылка с другого сайта ротировала token.
- Мутации API — по прогону нового файла на копии дерева, все десять убиты,
  каждую ловит свой случай: без проверки; deny-list только `cross-site`; без
  проверки числа заголовков; `same-site` в списке; без `none`; значение без
  учёта регистра; пустое значение как отсутствие; заголовок обязателен;
  первый элемент списка через запятую; проверка после записи hash.
- Focused на iMac: новый файл, `test_auth_session.py`,
  `test_web_profile_s12.py`, `test_endpoint_stubs.py` и
  `test_openapi_frontend_s5a.py` — 156 passed; `foundation.spec.ts` — 30
  passed (собственный `/auth/csrf` SPA после reload ротирует token); новый
  браузерный тест — passed.
- Весь браузерный набор на iMac — 325 passed за 15,8 мин, в том числе
  спеки, которые берут token через `page.request`.
- Весь API-набор на iMac — 1819 passed и 1 skipped за 397 с.
- Windows: `web_gate.py static` (tsc, Prettier, сверка OpenAPI) зелёный;
  корневой `tests/` — 255 passed и 1 skipped; `ruff format --check` и
  `ruff check` (0.15.22) чисты; `git diff --check` чист.

## Границы

- Браузер без Fetch Metadata (Chrome до 76, Firefox до 90, Safari до 16.4)
  заголовок не шлёт, и такая навигация ротирует token, как раньше: следующая
  запись вкладки получает один `403 csrf`. Записано остатком в `SECURITY.md`
  §5.3.
- Прокси, который склеивает или удваивает `Sec-Fetch-Site`, получит `403`
  на свой запрос: так безопаснее, чем угадывать значение.
- Token меняет только этот GET. Session stage любого GET, в том числе
  отклонённого здесь, продлевает idle session (`sessions.py`): так было и до
  находки, вкладке это не мешает.
