# S12 — scope session cookie (S12-WEB-01, часть 2)

Срез 2026-10-24 поверх `eb1d55a`, без MyFlow. Часть 1 (кэш и CORS) —
[s12-web-cache-cors.md](s12-web-cache-cors.md); XSS-корпус metadata и error
strings в браузере — часть 3; production-раздача HTML — S14a.

- [x] Кто может подложить session cookie и что сервер из неё читает.
- [x] Имя `__Host-sqlplus_session` и свой разбор заголовка `Cookie`.
- [x] RED на HEAD, мутации, весь API-набор, браузерный `foundation.spec.ts`.

## Находки

1. У cookie `sqlplus_session` не было префикса. Соседний subdomain — любой
   host под тем же registrable domain — может поставить
   `sqlplus_session=<своя session>; Domain=<родитель>; Path=/`, и browser
   отправит её этому host рядом с настоящей (cookie tossing). Starlette
   берёт последнее из двух значений, а при равном `Path` более новая cookie
   идёт последней: запросы victim уходят в session атакующего (login CSRF —
   черновики, SQL и выгрузки victim оказываются в чужом аккаунте). Без своей
   session victim получает чужую молча. Заметка S2b1 («Кандидат S12: отказ
   при дубликатах или префикс `__Host-`») это предсказывала.
2. Одного префикса мало. Проба в Chromium 153 (headless, `*.localhost` на
   127.0.0.1, сырой HTTP-сервер): с `evil.app.localhost` browser отверг
   `__Host-probe` с `Domain=app.localhost`, `__host-probe` в нижнем регистре
   и nameless `=__Host-probe=…`, но принял `\xa0__Host-probe` и
   `\x85__Host-probe` с тем же `Domain` и отправил их `app.localhost`
   сырыми bytes 0xA0 и 0x85. Starlette 1.6.0 декодирует заголовок как
   latin-1 и обрезает имя через `str.strip()`, то есть по Unicode
   whitespace, включая U+00A0, U+0085 и U+001C: такое имя читается как
   `__Host-sqlplus_session`. Он же раскавычивает значение, из двух значений
   берёт последнее и так же поступает с двумя полями `Cookie` (проба
   `starlette.requests.cookie_parser` и `Request.cookies`).
3. На `http://localhost` Chromium 153 принимает и отправляет cookie
   `__Host-` с `Secure`, поэтому E2E на `http://localhost:4173` работает с
   новым именем без HTTPS.

## Решение

Решение принял оркестратор:

- имя `__Host-sqlplus_session`; атрибуты прежние — `HttpOnly; Secure;
  SameSite=Lax; Path=/` без `Domain`, и они же требования префикса;
- `presented_token` читает все поля `Cookie` сам: имя сравнивается
  побайтно, обрезаются только SP и HTAB, значение не раскавычивается;
- два значения имени — нет session, `401 unauthenticated`, а не выбор
  одного: подлинное сервер не отличит. Плата — при подброшенном дубликате
  (он возможен только в browser без правил RFC 6265bis) victim получает
  `401` вместо чужой session;
- старое имя не читается и не очищается: production ещё нет (S14a), а
  session cookie без `Max-Age` живёт до закрытия browser.

## Исправление

- `api/src/sqlplus/sessions.py`: `COOKIE_NAME` и `presented_token`.
- Новое имя в литералах 12 модулей тестов API и `web/tests/foundation.spec.ts`
  (34 места).
- Документы: `docs/API.md` (§Session, CSRF, role и ACL), `docs/SECURITY.md`
  (SI-13, §5.3 с остатком, строка S12-WEB-01 в §10), `docs/specs/auth.md`
  (новое имя в пяти местах, requirement S12-WEB-01 с двумя scenarios),
  `api/README.md`, `plan.md`.

## Тесты

`api/tests/test_cookie_scope_s12.py`, 22 случая на PostgreSQL 16; запросы
`GET /api/v1/auth/me` идут в ASGI сырыми bytes (TestClient перекодировал бы
0xA0 в UTF-8):

- строка cookie login, logout очищает её точной строкой, token после logout —
  `401`;
