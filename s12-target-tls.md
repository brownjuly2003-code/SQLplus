# S12 — TLS удалённого target (S12-TARGET-01)

Срез 2026-10-24 поверх `103df64`, без MyFlow.

- [x] Пробы на HEAD: что получает сервер-посредник и что из окружения
      процесса API меняет connect к target.
- [x] Политика пары host/sslmode: create, PATCH и каждый connect.
- [x] Якорь доверия `SQLPLUS_TARGET_SSLROOTCERT` и явный TLS profile connect.
- [x] RED на HEAD, мутации, весь API-набор, браузерный spec подключений.

## Находки

RED на HEAD `103df64` (iMac: wire double PostgreSQL на 127.0.0.1, который
записывает предъявленный client certificate и полученный пароль, и
PostgreSQL 16 кластера 5433):

1. Create и PATCH сохраняли удалённый host с любым `sslmode`, в том числе с
   default `prefer`, а test, audit и run такой строки открывали secret и шли в
   DNS и connect. `prefer` и `require` отдают пароль серверу с любым
   сертификатом, включая self-signed посредника (`prefer` после неудачного TLS
   повторяет connect без TLS), `verify-ca` — серверу с сертификатом того же CA
   на чужое имя.
2. Якорь доверия verify-режимов задавало окружение процесса: `PGSSLROOTCERT`
   или `~/.postgresql/root.crt`. Сервер с сертификатом от CA из
   `PGSSLROOTCERT` получал пароль.
3. Окружение меняло и остальной profile: client certificate из
   `PGSSLCERT`/`PGSSLKEY` предъявлялся серверу; `PGHOSTADDR` превращал host —
   каталог Unix socket — в TCP connect с паролем на адрес из переменной;
   `PGGSSENCMODE=require`, `PGREQUIREAUTH=gss`, `PGSSLCERTMODE=require` и
   `PGCHANNELBINDING=require` — каждая по отдельности — ломали connect к
   PostgreSQL 16.

## Решение

Контракт принял оркестратор по делегированию владельца:

- Host локален, только если в нём нет запятой и он равен ровно `localhost`,
  является loopback IP literal или каталогом Unix socket; любой другой host
  удалённый и допускает только `verify-full`. `verify-ca` удалённому не
  годится: он не проверяет имя, и с `system` ему подошёл бы сертификат любого
  публичного CA на любое имя.
- Отказ при записи — `400 invalid_request` с
  `details.message_key=connection.tls_required`: нового класса ошибки и
  изменения OpenAPI нет. Строки, сохранённые до среза, не мигрируются: они
  видны, их можно переименовать и деактивировать, но test и audit отвечают
  `503 connection` с тем же key, а run — обычным `connection`, пока admin не
  выставит `verify-full`.
- Якорь — `SQLPLUS_TARGET_SSLROOTCERT`, по умолчанию `system`: старт без
  настройки не ломается, а сервер с сертификатом частного CA не проходит
  проверку, пока не задан CA-файл.
- TLS profile задан явно, включая `channel_binding=prefer`: это default libpq,
  но явное значение не даёт `PGCHANNELBINDING` его ослабить или сломать
  connect; `require` отказал бы серверам с md5/password и каждому connect без
  TLS.

## Исправление

- `api/src/sqlplus/targets.py`: `is_local_host` и `tls_policy_allows`;
  `connect_target` (connection test, grant audit) и connect pool сначала
  проверяют пару host/sslmode и при отказе бросают `TargetTlsRequired`
  (подкласс `TargetConnectionFailed`, key `connection.tls_required`) — до
  открытия secret, DNS и connect. `_connect_kwargs` добавляет `hostaddr=""`,
  `sslcertmode=disable`, `gssencmode=disable`, `require_auth=!gss,!sspi`,
  `ssl_min_protocol_version=TLSv1.2` и `channel_binding=prefer`, а для
  `verify-ca`/`verify-full` — `sslrootcert` из настройки. `TargetPoolRegistry`
  получает якорь при создании.
- `api/src/sqlplus/config.py`: `SQLPLUS_TARGET_SSLROOTCERT` — `system` (unset
  и empty — то же) или абсолютный путь к читаемому PEM-файлу хотя бы с одним
  сертификатом; иначе startup останавливается одной строкой stderr без
  значения.
- `api/src/sqlplus/app.py`: registry pools создаётся с якорем из settings.
- `api/src/sqlplus/routes/admin.py`: create проверяет пару сразу после разбора
  body, до проверки имени; PATCH — пару, которая получится в строке, после
  блокировки строки и только если пишет `host` или `sslmode`; test и grant
  audit (отдельные и в составе create) подключаются с якорем из settings;
  `TargetTlsRequired` — `503 connection` с `connection.tls_required`.
- `web/src/lib/messages.ts`, `docs/SCREENS.md`: текст `connection.tls_required`.
- Документы: `docs/specs/connections.md` (requirement S12-TARGET-01 с четырьмя
  scenario, полный список явных keywords в requirement об окружении),
  `docs/SECURITY.md` (таблица среза, §1.3, STRIDE B3, §10), `docs/API.md`
  (`ConnectionWrite` и абзац S12-TARGET-01), `api/README.md` (настройка и
  обновление), `plan.md`.

## Тесты