- восемь имён-промахов с действующим token — `401`: старое имя, U+00A0,
  U+0085 и U+001C впереди, U+00A0 в конце, нижний и верхний регистр,
  percent-encoding;
- шесть раскладок двух значений — `401`: подлинное и подброшенное в обоих
  порядках, одно значение дважды, подлинное рядом с malformed в обоих
  порядках, по значению в двух полях;
- значение в кавычках — `401`;
- шесть раскладок, где подлинная cookie рядом с посторонними — `200` от
  имени victim: одна, среди посторонних cookies, во втором поле, рядом с
  token tosser под именем с U+00A0 или U+0085 впереди и под старым именем.

## Проверки 2026-10-24

- RED на iMac: HEAD `eb1d55a` с новым модулем — 22 failed, все на строке
  cookie login (HEAD выдаёт `sqlplus_session=`). Свойства разбора RED не
  различает: под новым именем HEAD session не видит вовсе, поэтому их
  доказывают мутации.
- GREEN на iMac: новый модуль с `test_auth_session.py`, `test_auth_s2b2.py`,
  `test_auth_reset_s2b3.py`, `test_health.py`, `test_audit_adversarial_s12.py`,
  `test_auth_races_s12.py`, `test_locale_case_folding.py`,
  `test_admin_users_s10.py` и `test_admin_runs_s10.py` — 272 passed, exit 0,
  232 с.
- Мутации в клонах (`IMAC_E2E_TREE`), все одиннадцать убиты:
  - старое имя `sqlplus_session` — все 22 случая и `test_cookie_line_exact`;
  - разбор Starlette (`request.cookies`) — 11 случаев: четыре
    имени-промаха с Unicode whitespace, пять раскладок двух значений,
    кавычки и подброшенное имя с U+0085 после подлинного;
  - `str.strip()` для имени — те же четыре промаха и оба подброшенных
    имени рядом с подлинным;
  - сравнение без регистра — оба промаха регистра; percent-decoding
    имени — промах `%2D`;
  - первое значение и последнее значение вместо отказа — по пять раскладок
    двух значений; первое значение wire-формы — обе раскладки с malformed;
  - только первое поле `Cookie` — по значению в двух полях и подлинное во
    втором поле;
  - раскавычивание значения — случай кавычек;
  - без обрезки SP у имени — четыре раскладки двух значений, подлинная
    среди посторонних и подброшенное имя с U+00A0 перед подлинным.
- Весь API-набор на iMac — 1757 passed и 1 skipped (`test_loop.py`,
  Windows-only), exit 0, 860 с.
- Браузер на iMac: `web/tests/foundation.spec.ts` — 29 passed, exit 0,
  240 с. Chrome хранит `__Host-sqlplus_session` на `http://localhost:4173` с
  `HttpOnly`, `Secure`, `SameSite=Lax` и `Path=/`; после logout cookie нет,
  logout-all гасит вторую session. Весь браузерный набор не запускался:
  имя cookie разбирает только эта спека, остальные входят через UI тем же
  путём; полный прогон — вместе с частью 3.
- Windows: корневые тесты — 255 passed и 1 skipped; `ruff check .`,
  `ruff format --check .`, `git diff --check`, `tools/api_index.py --check`
  (51 endpoint, 21 класс ошибок) и `tools/web_gate.py static` (tsc,
  Prettier после переноса строки в `foundation.spec.ts`, `api:check` —
  OpenAPI не изменился) — без замечаний; `test_loop.py` — 1 passed.
- Не запускались: `tools/web_gate.py build` (product-код web не менялся),
  `tools/ddl_check.py` (схема `assist` не менялась).

## Границы

- Nameless cookie со значением `__Host-sqlplus_session=…` на wire не
  отличить от настоящей. Chromium 153 её отвергает (RFC 6265bis); browser
  без этого правила при своей session даст `401`, без неё — чужую session.
- Подбрасывание с соседнего subdomain в настоящем browser в E2E не входит:
  его воспроизвела проба, а API-тесты шлют ровно те bytes, что отправил
  Chromium.
- Старая cookie `sqlplus_session` в browser разработчика остаётся до его
  закрытия и сервером игнорируется.