- `api/tests/test_target_tls_s12.py` (65 случаев) и `api/tests/tlsutil.py`
  (выпуск сертификатов и wire double, который записывает TLS handshake, client
  certificate, startup и пароль):
  - классификация host: 7 локальных и 12 удалённых, в том числе `LOCALHOST`,
    `localhost.`, `127.1`, `0.0.0.0` и списки hosts;
  - keywords profile для шести `sslmode`;
  - удалённая строка ниже `verify-full` — ни secret, ни socket, connect count
    0, lease — `TargetConnectionFailed`; с `verify-full` connect идёт дальше,
    к secret;
  - якорь: configured CA; `system` не доверяет `PGSSLROOTCERT` и следует
    `SSL_CERT_FILE`; чужой CA; замена файла; чужое имя для `verify-full` и
    `verify-ca`; self-signed посредник для `verify-full` и `require`;
    `localhost` по DNS SAN; якорь pool; все четыре admin connect с configured
    и default якорем;
  - окружение: client certificate из `PGSSLCERT`/`PGSSLKEY` не предъявлен;
    host — каталог socket при `PGHOSTADDR` не стал TCP; connect к PostgreSQL 16
    с `PGGSSENCMODE=require`, `PGREQUIREAUTH=gss`, `PGSSLCERTMODE=require` и
    `PGCHANNELBINDING=require`;
  - API: шесть вариантов create с удалённым host — `400`, заглушки не вызваны;
    PATCH по шагам с ожидаемой парой в строке после каждого; строка до среза —
    `503` на test и audit, rename, deactivate и port — `200`, `require` —
    `400`, `verify-full` — `200`;
  - startup: три формы default, файл как задан и восемь негодных значений
    (`System`, относительный путь, нет файла, каталог, пустой файл, мусор,
    ключ, только CRL).
- `api/tests/test_targets_s2c2.py`, `api/tests/test_admin_connections_s2c3.py`:
  удалённые hosts прежних тестов — с `verify-full`.
- `web/tests/admin-connections.spec.ts`: create с удалённым host и default
  `prefer` — `400`, текст про verify-full, пароль очищен; test строки
  `fixture` (удалённый host, `prefer`) — `503` и тот же текст.

## Проверки 2026-10-24

- RED на iMac: HEAD `103df64` с новыми тестами — 64 failed и 1 passed
  (контроль: строка с `verify-full` идёт к secret). HEAD отдавал пароль при
  `PGSSLROOTCERT` процесса, предъявлял client certificate в `require`, при
  `PGHOSTADDR` шёл по TCP с паролем, падал с каждой из четырёх переменных;
  create и PATCH отвечали `201`/`200`, test строки до среза —
  `connection.failed`; `SQLPLUS_TARGET_SSLROOTCERT` HEAD не читал.
- Мутации в клонах (`IMAC_E2E_TREE`), все 28 убиты новым модулем:
  - политика: direct connect и pool без проверки, проверка после открытия
    secret, список hosts — локальный, `localhost` — удалённый, private IP —
    локальный, `verify-ca` для удалённого;
  - profile: якорь во всех режимах; без `hostaddr`, `sslcertmode`,
    `gssencmode`, `require_auth`, минимума TLS или `channel_binding`;
  - якорь: default вместо настройки в direct connect, pool, app и каждом из
    четырёх admin connect;
  - API: create без проверки, PATCH без проверки, PATCH по одним входящим
    полям, `TargetTlsRequired` как обычный connection failure;
  - startup: принят относительный путь, файл только с CRL, `System`.
- Весь API-набор на iMac — 1702 passed и 1 skipped (`test_loop.py`,
  Windows-only), exit 0, 504 с.
- Windows: корневые тесты — 255 passed и 1 skipped; `ruff check .`,
  `ruff format --check .`, `git diff --check`, `tools/api_index.py --check`
  (51 endpoint, 21 класс ошибок), `tools/web_gate.py static` (tsc, Prettier,
  `api:check` — OpenAPI не изменился) и `tools/web_gate.py build` — без
  замечаний; `test_loop.py` — 1 passed.
- Браузерные specs подключений на iMac (`admin-connections.spec.ts`,
  `admin-acceptance.spec.ts`) — 13 passed, exit 0, в том числе новый тест.
- Не запускались: весь браузерный набор и `tools/ddl_check.py` (схема `assist`
  не менялась).

## Границы

- `system` доверяет каждому CA системного store: для target с внутренним
  именем задают собственный CA-файл. Отзыв сертификатов (CRL, OCSP) SQLplus не
  проверяет.
- После замены CA-файла pooled connection живёт до часа, если connection не
  изменили PATCH.
- `localhost` считается loopback без проверки resolver: hosts-файл API-хоста —
  часть доверенной среды.
- TLS проверен на wire double; кластер PostgreSQL 16 в наборе работает без
  TLS, и с ним идут только случаи окружения (`sslmode=disable`).
- Profile опирается на keywords libpq 16+ (`sslcertmode`, `require_auth`,
  `sslrootcert=system`): закреплённый `psycopg[binary]` 3.3.5 несёт libpq 18
  (iMac — 18.0.6, Windows — 18.0.4), а со старым libpq каждый target connect
  отказал бы.
- `PGSERVICE` и `PGTARGETSESSIONATTRS` нейтрализовать нельзя: deployment их не
  задаёт (`api/README.md`). `PGDATESTYLE`, `PGTZ`, `PGGEQO` и
  `PGCLIENTENCODING` процесса по-прежнему становятся настройками target
  session (`timezone` run сам ставит в UTC); на TLS они не влияют, deployment
  их не задаёт, явная нейтрализация — кандидат в следующий срез.
- Форма создания, как и API, предлагает `prefer`; для удалённого host admin
  выбирает `verify-full`, иначе видит текст `connection.tls_required`. Viewer
  на run по строке до среза видит обычную ошибку подключения.
