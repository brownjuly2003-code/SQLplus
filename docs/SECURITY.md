# SQLplus v1 — модель угроз и инварианты безопасности

Статус: контракт S1a4 до реализации product code. Документ предназначен для
разработчиков, reviewers и QA и задаёт минимальную модель угроз STRIDE,
нормативные security-инварианты и отрицательные проверки по слайсам.

Реализованная часть SI-19 на S12: API data responses (включая 404/500 и
streaming) задают `Content-Security-Policy: default-src 'none';
frame-ancestors 'none'; base-uri 'none'; form-action 'none'`,
`X-Content-Type-Options: nosniff` и (S12-WEB-01) `Cache-Control: no-store`;
заголовков `Access-Control-*` нет ни у одного response, preflight `OPTIONS` —
`404 not_found`. При HTTPS `SQLPLUS_PUBLIC_ORIGIN` добавляется
`Strict-Transport-Security: max-age=31536000`, без includeSubDomains/preload.
HTTP/отсутствующий origin не включает HSTS; proxy headers не выбирают профиль.
Проверка: `api/tests/test_security_headers_s12.py` и
`api/tests/test_web_profile_s12.py`. Профиль HTML shell (CSP без inline и eval,
`nosniff`, `Referrer-Policy: no-referrer`, HSTS) задан в `preview.headers`
файла `web/vite.config.ts`. В production shell отдаёт `sqlplus serve` при
заданном `SQLPLUS_WEB_ROOT` (S14a, `api/src/sqlplus/web_shell.py`) с тем же
профилем, HSTS — по правилу API выше. Равенство профилей держит
`api/tests/test_web_shell_s14a.py`; `web/tests/foundation.spec.ts` проверяет
профиль в браузере и на preview, и на production-раздаче
([s14a-web-shell.md](../s14a-web-shell.md)). HSTS по настоящему TLS браузер
ещё не видел — это `M-INSTALL` (S14a5). Экраны этот CSP не нарушают (S12-WEB-01):
блокировка прокрутки модальных overlay Radix пишет стили в constructed
stylesheet (`web/src/lib/style-singleton.ts` вместо `react-style-singleton`),
а не в `<style>`; враждебные строки metadata, admin-списков и error strings
остаются текстом — `web/tests/xss-corpus.spec.ts`.
Срез dependency audit/SBOM: [s12-supply.md](../s12-supply.md) — npm и Python
без известных advisories на дату снимка, inventory совпадает с lock-файлами.
License policy утверждена 2026-10-26 для установки владельцем на своей
инфраструктуре — [LICENSES.md](LICENSES.md),
[policy.json](security/s12-licenses/policy.json): copyleft (GPL pglast, LGPL
psycopg, MPL dev-инструментов) — только у названных пакетов. GitHub-run и
bundled native dependencies остаются открыты.
Офлайн-проверка снимка — `tools/supply_check.py`: lock hashes, audit status,
точный SBOM inventory и наличие license metadata, с `--license-policy` —
допуск лицензий; 91 CLI test. Запуск и границы —
[s12-supply-check.md](../s12-supply-check.md),
[s12-license-policy.md](../s12-license-policy.md).
Она не подтверждает свежесть advisories и provenance.
Workflow `supply-snapshot.yml` дополнен отдельным fresh-audit job: npm audit,
pip-audit, новые SBOM и повторная сверка с locks. Экспорт всех Python pins
защищён ещё 13 CLI-тестами. Локально свежий audit 2026-10-23 — без advisories,
inventory web=522/api=40; запуск workflow на GitHub ещё не выполнен.
2026-11-06 devDependency `shadcn` удалён, `npm audit fix` без смены major:
advisories npm 0, `pip-audit` — 0, снимок `PASS web=247 api=40
license-policy=PASS` ([s12-supply.md](../s12-supply.md)).
Secret scan (S12-SUPPLY-01, 2026-10-26) — `tools/secret_scan.py`: форматы
ключей провайдеров, private key, JWT, пароль в URL, секреты env SQLplus и
файлы ключей по имени в рабочем дереве, а с `--history` — в каждом blob, пути
и commit message всех refs. Находка называет место, правило и SHA-256
совпадения, но не значение. Проверенные sentinels тестов и документов —
[allowlist](security/s12-secrets/allowlist.json), workflow `secret-scan.yml`;
запуск и границы — [s12-secret-scan.md](../s12-secret-scan.md).
Provenance и notices поставки (S12-SUPPLY-01, 2026-10-28) —
`tools/provenance.py`: манифест release build — commit и чистота дерева,
toolchain, SHA-256 locks, wheel, sdist и каждого файла `web/dist`; `verify`
сверяет с ним вторую сборку. Грязное дерево, toolchain вне контракта — в
манифесте или у второй сборки — или любое расхождение — exit 1, release
blocked. Build-зависимости wheel закреплены с хешами
(`api/build-constraints.txt`, `uv build --require-hashes`). `tools/notices.py`
пишет и сверяет notices web bundle и runtime-пакетов API, пакет без текста
лицензии — FAIL; workflow `delivery.yml` —
[s14a-supply.md](../s14a-supply.md). Release собирается в чистом clone тега
со сверкой HEAD с commit тега; манифест прогона `ci_local.py` — проверка
среза, не provenance выпуска (там же, «Доработка по ревью»).

Дополнительные доказательства S12 — `api/tests/test_sql_adversarial_s12.py`:

| Угроза | Контроль | Проверка |
|---|---|---|
| Encoded/quoted function names в CASE, CTE, LATERAL | AST denylist после разбора PostgreSQL identifiers | 16 комбинаций, `function_not_allowed` |
| Вложенные DML/locks, INTO и дополнительный statement | Рекурсивный AST и tokenizer | 8 payloads, структурный отказ без syntax error |
| Sort injection и невидимые символы | Точное имя колонки и enum direction/nulls | 6 отказов без echo |
| SQL в значении bind | Typed adaptation и psycopg bindings | 5 round-trip на PostgreSQL 16 READ ONLY |
| Ложный отказ на SQL-подобном тексте | Tokenizer учитывает quotes/comments | 3 положительных контроля |

Эти проверки не доказывают безопасность доступных user-function wrappers
или HTTP ACL; срез S12-TARGET-02 ниже закрывает built-ins с SQL-текстом и
session state пула, residual author risk wrappers остаётся.

Срез S12-AUTH-01: lock отвечает тем же `401`, что неверный password и
неизвестный login (класса `423 locked` больше нет), каждая attempt выполняет
ровно одну проверку Argon2id, и она идёт без блокировки строки user.
Решение, замер до/после и принятый residual risk — §5.1; проверки —
`api/tests/test_auth_uniform_s12.py`.

Срез S12-AUTH-02: idle refresh — последний шаг guard, под `FOR UPDATE`
строки session — повторяет и проверку CSRF, поэтому ротация, закоммиченная
во время запроса, отказывает старому token (`403 csrf`); деактивация и
`sqlplus sessions revoke-all` поднимают новое поле `app_user.reset_epoch`,
которое связывает MAC reset link, поэтому выданные до них ссылки не оживают
после реактивации. Проверки — `api/tests/test_auth_races_s12.py`, residual
окно принятого запроса — §5.2.

Срез S12-TARGET-02 — `api/tests/test_target_side_effects_s12.py`:

| Угроза | Контроль | Проверка |
|---|---|---|
| Denied function внутри SQL-текста `query_to_xml*`, `cursor_to_xml*`, `ts_stat`, `ts_rewrite` | Эти built-ins в deny-list (`EXEC_PIPELINE.md` §3.2) | 28 комбинаций на четырёх уровнях, 3 false-reject controls |
| Session advisory lock переживает ROLLBACK и остаётся в pool | AST-отказ; `DISCARD ALL` при возврате в pool | Preview на PostgreSQL 16: 422, lock не взят |
| `pg_terminate_backend` сессии той же target role | AST-отказ | Preview на PostgreSQL 16: 422, сессия жива |
| Target-side wrapper оставляет session state следующему lease | `DISCARD ALL` в reset callback pool: advisory locks, prepared statements, settings; соединения `dblink` и `postgres_fdw` он не закрывает — residual ниже | 7 preview на одном backend pid, lock снят после каждого |
| Reset удаляет на сервере statement, который psycopg считает prepared | Target connections без автоматических prepared statements (S12-TARGET-04) | 12 leases без транзакции: один connect, один backend pid, `pg_prepared_statements` пуст |

Residual (находка 3 ревью 2026-10-24, проба на PostgreSQL 16.15 —
2026-10-26). Соединения `dblink` и кэш соединений `postgres_fdw` хранит
память backend этих extensions, и `DISCARD ALL` их не закрывает. Проба на
одной session открыла named и unnamed соединение `dblink` и соединение
`postgres_fdw`. После `DISCARD ALL` advisory lock снят, а все три удалённых
backend на месте. `dblink_get_connections()` и
`postgres_fdw_get_connections()` их показывают, оба соединения `dblink`
отвечают на запрос. Закрывают их только `dblink_disconnect()` и
`postgres_fdw_disconnect_all()`. Прямой вызов `dblink*` отклоняет AST
(`EXEC_PIPELINE.md` §3.2). Поэтому соединение `dblink`, открытое
target-side wrapper, следующий lease той же pooled session может
использовать только через wrapper; живёт оно до `POOL_MAX_LIFETIME_S`.
Кэш `postgres_fdw` разделён по user mapping, а все leases pool идут под
одной target role: следующий lease получает соединение того же user
mapping, которое открыл бы сам. Контроль — grant audit и права target role.
Audit перечисляет каждую функцию `dblink` и `postgres_fdw` и каждый wrapper,
которые role может выполнить, и ставит `write_capability_warning`;
extension, функции которого role выполнять не может, run ничего не даёт, и
флага установленного extension audit не несёт. Foreign table — grant
`SELECT` без warning (SEC-S2C-09; ревью 2026-10-24, находка 3).

Срез S12-TARGET-01 — `api/tests/test_target_tls_s12.py`: удалённый target
(не `localhost`, не loopback IP и не каталог Unix socket) сохраняется и
подключается только с `sslmode=verify-full`; сервер проверяется по
`SQLPLUS_TARGET_SSLROOTCERT` (`system` или PEM-файл CA), а TLS profile connect
задан явно и не зависит от PG* переменных процесса. TLS-случаи проверены
на wire double, который записывает начатый клиентом вход SCRAM.

| Угроза | Контроль | Проверка |
|---|---|---|
| Удалённый target со слабым `sslmode` отдаёт пароль посреднику | Create и PATCH — `400 connection.tls_required`; строка, сохранённая до среза, отказывает до secret и DNS | 6 вариантов create, проверка пары в PATCH; test/audit — `503`, lease без connect |
| Сертификат чужого CA, с чужим именем или self-signed | `verify-full` по якорю SQLplus | До входа SCRAM доходит только сервер configured CA с верным именем |
| Якорь доверия из окружения (`PGSSLROOTCERT`, `~/.postgresql/root.crt`) | Явный `sslrootcert`, по умолчанию `system` | Ambient CA не принят ни connection test, ни pool |
| Client certificate, GSS или адрес из окружения процесса | `sslcertmode=disable`, `gssencmode=disable`, `require_auth=scram-sha-256` (S12-TARGET-05), `channel_binding=prefer`, TLS ≥ 1.2, пустой `hostaddr` | Сертификат не предъявлен, socket не стал TCP, connect к PostgreSQL 16 с каждой переменной |
| Негодный якорь молча ломает каждый verified connect | Startup проверяет абсолютный путь, чтение и хотя бы один сертификат | 8 отказов без печати значения, 4 положительных контроля |

Остаточный риск: `system` доверяет каждому CA системного store, поэтому для
target с внутренним именем задают собственный CA-файл; отзыв сертификатов
(CRL) SQLplus не проверяет; после замены CA-файла session, открытая до
замены, получает leases не дольше часа (S12-TARGET-03), если connection не
изменили PATCH. Ротация — §1.3.

Срез S12-TARGET-03 — `api/tests/test_target_grants_s12.py`: grant audit —
снимок одной конфигурации connect на `checked_at`, предупреждение, а не
enforcement (SI-03). SQLplus не обновляет его в фоне и при run и не отказывает
run по его содержимому; PATCH, который меняет host, port, dbname, username,
sslmode или пишет secret, очищает снимок в той же транзакции. Изменение
connection доходит до каждого процесса API через committed row, которую
читает каждый lease. PostgreSQL проверяет права на объекты на каждом
statement, а отзыв логина действует только на новые sessions, поэтому lease
не выдаётся на pooled session старше `POOL_MAX_LIFETIME_S` (час).

| Угроза | Контроль | Проверка |
|---|---|---|
| Снимок прав описывает другую роль, базу или host | PATCH connect-полей и secret очищает `grant_audit`; audit держит row lock | 8 очищающих и 9 сохраняющих PATCH; гонка audit и PATCH — S2c3 |
| Процесс API без `invalidate` выдаёт session старой строки | Каждый lease перечитывает committed row и сравнивает fingerprint всех connect-полей | 6 видов PATCH на PostgreSQL 16: session второго registry закрыта на его следующем lease, новая — с новой ролью или базой |
| Deactivate не останавливает открытые pools | Inactive row — `TargetInactive` без connect в каждом registry | Оба registry без target contact; run, принятый до commit, дорабатывает, его session закрыта при возврате |
| Pooled session переживает отзыв логина на target | Lease не выдаётся на session старше часа | NOLOGIN и REVOKE CONNECT: session отвечает до границы, после неё — `connection`, старая session закрыта |
| Отозванное право на объект действует через pool | PostgreSQL проверяет права на каждом statement | REVOKE SELECT — отказ на той же pooled session, GRANT — снова доступ |

Остаточный риск: снимок не видит изменений grants на target после
`checked_at`, после них admin повторяет audit; отзыв логина без
`pg_terminate_backend` доходит до SQLplus не позже чем через час (сразу —
deactivate connection или `pg_terminate_backend` sessions роли SQLplus). После
`pg_terminate_backend`, рестарта target или `idle_session_timeout` каждая
закрытая сервером idle session роняет один run с `run.connection_unavailable`:
проверки живости перед lease нет.

Срез S12-TARGET-05 — `api/tests/test_target_auth_s12.py`: каждый target
connect идёт с `require_auth=scram-sha-256`, и сервер должен завершить обмен
SCRAM-SHA-256. libpq не отвечает на запрос cleartext- или md5-пароля и не
продолжает session, которую сервер открыл без обмена (trust, peer, GSS, SSPI).
Target role хранит пароль как SCRAM, `pg_hba` даёт ей `scram-sha-256`, иначе
connect — `503 connection`. Находки и решение —
[s12-target-auth.md](../s12-target-auth.md).

| Угроза | Контроль | Проверка |
|---|---|---|
| Сервер под контролем admin (сертификат из `system` store, локальный listener) просит пароль открытым текстом или md5 и получает secret или значение `env` | Пароль не покидает API: сервер получает только доказательство SCRAM | Cleartext и md5 в service test, grant audit и lease — `TargetConnectionFailed`, double не получил ничего |
| Connection на кластер host с trust или peer открывает `assist` под identity процесса API | Session без обмена SCRAM не продолжается | Trust в трёх точках connect и create admin — отказ, `503 connection.failed`, строки нет |
| Ложный отказ настоящему серверу | SCRAM — default PostgreSQL 14+ | Connection test к PostgreSQL 16 тестового кластера проходит |

Остаточный риск: сервер, которому отдан обмен SCRAM, может подбирать слабый
пароль offline, поэтому смена host или port без secret и имя переменной `env`
без префикса закрыты отдельно (S12-TARGET-06, ниже); процесс, занявший
локальный socket или порт со слабым `sslmode`, видит данные session, но не
пароль.

Срез S12-TARGET-06 — `api/tests/test_target_env_s12.py`: `env` secret называет
только `SQLPLUS_TARGET_PASSWORD_[A-Z0-9_]+` не длиннее 128 символов. Create и
PATCH с другим именем — `400 request.invalid` без записи и без имени в ответе;
строка, сохранённая раньше с другим именем, отказывает `SecretsUnavailable` до
чтения окружения, а триггер `connection_env_var_trg` (ревизия `0003`) не даёт
записать такое имя в обход API. PATCH, который меняет host или port без
secret, — `400 connection.secret_required`: сохранённый пароль не уходит на
новый endpoint. Находки и решение — [s12-target-env.md](../s12-target-env.md).

| Угроза | Контроль | Проверка |
|---|---|---|
| Admin называет переменную процесса API (`SQLPLUS_SECRET_KEY`, `SQLPLUS_DATABASE_URL`, `PGPASSWORD`) и получает её значение паролем target | Имя только с префиксом `SQLPLUS_TARGET_PASSWORD_`, `fullmatch`, ≤128 | 13 чужих имён в create и PATCH — `400`, строка не изменена; самое длинное допустимое имя принято |
| Строка со старым именем открывает переменную | Проверка имени в `resolve_password` до `os.environ`; триггер в БД | Окружение не прочитано, target не получил connect; test и audit — `503 secrets.unavailable`; INSERT и перезапись `secret_payload` в обход API — `23514` |
| PATCH host или port уводит сохранённый пароль на сервер admin | Новый endpoint только вместе с secret | 5 тел PATCH — `400` без записи и connect; те же значения — `200`, снимок audit сохранён |

Остаточный риск: admin может назвать любую переменную с префиксом в новой
connection на свой host. Такой сервер получает только обмен SCRAM
(S12-TARGET-05) и может подбирать слабый пароль offline, поэтому пароли target
в переменных — длинные случайные. Имя переменной — не secret.

Источники истины: `ARCHITECTURE.md` §§3.1, 4, 5, 7, 9–11;
`DATA_MODEL.md`; `EXEC_PIPELINE.md`; `API.md`; принятые решения проходов 1–3
в `reviews/REVIEW_sol.md`. Формы таблиц и ограничения БД определяет
`DATA_MODEL.md`, HTTP status и `error_class` — `API.md`, порядок исполнения и
streaming — `EXEC_PIPELINE.md`. При обнаружении расхождения реализация должна
остановиться fail-closed до исправления контрактов.

Слова «должен», «только» и «запрещено» нормативны. Номер теста ниже остаётся
стабильным при переносе проверки между test modules.

## 1. Область и защищаемые активы

### 1.1 Активы

| Актив | Требуемое свойство |
|---|---|
| Данные target PostgreSQL, включая `pii` и `secret` | Конфиденциальность по зоне подключения и disclosure policy; целостность через минимальные grants и `BEGIN READ ONLY` |
| Пароли target, `extension.auth_ref`, master keys и keyring backup | Никогда не раскрывать через API, UI, export или logs; шифровать authenticated envelope; восстанавливать вместе с keyring |
| Пароли пользователей, session/CSRF/reset tokens | Хранить только предусмотренные hash/signature; предотвращать replay, fixation и межсессионное использование |
| `report_draft`, sealed revisions, links, ACL и publication history | Авторизованные изменения, optimistic locking draft и report ACL с `expected_entries`, immutable sealed aggregate и append-only events |
| `assist`, `run` journal, trace и retention metadata | Целостность аудита, fail-closed до обращения к target, доступ к общему журналу только admin |
| SQL, параметры и metadata отчёта | Не допускать подмену; не считать validator sandbox; не раскрывать значения параметров в logs |
| Доступность API, target pools и отдельных зон | Ограниченные body, budgets, очередь, concurrency, deadline, cancellation и reaper |
| Обмен с внешним NL service | Передавать только явно разрешённый контекст; не раскрывать browser/connection secrets; не доверять ответу |

PUT report ACL защищает от потерянного изменения каждый клиент, передающий
`expected_entries`: отдельное чтение под блокировкой report после повторной
проверки can_manage_acl сравнивает только principals и шесть прав.
Устаревший список даёт 409 `acl.changed` без записи; manager, лишённый права
до получения блокировки, получает 403 `denied`, а не `acl.changed`. UI всегда передаёт
исходный ACL из GET/последнего успешного PUT. Поле optional для совместимости:
клиенты без него остаются unconditional и этой защитой не покрыты.
Display name, active flag и ACL другого report не являются версией ACL.

### 1.2 Акторы и уровень доверия

| Актор | Возможности и граница доверия |
|---|---|
| Anonymous | Полностью недоверенный; имеет доступ только к login, password reset и health routes по `API.md` |
| Viewer | Аутентифицирован, но видит и исполняет только published reports с эффективным `report_acl.can_view`; PII требует отдельного `can_view_pii` |
| Author | Привилегированный data principal внутри каждого разрешённого connection; может конструировать любые допустимые SELECT, joins, inference и тяжёлые вычисления и вызывать функции роли target |
| Admin | Управляет users, connections, ACL, extensions, journal и retention; роль admin не обходит report/connection ACL там, где endpoint contract применяет соответствующий guard |
| Operator | Имеет host/DB/process access, управляет deploy и keyring. Это доверенная эксплуатационная роль: приложение не защищает plaintext в памяти или master key от злонамеренного host operator |
| External NL service | Внешний и недоверенный upstream; может быть скомпрометирован, недоступен или вернуть вредоносный текст/SQL |

Author не является обычным viewer с редактором. Выдача `connection_acl.can_use`
означает доверие ко всем данным и функциям, доступным target role в этой зоне.
SQL validator снижает риск ошибки, но не сужает полномочия этой роли.

### 1.3 Допущения границы

- Browser, URL, request body и все upstream responses недоверенны.
- `assist` и target PostgreSQL — разные security domains. Успешная проверка
  `assist` не заменяет target grants, а доступ target не даёт доступ к
  `assist`.
- В production browser обращается к API по HTTPS через доверенный ingress.
  HSTS применяется только в production. Защита host от доверенного operator и
  физический доступ находятся вне application boundary.
- Удалённый target допускает только `sslmode=verify-full` с якорем
  `SQLPLUS_TARGET_SSLROOTCERT` (S12-TARGET-01). Слабые режимы остаются для
  `localhost`, loopback IP и каталога Unix socket: такой трафик не покидает
  host, а его подмена — уровень доверенного operator; `localhost` должен
  разрешаться в loopback. UI показывает configured `sslmode` и grant audit.
  Ротация: CA — замена файла (читается при каждом physical connect), пароль —
  PATCH secret (commit, затем invalidation pool), `env` provider —
  перезапуск процесса.
- Target login — только SCRAM-SHA-256 (S12-TARGET-05): пароль target не
  уходит серверу ни открытым текстом, ни как md5, а сервер, который пускает
  без обмена (trust, peer), session не получает. Поэтому connection на
  `assist` или другой кластер host не открывает их под identity процесса API.
- Grant audit — снимок прав target role на `checked_at`, а не enforcement
  (S12-TARGET-03). Права на объекты PostgreSQL проверяет на каждом
  statement; отзыв логина (NOLOGIN, REVOKE CONNECT, VALID UNTIL, новый пароль,
  pg_hba) действует только на новые sessions, а lease не выдаётся на pooled
  session старше часа. Сразу отключить SQLplus от target — deactivate
  connection или `pg_terminate_backend` sessions его роли.
- Реальная NL integration не входит в v1 release gate. Включение X1 в
  production до закрытия egress/SSRF/TLS пунктов S12 является принятием
  отдельного риска.

## 2. Trust boundaries и потоки данных

```mermaid
flowchart LR
    B[Browser\nanonymous / viewer / author / admin]

    subgraph APP[SQLplus application boundary]
        A[API + guards + executor]
    end

    subgraph CONTROL[Control-plane boundary]
        M[(assist PostgreSQL)]
    end

    subgraph ZONE[Connection data zone]
        T[(Target PostgreSQL)]
    end

    subgraph EXTERNAL[External service boundary]
        N[NL service]
    end

    B <-->|B1 HTTPS + cookie + CSRF / JSON, NDJSON, CSV| A
    A <-->|B2 control data, ACL, run journal| M
    A <-->|B3 connection credential, bind values / rows| T
    A <-->|B4 explicit NL request / untrusted suggestion| N
```

| Boundary | Данные наружу | Обязательные controls |
|---|---|---|
| B1 Browser ↔ API | Cookie/CSRF и request DTO внутрь; masked JSON/NDJSON/CSV наружу | Session guard, CSRF binding, role/ACL order, strict DTO, safe errors, CSP/HSTS, disclosure policy |
| B2 API ↔ `assist` | Identity, ACL, encrypted envelopes, metadata, hashes, run outcomes | Отдельная DB, schema constraints, transactions, immutable triggers, fail-closed commit до target, retention |
| B3 API ↔ target PostgreSQL | Credential и adapted bind values внутрь; descriptor/rows наружу | Connection zone ACL, grant audit, minimal grants, `BEGIN READ ONLY`, budgets, wrapper masking, cancellation |
| B4 API ↔ NL service | Явный question и разрешённый draft context; typed suggestion обратно | Author/admin guard, optional `can_edit`, enabled registry entry, bounded timeout, secret stripping, no automatic save/execute |

Ни Browser, ни NL service не соединяются с `assist` или target напрямую через
SQLplus. Любой новый обход этих четырёх потоков требует обновления этого
документа и review до реализации.

## 3. STRIDE

### 3.1 B1 — Browser ↔ API

| STRIDE | Угроза | Control и источник | Остаточный риск | Проверки |
|---|---|---|---|---|
| Spoofing | Украденная или зафиксированная cookie выдаёт себя за user | Opaque rotating session, hash в БД, idle/absolute expiry, revoke; `ARCHITECTURE.md` §7, `API.md` «Session, CSRF…» | Компрометация browser/host до expiry; bearer cookie нельзя отличить от владельца | SEC-S2B-01, SEC-S2B-03, SEC-S2B-04 |
| Tampering | Подмена body, CSRF, cursor, sort, link/target или optimistic version | Strict DTO/duplicate-key rejection, session-bound CSRF, allowlists, immutable link lookup, version checks; report ACL: сравнение `expected_entries` под report lock; `API.md` «Конвенции», `EXEC_PIPELINE.md` §§2–5 | Скомпрометированный author действует в пределах своей зоны; report ACL без optional precondition остаётся unconditional | SEC-S2B-06, SEC-S3A-01, SEC-S4A-02, SEC-S8-01; report ACL — сценарии «ACL1 — …» в `docs/specs/publication.md` |
| Repudiation | User отрицает изменение или запуск | Response/structured log `trace_id`, actor IDs, `publication_event`, `run`; `DATA_MODEL.md` «Run state machine» | Host operator может изменить внешние logs; tamper-evident log store не входит в v1 | SEC-S4B-05, SEC-S10-03 |
| Information disclosure | ACL bypass, raw PII/secret в response, URL, error, cache или DOM | Guard order, uniform disclosure, safe envelope, no sensitive links/URL; `ARCHITECTURE.md` §§4.2, 5, 7 | Browser с законным raw PII может сохранить его вне SQLplus | SEC-S6-01, SEC-S6-02, SEC-S9-02 |
| Denial of service | Большое body, тяжёлый SQL, очередь или lockout abuse | Request caps, per-user/connection limits, timeout, queue, row/byte/cell caps; `EXEC_PIPELINE.md` §§4.3, 6–9 | Распределённый flood и намеренный lockout требуют ingress controls | SEC-S2B-02, SEC-S3B-03, SEC-S3B-04 |
| Elevation of privilege | Role admin/author или ACL flag подменяет другое право | Строгий guard order; независимые ACL flags; admin не обходит report/connection ACL | Ошибка выдачи ACL остаётся административным риском | SEC-S2C-01, SEC-S4B-01, SEC-S4B-02 |

### 3.2 B2 — API ↔ `assist`

| STRIDE | Угроза | Control и источник | Остаточный риск | Проверки |
|---|---|---|---|---|
| Spoofing | Подмена principal/session или reset token | Token/CSRF hashes, active user lookup, signed one-time reset, common guard order; `DATA_MODEL.md` §Identity, `API.md` §Auth | DB/host operator доверен и может менять identity rows | SEC-S2B-05, SEC-S2B-08 |
| Tampering | Перезапись sealed revision, terminal run или publication history | FK/CHECK, immutable triggers, conditional terminal update, append-only event; `DATA_MODEL.md` | Прямой superuser остаётся вне application control | SEC-S3B-09, SEC-S4B-06 |
| Repudiation | Target execution произошёл без audit row | Commit `run=running` до target; потерянное подтверждение разрешается lookup; `EXEC_PIPELINE.md` §11 | Pre-run auth reject есть только в structured log | SEC-S3B-01, SEC-S10-02 |
| Information disclosure | Backup или admin API раскрывает secret/token/PII metadata | AEAD envelope, separate keyring, write-only DTO, admin response allowlists, retention | Backup вместе с keyring раскрывается доверенному operator | SEC-S2C-05, SEC-S2C-06, SEC-S2C-08, SEC-S10-04 |
| Denial of service | `assist` недоступен, journal/purge блокирует работу | Fail-closed без target access; bounded purge с `SKIP LOCKED`; readiness | Недоступный `assist` останавливает все новые runs по дизайну | SEC-S3B-01, SEC-S10-03 |
| Elevation of privilege | Admin namespace или ACL replacement оставляет неконтролируемого principal | Admin role gate, exact-one principal constraints, запрет удалить последний effective `can_manage_acl` | Malicious legitimate admin остаётся доверенным control-plane actor | SEC-S4B-03, SEC-S10-01 |

### 3.3 B3 — API ↔ target PostgreSQL

| STRIDE | Угроза | Control и источник | Остаточный риск | Проверки |
|---|---|---|---|---|
| Spoofing | Подмена удалённого target или DNS/TLS downgrade | Удалённый host только `verify-full` по `SQLPLUS_TARGET_SSLROOTCERT`, явный TLS profile без PG* окружения, вход только SCRAM-SHA-256, bounded connection test и видимый grant audit | `system` доверяет каждому CA системного store; CRL не проверяется; локальный target со слабым режимом доверяет host | SEC-S2C-03, S12-TARGET-01, S12-TARGET-05 |
| Tampering | DML/DDL, data-modifying CTE или side-effect function | Recursive AST rejection, minimal grants, revoked function EXECUTE/TEMP, всегда `BEGIN READ ONLY`; `ARCHITECTURE.md` §§4.1, 7 | READ ONLY не блокирует все внешние side effects; доступная функция остаётся полномочием author | SEC-S3A-01, SEC-S3A-03, SEC-S3B-02 |
| Repudiation | Target query не связан с user/revision/SQL | `run` хранит user, revision/draft, connection, `params_hash`, `sql_hash`, budget и outcome | `params_hash` доказывает равенство запроса, но не раскрывает его для расследования | SEC-S3B-07, SEC-S10-02 |
| Information disclosure | Author исследует данные зоны; viewer получает raw masked column | `connection_acl`, separate roles/zones, report ACL, wrapper mask до serialization | Author с `can_use` намеренно имеет все SELECT/EXECUTE полномочия роли | SEC-S2C-07, SEC-S3B-06 |
| Denial of service | Heavy query, lock, huge cell, starvation | Deadlines/GUC, `cell_cap`, row/byte caps, FIFO queue, user/connection concurrency, cancel/reset | Target может исчерпать ресурсы до срабатывания server limit; измеряется S1b/S13 | SEC-S3B-03, SEC-S3B-04, SEC-S3B-08 |
| Elevation of privilege | SQL identifier/sort injection или избыточный target grant | `psycopg.sql.Identifier`, enum sort, bind values, grant audit and warnings | Grant audit — snapshot на `checked_at` и предупреждение, не enforcement; отзыв логина на target доходит до pool не позже чем через час | SEC-S2C-04, SEC-S3A-02, S12-TARGET-03 |

### 3.4 B4 — API ↔ external NL service и application components

| STRIDE | Угроза | Control и источник | Остаточный риск | Проверки |
|---|---|---|---|---|
| Spoofing | Подмена upstream, DNS rebinding или redirect на internal service | Admin-configured registry, disabled by default, bounded route; `ARCHITECTURE.md` §9 | `base_url` допускает HTTP и не задаёт SSRF/redirect policy; обязательный вопрос S12 | SEC-X1-03, S12-NL-01 |
| Tampering | Upstream возвращает вредоносный SQL/HTML или меняет draft | Typed response считается untrusted; suggestion не сохраняется и не исполняется автоматически | User может осознанно сохранить вредоносный SQL как privileged author | SEC-X1-04 |
| Repudiation | Нельзя связать outbound request с user | `trace_id`, optional `run(kind=ext)`, safe upstream outcome | Внешний service ведёт собственный audit вне SQLplus | SEC-X1-03 |
| Information disclosure | Уходят cookies, CSRF, connection secret, rows или чужой draft | Explicit outbound allowlist; optional context требует `can_edit`; `auth_ref` write-only и не логируется | Текст, который author сам вводит в question, передаётся upstream | SEC-X1-02, SEC-X1-03 |
| Denial of service | Disabled/down upstream ломает core или держит worker | Extension timeout/failure class, isolation от readiness и core routes | Массовые разрешённые calls требуют S13/S12 load review | SEC-S10-05, SEC-X1-05 |
| Elevation of privilege | Viewer использует proxy или suggestion исполняется с target role | Route author/admin only; report context needs `can_edit`; normal preview/publish guards remain | External service не является security principal и не получает SQLplus ACL | SEC-X1-01, SEC-X1-04 |
| Information disclosure | Application logs/browser headers раскрывают credentials или values | Structured-log denylist, CSP без inline, HSTS in prod, no raw error propagation | Supply-chain и browser extension compromise остаются вне process controls | SEC-S2B-07, SEC-S6-04, SEC-S10-06 |

## 4. Security-инварианты

| ID | Нормативный инвариант | Основной enforcement | Минимальные проверки |
|---|---|---|---|
| SI-01 | Author с `connection_acl.can_use` считается privileged data principal: validator не является sandbox, а доступ включает любой SELECT, joins, inference, тяжёлые вычисления и функции target role | Назначение ролей/ACL и явное предупреждение в author/admin UI | SEC-S2C-07, SEC-S3A-01 |
| SI-02 | `connection` — зона данных. Report permission и `connection_acl.can_use` независимы; role admin не обходит каждый ACL там, где endpoint contract его требует. Published run требует `can_view`, но не `can_use` | Guard order из `API.md`; `connection_acl`/`report_acl` | SEC-S2C-01, SEC-S4B-01, SEC-S4B-02 |
| SI-03 | Target role получает минимальные `CONNECT`, `USAGE`, `SELECT`; `TEMP` и default `EXECUTE` на user functions отозваны. Grant audit перечисляет effective grants и flags; write capability даёт видимое warning, но не ложный reject | Provisioning, connection create/audit endpoint, `grant_audit` | SEC-S2C-03, SEC-S2C-04 |
| SI-04 | Каждая target transaction начинается `BEGIN READ ONLY`, но это только defense in depth и не доказательство отсутствия side effects | Executor и negative function fixtures | SEC-S3B-02 |
| SI-05 | Каждый run ограничен общим deadline, statement/lock/idle timeout, row/byte/cell caps, per-user и per-connection concurrency и bounded queue; client override может только уменьшить budget | Executor/admission contracts | SEC-S3B-03, SEC-S3B-04, SEC-S3B-05, SEC-S3B-08 |
| SI-06 | Disclosure policy одинакова для view, preview, drill и export: `secret` всегда `***`; `pii` raw только при effective `can_view_pii`, включая privileged author preview | Immutable column metadata, report ACL, shared wrapper/serializer | SEC-S3B-06, SEC-S6-01, SEC-S7-01, SEC-S9-02 |
| SI-07 | Masking и type-specific wire bound выполняются server-side в SELECT wrapper до передачи variable-width value в psycopg; Python затем применяет точный UTF-8 `cell_cap`, JSON/CSV serialization и `byte_cap`. Raw masked или unbounded value не попадает в process output, errors или links | `EXEC_PIPELINE.md` §§5, 7, 13 | SEC-S3B-05, SEC-S3B-06, SEC-S9-03 |
| SI-08 | `pii`/`secret` column не может быть `is_link_trigger` или source в `LinkSpec.mapping`; raw sensitive value не входит в URL, breadcrumb, history или link params. В v1 parameter `sensitivity` только `none` | DB CHECK, draft/seal validation, frontend URL serializer | SEC-S4A-03, SEC-S6-02, SEC-S8-04 |
| SI-09 | User password хранится как Argon2id hash; password/hash не возвращается и не логируется. Пять неверных attempts атомарно ставят lock на 15 минут; запрос во время lock не проверяет password и отвечает тем же `401 unauthenticated`, что неверный password и неизвестный login (S12-AUTH-01) | `app_user`, auth transaction, safe error envelope | SEC-S2B-02, SEC-S2B-07 |
| SI-10 | Login всегда создаёт новые session и CSRF secrets из CSPRNG и не переиспользует предъявленную cookie. В БД находятся только 32-byte SHA-256 hashes. Idle TTL v1 — 30 минут, absolute TTL — 12 часов; absolute expiry не продлевается | Auth service и `session` constraints | SEC-S2B-01, SEC-S2B-03 |
| SI-11 | Active session требует `revoked_at IS NULL`, active user и текущее время строго раньше обоих expiry. Logout, logout-all, password change/reset, role change и deactivation отзывают предусмотренные sessions; reactivation их не восстанавливает | Общая session guard и атомарные identity transactions | SEC-S2B-03, SEC-S2B-04, SEC-S2B-05 |
| SI-12 | CSRF token привязан к одной session, хранится только как hash и нужен на всех authenticated POST/PUT/PATCH/DELETE, кроме public login/reset. CSRF проверяется до role/resource ACL; `GET /auth/csrf` меняет только CSRF secret | Guard middleware | SEC-S2B-06 |
| SI-13 | Cookie `__Host-sqlplus_session` имеет exact attributes `HttpOnly; Secure; SameSite=Lax; Path=/`; server читает её по точному имени и не принимает двух значений; auth responses и logs не содержат raw cookie вне `Set-Cookie` | HTTP middleware, разбор `Cookie` в session stage и log redaction | SEC-S2B-07, S12-WEB-01 |
| SI-14 | Connection secret и non-null `extension.auth_ref` хранятся только как exact versioned AES-256-GCM envelope; `env` хранит только exact `env_var` reference на переменную `SQLPLUS_TARGET_PASSWORD_[A-Z0-9_]+` (S12-TARGET-06). Plaintext живёт только во время request/CLI processing; все формы write-only | DTO allowlists, model CHECK, триггер `connection_env_var_trg`, AEAD с row-bound AAD | SEC-S2C-05, SEC-S10-04, S12-TARGET-06 |
| SI-15 | `secrets rotate` работает offline под exclusive maintenance lock и атомарно перешифровывает все local envelopes с новыми nonces. Ошибка откатывает всё; key value не попадает в argv/output. Backup `assist` без соответствующего versioned keyring непригоден | CLI contract и restore rehearsal | SEC-S2C-06, SEC-S2C-08 |
| SI-16 | Первый admin создаётся только `sqlplus admin create`; password reset token одноразовый; `sqlplus sessions revoke-all` доступен operator для incident response и гасит все выданные reset links. Публичного HTTP bootstrap нет | CLI и отсутствие route | SEC-S2B-08 |
| SI-17 | Structured logs используют allowlist и никогда не содержат passwords/hashes, session/CSRF/reset tokens, Cookie/authorization headers, secret/auth envelopes, key/env values, raw SQL, parameter values, result cells, NL question/answer или raw target errors. `run` хранит только `params_hash` | Shared logging/filter middleware и grep с уникальными sentinels | SEC-S2C-05, SEC-S3B-07, SEC-X1-03 |
| SI-18 | Target не вызывается до commit `run=running`; недоступный `assist` даёт fail-closed 503. Run journal доступен только admin, кроме собственного `GET /runs/{trace_id}`; retention удаляет только terminal runs и expired sessions по контракту | Executor ordering, owner/admin guard, purge predicates | SEC-S3B-01, SEC-S10-02, SEC-S10-03 |
| SI-19 | Production responses задают CSP без inline execution и HSTS; CI выполняет dependency/license audit и создаёт SBOM. Security headers не ослабляются для admin/author pages | HTTP/frontend config и CI gate | SEC-S6-04, SEC-S10-06 |
| SI-20 | NL service недоверен: route разрешён только author/admin, draft context требует `can_edit`, outbound payload минимален, upstream response не сохраняется/не исполняется автоматически, failure не влияет на core/readiness | Extension proxy allowlist и обычные authoring guards | SEC-S10-05, SEC-X1-01–SEC-X1-05 |
| SI-21 | Per-user RLS и tenant isolation отсутствуют в v1 и не могут упоминаться как control. Изоляция author обеспечивается только отдельными target roles/connections; viewer — report/disclosure ACL | Scope gate и architecture review | SEC-S2C-07, SEC-S4B-02 |

## 5. Auth и session state machine

### 5.1 Login lockout

1. Для active, unlocked user attempt засчитывается до проверки password:
   короткая transaction под `FOR UPDATE` на строке user увеличивает
   `failed_attempts`, пятая также задаёт `locked_until=now+15 minutes`.
   Argon2id выполняется после commit — без блокировки строки и без
   удержанного соединения с `assist`.
2. Верный password создаёт session во второй transaction под `FOR UPDATE`,
   только если проверенный hash всё ещё текущий и user active; та же
   transaction сбрасывает `failed_attempts` и `locked_until`. Смена password
   или деактивация во время проверки дают `401` без session.
3. Неизвестный login, inactive user и любой login до `locked_until` ничего не
   меняют, выполняют одну dummy-проверку Argon2id и отвечают тем же
   `401 unauthenticated`, что неверный password: тело совпадает с точностью
   до `trace_id` и не отражает login. Верный password во время lock тоже не
   проверяется. Класса `423 locked` в контракте нет.
4. Соревнующиеся attempts сериализуются только на коротком счёте, поэтому
   параллельные запросы не обходят lockout: за одно окно проверяется не больше
   пяти passwords. Цена — верная attempt засчитана, пока её session не
   сбросит счётчик: шесть и более одновременных входов одного user (меньше
   при уже накопленных неудачах) могут поставить lock, и attempts после него
   получат `401`.

Решение S12-AUTH-01 (2026-10-24, решение оркестратора по делегированию
владельца) — единый ответ вместо `423`. До S12 известный login под lock
отвечал `423`, неизвестный — `401`: пять неверных attempts раскрывали
существование login. Вдобавок Argon2id шёл под `FOR UPDATE`, поэтому
параллельные attempts на известный login выстраивались в очередь, а на
неизвестный — нет. О lock user узнаёт из общего текста ошибки входа
(`auth.invalid`); admin видит «Блокировка до» в `/admin/users`, reset link
снимает lock.

Замер — `api/tests/measure_auth_timing_s12.py` на iMac, in-process, без
сети; медианы в мс, Δ — относительно неизвестного login:

| Сценарий | unknown | inactive | locked | wrong |
|---|---|---|---|---|
| До, Argon2id production, 60 раундов | 45.58 | +0.78 | −42.16, `423` | +1.11 |
| До, дешёвый hasher (только БД), 60 раундов | 2.54 | +0.30 | +0.06, `423` | +0.67 |
| До, 4 параллельные attempts, 15 раундов | 175.47 | — | −165.29, `423` | +8.94 |
| После, Argon2id production, 60 раундов | 45.90 | +0.51 | +0.66 | +0.82 |
| После, дешёвый hasher (только БД), 60 раундов | 2.50 | +0.33 | +0.34 | +0.57 |
| После, 4 параллельные attempts, 15 раундов | 173.03 | — | +4.42 | +5.30 |

До S12 lock выдавали и статус, и время: путь `423` пропускал Argon2id.
Очередь на строке давала пачке wrong p90 228 мс против 179 у unknown, после —
183 против 181.

Остаточные риски, принятые этим решением:

- Timing порядка миллисекунды: строка известного user блокируется и
  обновляется, commit ждёт запись WAL, а у неизвестного login строки нет.
  Разница меньше разброса p10–p90 и одиночного запроса, и пачки, но медиана
  по десяткам замеров её показывает; по сети её выделить труднее, а
  rate-limit ограничивает число замеров.
- Lockout DoS: знающий login держит его в lock пятью attempts раз в
  15 минут.
- Distributed guessing и password spraying по многим login lockout не
  останавливает.
- Засчитанные верные attempts из п. 4.

Обязательный control — ingress rate-limit на `POST /api/v1/auth/login` по
клиенту. Без него lockout не объявляется защитой от distributed password
guessing. Пример — `limit_req` в `deploy/nginx/sqlplus.conf` (S14a3b): с
одного адреса проходят первый запрос и burst 5, дальше 10 в минуту, остальные
получают HTTP 429; 1 + burst не меньше порога lockout, поэтому пять attempts
одного user доходят до API. Проверки — `api/tests/test_auth_uniform_s12.py`,
`api/tests/test_auth_session.py` и `tests/test_s14a_deploy.py`.

### 5.2 Session lifecycle

```mermaid
stateDiagram-v2
    [*] --> Absent
    Absent --> Active: successful login / new token + CSRF
    Active --> Active: accepted request / refresh idle only
    Active --> Revoked: logout, logout-all, password or role change, deactivation
    Active --> IdleExpired: now >= idle_expires_at
    Active --> AbsoluteExpired: now >= expires_at
    Active --> Active: password change / revoke old + issue new session
    Revoked --> Active: new successful login
    IdleExpired --> Active: new successful login
    AbsoluteExpired --> Active: new successful login
```

Для новой session в момент `t0`:

- `created_at=t0`, `expires_at=t0+12 hours` и никогда не продлевается;
- `last_seen_at=t0`, `idle_expires_at=min(expires_at, t0+30 minutes)`;
- после полностью принятого authenticated guard запрос атомарно задаёт
  `last_seen_at=now` и
  `idle_expires_at=min(expires_at, now+30 minutes)`;
- invalid cookie, inactive user, expired/revoked session, invalid CSRF и
  отклонённый role/resource ACL не продлевают idle window;
- expired/revoked row может храниться по retention policy, но guard никогда не
  реактивирует её.

Successful login при предъявленной старой cookie сначала отзывает её, затем
выдаёт независимые session и CSRF secrets. Password change отзывает все старые
sessions и возвращает новую текущему browser; public reset отзывает все и не
создаёт session. Role change/deactivation и `logout-all` отзывают все sessions;
обычный logout — только текущую. Reset link связана с `reset_epoch`:
deactivation и `sqlplus sessions revoke-all` поднимают его, поэтому выданные
до них ссылки не оживают после reactivation; смена роли ссылки не трогает.

Session stage читает строку session под `FOR SHARE` и отпускает её до CSRF и
role stages. Idle refresh — последний шаг принятого guard — снова берёт её
`FOR UPDATE` и повторяет решение по строке под блокировкой: revoked session,
inactive user или истёкший срок дают `401`, а у изменяющего запроса
`csrf_hash`, отличный от принятого token, — `403 csrf`. Logout, logout-all,
password change и выдача reset link повторяют ту же проверку под блокировкой
в своей transaction (выдача — после блокировки строки user): выданная
ссылка нигде не видна, поэтому запрос, принятый guard до commit
`revoke-all` или отзыва этой session, ссылку не выпускает. Поэтому revocation или ротация CSRF, закоммиченная до этой
блокировки, отказывает запросу (S12-AUTH-02).

Residual окно: запрос, чей refresh завершился до commit revocation,
дорабатывает от имени принятой identity — handler бизнес-операции, кроме
перечисленных выше, строку session повторно не блокирует. Его результат
(новый user, смена роли) виден в списке пользователей `/admin/users`, поэтому
incident response после `revoke-all` его проверяет. Запрос упорядочен по
последнему захвату строки session; окно ограничено временем handler, а долгие
run/export streams — своими budgets и session при этом не продлевают.

### 5.3 CSRF и cookie

CSRF secret имеет не меньше 256 bits entropy, передаётся только как
`csrf_token` из auth response и `X-CSRF-Token` request header и сравнивается с
`csrf_hash` именно найденной session. Token другой active session того же user
не подходит. `GET /api/v1/auth/csrf` ротирует CSRF secret текущей session, не
меняя cookie или её absolute expiry. Ротирует только запрос без
`Sec-Fetch-Site` либо с одним значением `same-origin` или `none`; другой — в
том числе cross-site навигация, которая несёт cookie `SameSite=Lax`, —
получает `403 csrf`, и token открытой вкладки остаётся (SEC-S2B-09; ревью
2026-10-24, находка 9). Остаток: browser без Fetch Metadata такой
навигацией по-прежнему ротирует token, и следующая запись вкладки получает
один `403 csrf`. Ротация, закоммиченная после CSRF stage
запроса, но до его idle refresh (у logout, logout-all, password change и
выдачи reset link — до блокировки строки session в их transaction), даёт
этому запросу `403 csrf`
без отзыва session (S12-AUTH-02).

`__Host-sqlplus_session` — host-only cookie: контракт не задаёт `Domain`,
задаёт `Path=/`, `HttpOnly`, `Secure`, `SameSite=Lax`. Префикс `__Host-`
требует того же от browser: cookie с этим именем, которую соседний subdomain
ставит на родительский domain (cookie tossing), browser не примет
(S12-WEB-01). Одного префикса мало: разбор Starlette срезает с имени Unicode
whitespace и оставляет последнее из двух значений, а Chromium 153 принимает
от соседнего subdomain имя с U+00A0 или U+0085 впереди и отправляет его
сырыми bytes. Поэтому session stage читает все поля `Cookie` сам: имя
сравнивается побайтно, вокруг имени и значения отбрасываются только SP и
HTAB, значение не раскавычивается; два значения этого имени — нет session,
`401 unauthenticated`. Остаток: nameless cookie со значением
`__Host-sqlplus_session=…` на wire не отличить от настоящей. Chromium 153 её
отвергает (RFC 6265bis); browser без этого правила при своей session даст
`401`, без неё — чужую session. Logout очищает cookie с теми же
Path/SameSite/Secure attributes. CORS credential sharing с произвольными
origins в v1 не допускается.

## 6. Disclosure, URL и logging

### 6.1 Единая матрица disclosure

| Column sensitivity | Effective `can_view_pii` | View / preview / drill / export | Link и URL |
|---|---:|---|---|
| `none` | false/true | Raw value после type normalization | Link допустим только при `is_link_trigger=true`; parameter value может быть в URL |
| `pii` | false | `***`, header `masked=true` | Link отсутствует; raw value запрещён в URL/path/breadcrumb |
| `pii` | true | Raw value, header `masked=false` | Всё равно не link trigger и не URL value |
| `secret` | false/true | Всегда `***`, header `masked=true` | Link отсутствует; raw value запрещён в URL/path/breadcrumb |

Author preview не получает исключения из таблицы. Wrapper выбирает
type-preserving NULL для masked field; serializer заменяет его строкой `***`.
Поэтому raw value не покидает target cursor, а cap считает уже безопасное wire
представление. Masked NULL отличается от настоящий SQL NULL через server-side
mask bitmap.

В v1 все report parameters имеют `sensitivity=none`. Отчёт, которому нужен
PII/secret parameter, не может быть опубликован в v1: значение нельзя просто
пометить `none`, потому что оно попадёт в shareable URL/history/access logs.

### 6.2 Structured-log allowlist

Допустимы: timestamp, severity, service/version, `trace_id`, route template
без query string, HTTP method/status, safe `message_key`, duration, count,
`user_id`, `report_id`/slug, revision/draft/connection ID, run status/class,
budget numbers и для adapter failure только column position/name и canonical
`pg_type`. CLI rotation может вывести только versions и row counts.

Запрещены целиком request/response bodies и headers, raw URL query, login
password/hash, raw session/CSRF/reset token, Cookie, secret plaintext,
ciphertext/nonce/tag, environment variable names/values, raw SQL/`bind_sql`,
parameter/default/allowed values, target rows/cells, IP/user-agent copies,
NL question/answer/suggested SQL и raw driver/database exception. Для
диагностики параметров сохраняется только `params_hash`; безопасная ошибка
может назвать parameter или column, но не значение.

Access log reverse proxy также должен логировать route/path без query string.
Это defense in depth: SI-08 всё равно запрещает чувствительные значения в URL.

#### Проверенный срез S12-AUDIT-01: HTTP logs и trace isolation

`api/tests/test_audit_adversarial_s12.py` проверяет настоящий ASGI middleware
без lifespan/БД. 16 случаев: CRLF с поддельной JSON-записью, Unicode line
separators, ANSI/NUL и SQL payload в path/query/body при HTTP 200/404/400/500.
Cookie, Authorization, User-Agent, X-Request-ID и X-Forwarded-For содержат
контрольные значения. В stdout остаётся ровно одна allowlisted JSON-запись;
значения не попадают в stdout/stderr или response. Для известного маршрута
записывается template, для неизвестного raw path отсутствует.
Входные trace headers не задают trace ответа или записи журнала.

Отдельный тест удерживает восемь запросов на барьере до одновременного входа:
каждая handler/access-запись совпадает с trace своего ответа, все trace различны.
После отдельного последовательного запроса вне-request emit не содержит trace.
Продуктовый код не менялся: существующие controls выдержали корпус.

Проверка Windows 2026-10-23: новый корпус + `test_health.py`, `test_errors.py`,
`test_security_headers_s12.py` — 46 passed, exit 0; Ruff check/format — exit 0.
Есть upstream DeprecationWarning Starlette об alias AnyIO BlockingPortal.
Граница: in-process ASGI, без production ingress, внешнего log sink,
аутентифицированных маршрутов и journal/retention races. S12-AUDIT-01 целиком
не закрыт; operator tampering и внешняя retention policy требуют отдельной проверки.

### 6.3 Ошибки, вывод процесса и старт (S12-DISC-01)

Корпус `api/tests/test_disclosure_s12.py` (2026-10-24) кладёт один sentinel
в PII column target, в значения и ключи report parameters, в сообщение
исключения, в NOTICE и WARNING target session и в malformed
`SQLPLUS_DATABASE_URL`, затем ищет его в response (body и headers), в каждой
строке `run`, в `GET /runs/{trace_id}` и в stdout/stderr процесса (захват на
уровне file descriptors).

| Угроза | Контроль | Тест |
|---|---|---|
| Ошибка target цитирует значение: `invalid input syntax for type integer: "…"` | `target_error` оставляет класс по SQLSTATE; trailer, envelope и `run` несут только `error_class` и `message_key` | View и preview — header и trailer `driver`; export до первого byte — 502 `driver`, после — partial CSV из masked rows |
| Значение parameter в ответе, `run` или логе | В `run` только `params_hash`; `invalid_parameter` называет parameter, не значение | Sentinel выбирает строки view и export; integer-параметр со строкой — `details` = `{"name": "upto"}` |
| Ключ запроса, которого нет среди parameters ревизии | Echo собственного input caller только в `details.name` (`API.md` «Error envelope»); экран отчёта такие ключи не отправляет — URL с ними отклоняется до запроса | Ключ-sentinel есть в `details.name` и больше нигде |
| Исключение после первого byte уходит в ASGI server, и тот печатает traceback с сообщением | `RunStream` сводит любое исключение к trailer `driver` (CSV — к обрыву файла) и закрывает run | `RuntimeError` с sentinel при сериализации row: view — trailer `driver`, export — файл из одного header, run `failed`/`driver` |
| NOTICE или WARNING target session в stderr процесса | psycopg заменяет notice processor libpq, который печатает в stderr; SQLplus не регистрирует notice handler | `DO` с `RAISE NOTICE` и `RAISE WARNING` на pooled connection: handler теста видит оба сообщения, stdout/stderr — нет |
| Malformed `SQLPLUS_DATABASE_URL`: ошибка разбора libpq цитирует token, в том числе password (`invalid percent-encoded token: "…"`), и `serve` печатал её в traceback старта | `load_settings` проверяет строку разбором libpq до pool и до любой CLI-команды: одна stderr-строка с именем и формой; `alembic/env.py` так же отказывает в key=value строке | URI с неверным percent-encoding в password, key=value с неизвестной опцией, без `=` и с незакрытой кавычкой: `SettingsError` без cause, `serve` — exit 1 и одна строка, alembic — `RuntimeError` того же текста |

Исправлен только последний случай; остальные строки подтверждают
существующие controls. Например, password `50%off` без percent-encoding в
URI до среза целиком попадал в traceback `serve` вместе с текстом libpq.

Границы:

- `alembic upgrade head` печатает ошибку connect psycopg и SQLAlchemy: host,
  port и user. Не закодированный `@` в password URI libpq и SQLAlchemy
  считают концом credentials: остаток password попадает в host такой ошибки,
  а после следующего `:` — в port. Процесс api ошибку connect не печатает:
  loggers psycopg заглушены, ready отвечает `unavailable`.
- Partial CSV — штатный исход обрыва после первого byte (`API.md` export);
  его строки уже masked.
- Drill идёт через тот же `open_run_stream` и `RunStream`; отдельного
  drill-случая в корпусе нет.
- Accessibility tree, DOM, query cache и storage браузера — §6.4; cache
  headers ответов API — S12-WEB-01.

### 6.4 Вкладка после конца session (S12-DISC-01b)

Спека `web/tests/disclosure-browser.spec.ts` (2026-10-26) кладёт sentinel в
колонки `none`, `pii` и `secret` двух связанных отчётов. Читатель без
`can_view_pii` открывает их, экспортирует и проходит drill. Затем session
кончается, и во вкладку входит читатель без прав на оба отчёта. Ищется всё,
что читает script или assistive technology: DOM с атрибутами и значениями
полей, accessibility tree, адреса с декодированным state, title,
`history.state` и storage origin.

| Угроза | Контроль | Тест |
|---|---|---|
| Raw pii или secret на странице читателя без `can_view_pii` | §6.1: serializer отдаёт `***`; приложение ничего не пишет в storage, кроме темы | View, export и drill: `***` в ячейках и в accessibility tree; raw нет во вкладке, в ответах run и drill и в CSV |
| Следующий читатель вкладки получает страницу прежнего из кэша router без запроса к серверу: Back, Forward, redirect после 401, preload | Каждый конец session ведёт на `/login`; при его показе `web/src/router.tsx` сбрасывает матчи router, queries, блок drill и notice отката | Back после logout, Forward после logout-all, вход после 401: GET отчёта `403`, ни одного run, drill и export; на экране входа и в каталоге нет ничего от прежнего |
| `redirect` после 401 теряет адрес или ведёт на отклоняемый state | На `/login` уводит только первый 401 одного момента; `stringifySearch` пишет текст state, прочитанный из URL, обратно как пришёл | `redirect` после 401 — адрес цели drill; тест кодека в `report-state.spec.ts` |

Исправлены вторая и третья строки; первую корпус подтвердил без
исправлений.

Границы:

- Адрес прежнего читателя остаётся в `redirect` экрана входа и в history
  вкладки. Значения в нём — только колонок `none` (SI-08), ответ по нему даёт
  сервер под новой session.
- Редактор с несохранёнными изменениями спрашивает подтверждение и при уходе
  на `/login`. Если автор откажется, вкладка останется в редакторе с его
  текстом, хотя session на сервере уже закрыта.
- Вкладки одного origin делят cookie session; скачанный CSV — файл
  пользователя вне вкладки, его строки уже masked.

Находки и решение — [s12-disclosure-web.md](../s12-disclosure-web.md).

## 7. Каталог отрицательных проверок

Обозначение `—` в колонке class означает отсутствие error envelope. Для
ошибки после NDJSON header ожидается HTTP 200 и указанный
`trailer.error.error_class`. При client disconnect HTTP response отсутствует;
проверка использует сохранённый `RunStatus`. CLI/DB проверки явно помечены
`HTTP n/a`, но всё равно имеют наблюдаемый exit/status.

Каждый ACL-negative выполняется вместе с положительным control: та же session,
валидный CSRF, body и resource, изменено только проверяемое permission. Иначе
403 не доказывает нужный guard.

### 7.0 Когда проверка становится обязательной

Префикс ID обозначает владельца инварианта. HTTP-сценарий становится
обязательным после появления используемого API; ранний слайс проверяет
свою зависимость на реальных данных `assist`. Полный HTTP control нельзя
заменить ожидаемым 404 или заглушкой успешного executor.

| ID / часть сценария | Раннее доказательство | Полный сценарий |
|---|---|---|
| SEC-S2B-06 | S2b: свой/чужой/отсутствующий CSRF на существующем auth mutator, с успешным control | S4a: порядок CSRF, report ACL и connection ACL на draft save |
| SEC-S2C-01, SEC-S2C-02 | S2c: зависимость `can_use` с разрешением/отказом на реальных ACL; target не вызывается при отказе | S4a: HTTP save/preview и role/resource/connection guard order |
| SEC-S2C-07 | S2c: независимые connection ACL зон A/B | S4a: успешный preview canary в A, отказ без обращения к B |
| SEC-S2C-05: connection | S2c: connection CRUD/test и отсутствие secret в ответах/логах | S2c |
| SEC-S2C-05: extension | S2c: общий secret codec на fixture envelope, HTTP n/a | S10: extension CRUD и отсутствие secret в ответах/логах |

S2b проверяет password/role/activity revocation через существующий auth API
и сервисную операцию изменения user; полный admin user HTTP-сценарий
SEC-S2B-05/07 (PATCH, reset-link) повторяется в S10. Эта таблица устраняет
опережающие требования F-S0a-16, сохраняя IDs и оба controls.

### 7.1 S2b — auth и sessions

| ID | Предусловие | Действие | Ожидаемый HTTP status + `error_class` | Покрывает |
|---|---|---|---|---|
| SEC-S2B-01 | Browser имеет attacker-fixed cookie; harness захватывает выданные session и CSRF secrets | Выполнить успешный login, получить `/auth/csrf`, затем вызвать `/auth/me` с новой и старой cookie и проверить session row | Login, CSRF и новая cookie: 200/—; старая cookie: 401/`unauthenticated`; выданные secrets различны и отсутствуют в БД; `token_hash`/`csrf_hash` имеют по 32 bytes и равны SHA-256 соответствующих выданных secrets | SI-10 |
| SEC-S2B-02 | Active unlocked user с известным password sentinel, controllable clock | Проверить stored password hash; пять раз ввести неверный password, затем шестой раз до и после 15 минут | `password_hash` — валидный Argon2id encoding, verifier принимает sentinel, но raw sentinel в row отсутствует; первые пять requests 401/`unauthenticated`; во время lock правильный password — тот же 401/`unauthenticated` без session (S12-AUTH-01; до S12 — 423/`locked`); после окна правильный login 200/— | SI-09 |
| SEC-S2B-03 | Session создана при frozen clock | Проверить границы `idle_expires_at` и `expires_at`, включая idle refresh перед absolute limit | До границы 200/—; при `now >=` любой границы 401/`unauthenticated`; absolute expiry не сдвинут | SI-10, SI-11 |
| SEC-S2B-04 | У user несколько active sessions | Выполнить logout и отдельно logout-all, затем использовать отозванные cookies | Mutator 204/—; каждая отозванная cookie 401/`unauthenticated` | SI-11 |
| SEC-S2B-05 | У user несколько sessions и reset links | Table-driven выполнить password change, successful reset, role change, deactivation и reactivation | Password change, role change и active-state PATCH: 200/—; reset: 204/—; старые cookies 401/`unauthenticated`; used reset token 400/`invalid_request`; reactivation не оживляет cookie | SI-11, SI-16 |
| SEC-S2B-06 | Существующий report; author без `can_edit` имеет две active sessions с разными CSRF; отдельный control author имеет `can_edit` и connection `can_use` | Вызвать `PUT /api/v1/reports/{slug}/draft` с valid `PutDraftRequest`: без token, с token другой session, со своим token и отдельно как authorized control | Без/с чужим token — 403/`csrf`, report, `report_acl` и connection lookup не вызваны; свой token без `can_edit` — 403/`denied`, report/ACL lookup вызван, connection lookup не вызван; authorized control — 200/— | SI-12 |
| SEC-S2B-07 | Sentinels в password, cookie, CSRF и reset token | Выполнить login, CSRF rotation, reset-link issue/reset, password change и logout; проверить responses, `Set-Cookie` и structured logs | Login, CSRF rotation и password change: 200/—; reset-link: 201/—; reset и logout: 204/—; cookie flags exact; sentinels отсутствуют вне разрешённых token fields/`Set-Cookie` | SI-09, SI-13, SI-17 |
| SEC-S2B-08 | Clean `assist`, затем active sessions | Попытаться bootstrap по HTTP; создать admin CLI; replay reset; выполнить global revoke CLI | HTTP bootstrap 404/`not_found`; CLI success exit 0 без secrets; replay 400/`invalid_request`; revoked cookie 401/`unauthenticated` | SI-16 |
| SEC-S2B-09 | Active session; token открытой вкладки известен | `GET /api/v1/auth/csrf` с `Sec-Fetch-Site` `cross-site`, `same-site`, в другом регистре, пустым и двумя заголовками; затем с `same-origin`, `none` и без заголовка | Первые — 403/`csrf`, `csrf_hash` не изменён, прежний token пишет; остальные — 200/— с новым token (ревью 2026-10-24, находка 9) | SI-12 |

### 7.2 S2c — connections, secrets и connection ACL

| ID | Предусловие | Действие | Ожидаемый HTTP status + `error_class` | Покрывает |
|---|---|---|---|---|
| SEC-S2C-01 | Author имеет report right, но не `can_use` на connection; control отличается только ACL | Выполнить draft save и preview на connection | Оба controls 200/—; каждый negative 403/`denied`; target connect count на negative равен 0 | SI-01, SI-02 |
| SEC-S2C-02 | Viewer и author имеют `can_use`, но только author имеет нужный role/report right | Выполнить `PUT /api/v1/reports/{slug}/draft` | Author 200/—; viewer 403/`denied`; порядок role → resource → connection сохранён | SI-02 |
| SEC-S2C-03 | Connection использует `northwind_ro` из S0b | Создать connection и повторить grant audit | Create 201/—; grant audit 200/—; `superuser=false`, `createdb=false`, `can_temp=false`, доступ только ожидаемым schemas/tables/functions | SI-03 |
| SEC-S2C-04 | Fixture role имеет write/TEMP/extra function grant | Создать connection и запустить grant audit | Create 201/—; grant audit 200/—; `write_capability_warning=true`, избыточные grants перечислены, connection не объявлен safe | SI-03 |
| SEC-S2C-05 | Уникальные sentinels во всех secret/provider forms | Create/patch/get/list/test connection и create/patch/get/list extension; проверить DB shape, responses и logs | Create: 201/—; patch/get/list/test: 200/— только с `secret_configured`/`auth_configured`; plaintext, envelope и `env_var` нигде не раскрыты | SI-14, SI-17 |
| SEC-S2C-06 | Два независимых fixtures старой key version: один с injected bad tag, второй со всеми валидными envelopes | На bad-tag fixture вызвать failing rotation; отдельно на fresh valid fixture вызвать successful `secrets rotate`; проверить old/new keys и output | HTTP n/a; bad-tag fixture: exit nonzero и все rows неизменны на старой версии; fresh valid fixture: exit 0, все rows новой версии с unique nonce, old key не decrypts; key values и secrets отсутствуют в output | SI-15 |
| SEC-S2C-07 | Author имеет `can_use` только зоны A; роль A видит отдельный canary | Preview canary в A и тот же intent в зоне B | A: 200/— и тем самым доказана широкая власть роли; B: 403/`denied`, target B не вызван | SI-01, SI-21 |
| SEC-S2C-08 | Backup `assist` содержит local envelopes; доступны отсутствующий, неверный и соответствующий versioned keyring cases | В изолированной среде восстановить один backup и запускать `secrets rotate` с каждым old-key case и новым key | HTTP n/a; без/с неверным old key exit nonzero, rows неизменны и secrets не раскрыты; с соответствующим keyring exit 0, все envelopes получают новую version и проходят контрольное decrypt | SI-15 |
| SEC-S2C-09 | В базе цели `dblink` и `postgres_fdw` в schema с `USAGE` role, TEMP отозван | Grant audit с default `EXECUTE`; после `REVOKE EXECUTE` со всех функций schema; с SECURITY DEFINER wrapper над `dblink`, выданным role; с foreign table и `SELECT` | 200/—; функции extension перечислены и `write_capability_warning=true`; без `EXECUTE` — функций нет и warning нет; wrapper — единственная функция и warning; foreign table — `SELECT` без warning (ревью 2026-10-24, находка 3) | SI-03 |
| SEC-S2C-10 | PostgreSQL 17+: role читает одну table, TEMP отозван, рядом materialized view | Grant audit без `MAINTAIN`; с `GRANT MAINTAIN` на materialized view; с членством role в `pg_maintain` | 200/—; без `MAINTAIN` — table с `SELECT` и warning нет; с grant — materialized view с `MAINTAIN` и `write_capability_warning=true`; с `pg_maintain` — `MAINTAIN` у каждой table и warning; на PostgreSQL 16 audit `MAINTAIN` не спрашивает (матрица S13) | SI-03 |

#### Срез S12-CRYPTO-01: валидация authenticated plaintext

`api/tests/test_secrets_adversarial_s12.py` независимо создаёт AES-GCM envelopes
с корректными key/AAD/tag и недопустимым содержимым. До исправления `open()`
принимал 11 случаев: duplicate keys, NaN/Infinity, overflow `1e999`, NUL и lone
surrogates. Это дефект проверки формата после аутентификации, а не обход AES-GCM:
для создания такого ciphertext нужен ключ либо иной доверенный writer.

`open()` теперь применяет общий strict JSON parser и проверяет contract JSON,
включая конечность float. Нарушение даёт только `SecretsUnavailable` без key,
plaintext или частей envelope. Валидные данные, записанные `seal()`, совместимы.
Корпус: 12 отрицательных случаев и 3 положительных независимых envelope.

Windows 2026-10-23: новый корпус, `test_secrets_codec_s2c1.py` и четыре unit-теста
из `test_secrets_repair_s2c1.py` (600 уровней, чрезмерная глубина seal/open,
циклы/shared objects) — 97 passed, exit 0. Начальный прогон нового корпуса:
11 failed / 4 passed. Есть upstream warning Starlette/AnyIO.
Новый тест проходит Ruff; в существующем `secrets.py` остался прежний UP012
на неизменённом `.encode("utf-8")` в `aad()`, общий lint этих файлов не зелёный.
На iMac 2026-10-23 после исправления выполнена PostgreSQL 16 регрессия:
`python -m pytest -q tests/test_secrets_rotate_s2c1.py tests/test_secrets_repair_s2c1.py tests/test_secrets_codec_s2c1.py tests/test_secrets_adversarial_s12.py --tb=short`
из `api/` — 114 passed, 1 upstream warning, exit 0 (8.37 s).
Текущий API скопирован в отдельный каталог; путь импортированного `secrets.py`
проверен до запуска. Использованы одноразовые тестовые базы, запущенный для
проверки собственный PG16 остановлен; runner завершился `SQLPLUS_CRYPTO_EXIT=0`.
Подтверждены успешная ротация, полный rollback при bad tag, отказ при занятом
write lock, устаревшем keyring и неподходящей изоляции, восстановление с нужным
keyring через копию базы `CREATE DATABASE ... TEMPLATE ...`.
Это не проверка файлового backup/restore или аварийного завершения процесса
посреди ротации; оба пункта закрыты следующим срезом.

#### Срез S12-CRYPTO-02: сбой посреди ротации, перенос envelope, файловый backup

`api/tests/test_secrets_recovery_s12.py`, четыре теста на PostgreSQL 16.
`secrets rotate` идёт настоящим дочерним процессом (`python -m sqlplus.cli`).
Trigger `BEFORE UPDATE` на `extension` ждёт advisory lock, который держит
тест, поэтому процесс останавливается в фазе UPDATE: все connection envelopes
уже перешифрованы в его транзакции, commit не сделан. Backend находится по
`application_name` (`PGAPPNAME`), остановка подтверждается в
`pg_stat_activity` — ожидание `Lock/advisory` на `UPDATE extension`.

- Процесс убит (`kill`, на Windows TerminateProcess): exit не 0, stdout пуст;
  после освобождения lock backend заканчивает транзакцию без commit. Все строки
  совпадают со снимком до запуска, версия 1, каждая открывается старым ключом.
  Повторный rotate тем же новым ключом — exit 0, все строки версии 2.
- Backend завершён `pg_terminate_backend` (потеря серверной сессии): exit 1 и
  одна строка `sqlplus: secrets rotate failed`, без DSN, ключей, plaintext,
  envelope и AAD; данные не изменились, повторный rotate успешен.
- Envelopes двух connection поменяны местами в базе: каждый целый и
  открывается только с AAD исходной строки; rotate — exit 1
  `an envelope does not open with the current key; nothing was changed`,
  строки не изменились.
- Файловый backup: `pg_dump --format=custom --compress=0` и `pg_restore
  --no-owner` в пустую базу; бинарники — того же сервера (`BINDIR` из view
  `pg_config`), иначе тест пропускается. В файле есть envelopes, но нет master
  key и plaintext. Восстановленная база равна исходной; чужой ключ не открывает
  ни одного envelope, rotate с ним — exit 1 без изменений; с исходным keyring
  все секреты открываются и ротация проходит.

Проверки 2026-10-23, iMac/PostgreSQL 16 через `imac_e2e.sh --api-pytest`:
новый файл — 4 passed (backup-тест выполнялся, не пропущен); весь API-набор —
1578 passed и 1 skipped (`test_loop.py`, Windows-only), exit 0, 327 с.
Windows: корневые тесты — 253 passed и 1 skipped; `ruff check .` и
`ruff format --check .` (системный ruff 0.15.22, как в gate) — без замечаний.
Прежнее замечание UP012 относится к ruff 0.16.7 из `api/.venv`: его набор
правил по умолчанию шире и даёт замечания по всему коду, gate его не использует.
Мутации в клоне (`IMAC_E2E_TREE`): rotate в autocommit без транзакции — оба
crash-теста красные (строки connection уже версии 2); AAD без `row_id` — красный
только тест перестановки. Первый прогон был зелёным сразу, поэтому способность
тестов падать показана мутациями.

Границы: аварийная остановка самого PostgreSQL посреди ротации не
воспроизводилась (она остановила бы общий тестовый кластер); атомарность
обеспечивает одна транзакция и WAL сервера. Резервная копия keyring, её
хранение и процедура вывода старого ключа — эксплуатационная часть S14a
(`docs/DEPLOY.md`).

### 7.3 S3a — bind rewrite и AST validation

| ID | Предусловие | Действие | Ожидаемый HTTP status + `error_class` | Покрывает |
|---|---|---|---|---|
| SEC-S3A-01 | Author имеет все ACL | Preview/seal `WITH d AS (DELETE ... RETURNING ...) SELECT * FROM d` и другие DML CTE | 422/`sql_rejected`; target execution отсутствует | SI-01, SI-04 |
| SEC-S3A-02 | Author контролирует SQL, sort и parameter values | Table-driven multi-statement, `SELECT INTO`, locking clause и identifier/sort injection | 422/`sql_rejected` для SQL; invalid runtime sort 400/`invalid_parameter` с `name="sort"`; ни один injected statement не выполнен | SI-04 |
| SEC-S3A-03 | Test harness снимком фиксирует исходные schema/function/grants и на время case создаёт безопасную `reporting.pg_notify(text,text) IMMUTABLE` fixture с минимальным `EXECUTE` для target role | Qualified fixture провести через AST и server `EXPLAIN` как accepted false-positive control; unqualified `pg_notify` и `pg_catalog.set_config` отклонить; в `finally` полностью удалить fixture и восстановить исходное состояние; отдельно вызвать не-denylisted user function без `EXECUTE` grant | Fixture control: ACCEPT + `EXPLAIN`; опасные built-ins: 422/`sql_rejected`; user function до stream: 502/`driver`; side effect отсутствует; schema/function/grants после cleanup совпадают со снимком | SI-03, SI-04 |
| SEC-S3A-04 | SQL содержит `:name` в quote/comment/dollar quote и настоящий bind рядом | Подменить значение настоящего bind строкой SQL и выполнить preview | 200/— с bind semantics; literal/comment unchanged; injected text не меняет AST и не выполняется | SI-04 |

### 7.4 S3b — executor runtime

| ID | Предусловие | Действие | Ожидаемый HTTP status + `error_class` | Покрывает |
|---|---|---|---|---|
| SEC-S3B-01 | Target probe считает DNS/connect; `assist` остановлен | Вызвать run/preview/export | 503/`service_unavailable`; probe target равен 0, `run` не создан либо lost commit разрешён по trace | SI-18 |
| SEC-S3B-02 | Transaction inspector включён; отдельный low-level executor harness может обойти AST только для одного DDL control; у side-effect user function `EXECUTE` отозван | Выполнить разрешённый SELECT; после `BEGIN READ ONLY` напрямую послать `CREATE TABLE` в test harness; отдельно вызвать функцию обычным product path | Control 200/— и видит read-only transaction; DDL получает SQLSTATE `25006`, объект не создан; function attempt до header 502/`driver`; side effect отсутствует | SI-03, SI-04 |
| SEC-S3B-03 | Heavy SELECT и controllable budgets | Исчерпать statement/overall timeout | До header 504/`timeout` либо после header 200 с trailer `timeout`; terminal run=`failed/timeout` | SI-05 |
| SEC-S3B-04 | User/connection slots заняты | Дождаться bounded FIFO timeout, затем освободить slot | 503/`queue_timeout`; target lease для rejected waiter не выдаётся; следующий control 200/— | SI-05 |
| SEC-S3B-05 | Client посылает повышенный timeout; fixtures превышают row/cell caps, включая одну variable-width cell 50 MB | Повысить runtime budget; отдельно превысить row/cell cap и измерить value на границе psycopg/RSS | Raise: 400/`invalid_request`; caps: 200/—, `succeeded/truncated`, exact reasons; psycopg получает только server-bounded projection (не raw 50 MB), точный wire value ≤ `cell_cap`, RSS проходит `M-MEM-VIEW` | SI-05, SI-07 |
| SEC-S3B-06 | Result содержит `none`, `pii`, `secret` sentinels; table-driven `can_view_pii=false|true` | Прогнать общий wrapper для view/preview/drill/export в обоих permission cases | Оба cases 200/—; false: none raw, pii/secret=`***`; true: none/pii raw, secret=`***` с `masked=true`; raw secret отсутствует после wrapper, в links, errors и bytes accounting | SI-06, SI-07 |
| SEC-S3B-07 | Parameter sentinel влияет на predicate, но не projection | Выполнить run и собрать DB row, error envelope и structured logs | 200/—; sentinel отсутствует, `run.params_hash` задан и меняется с parameter | SI-17, SI-18 |
| SEC-S3B-08 | Долгий query уже получил target lease | Разорвать client socket | HTTP response n/a; `GET /runs/{trace_id}` 200/— с `status=cancelled`, `error_class=cancelled`; по M-CANCEL ≤5 с прекращается выполнение отменяемого statement, нет открытой транзакции и control query проходит через тот же pool; idle backend и последний query text могут остаться | SI-05 |
| SEC-S3B-09 | Normal completion и reaper состязаются за один running row | Управляемо переставить порядок compare-and-set | `GET /runs/{trace_id}` 200/—; ровно один terminal outcome, проигравший update меняет 0 rows | SI-18 |

### 7.5 S4a — catalog и draft workspace

| ID | Предусловие | Действие | Ожидаемый HTTP status + `error_class` | Покрывает |
|---|---|---|---|---|
| SEC-S4A-01 | Viewer имеет ACL только к published report; рядом unpublished draft | Открыть catalog и draft endpoint | Catalog 200/— без draft; direct draft 403/`denied`; SQL/metadata draft не раскрыты | SI-02 |
| SEC-S4A-02 | Два editors прочитали одну `version` | Выполнить два PUT с одинаковой expected version | Один 200/—, второй 409/`conflict`; проигравшее body ничего не меняет | SI-02 |
| SEC-S4A-03 | Table-driven source column: `sensitivity=pii`, `secret` либо `visible=false` | Использовать колонку как trigger или source mapping и сохранить; отдельно повторить validation на seal | 400/`invalid_request`; draft/link/revision не изменены; положительный контроль visible=true/sensitivity=none проходит | SI-08 |
| SEC-S4A-04 | Table-driven отсутствие `can_edit` или connection `can_use`; валидные role/CSRF | Выполнить save и preview | Оба controls 200/—; каждый negative 403/`denied`; target на negative не вызывается | SI-02 |
| SEC-S4A-05 | Viewer; неизвестный slug, unpublished report и published report без `can_view`; второй author без прав | `GET /api/v1/reports/{slug}` | Viewer: все три 403/`denied`, конверт одинаков, кроме `trace_id`; author: чужой report 403/`denied`, неизвестный slug 404/`not_found` (ревью 2026-10-24, находка 7) | SI-02 |

### 7.6 S4b — seal, publish, ACL и history

| ID | Предусловие | Действие | Ожидаемый HTTP status + `error_class` | Покрывает |
|---|---|---|---|---|
| SEC-S4B-01 | Author имеет `can_edit`, но не `can_publish`; остальное одинаково control | Publish sealed revision | Control 200/—; negative 403/`denied`; publication event не добавлен | SI-02 |
| SEC-S4B-02 | Table-driven admin; все остальные guards разрешены, в каждом case изменено одно право | A: run без `can_view`; B: run с `can_view`, но без `can_use`; C: preview/publish без `can_use` | A: 403/`denied`, target не вызван; B: 200/—, viewer path не требует `can_use`; C: 403/`denied`, target не вызван; admin не обходит applicable ACL | SI-02, SI-21 |
| SEC-S4B-03 | Caller управляет ACL и является последним effective `can_manage_acl` | Full replacement удаляет последнее такое право | 409/`conflict`; прежний ACL сохранён | SI-02 |
| SEC-S4B-04 | Published source link хранит старый target contract | Publish несовместимую target revision | 409/`conflict` с safe slugs; current publication/events не изменены | SI-02 |
| SEC-S4B-05 | Первый seal/publish уже committed | Replay key с тем же и затем иным semantic body | Same body: seal 201/—, publish 200/— и тот же event/revision; иной body: 409/`idempotency_conflict` | SI-18 |
| SEC-S4B-06 | Sealed aggregate и publication event существуют | Попытаться прямой DB UPDATE/DELETE вне HTTP | HTTP n/a; SQLSTATE 55000; rows/history неизменны | SI-18 |
| SEC-S4B-07 | Author не видит target (нет ACL; `can_view` на unpublished); отдельно неизвестный id; два source с links на report author, один ему невидим | PUT draft с новой целью; seal сохранённой цели после потери права, в том числе с неверным именем параметра; publish несовместимой ревизии | PUT 400/`invalid_request`, как неизвестный id; seal 409/`conflict`, как stale hash, до проверки mapping; publish 409/`conflict` называет только видимый source (ревью 2026-10-24, находка 6) | SI-02 |

### 7.7 S6a/S6b — report UI и состояния

| ID | Предусловие | Действие | Ожидаемый HTTP status + `error_class` | Покрывает |
|---|---|---|---|---|
| SEC-S6-01 | Report возвращает PII/secret sentinels, viewer без PII right | Открыть grid/chart и inspect DOM, query cache, network records | Run 200/—; только `***`, `masked=true`; raw sentinel отсутствует | SI-06, SI-07 |
| SEC-S6-02 | Source row содержит sensitive sentinel и безопасный link | Перейти по link, Back, reload/share URL и открыть новую вкладку | Run/drill 200/—; sentinel отсутствует в URL, history, breadcrumb, link params и request logs | SI-08 |
| SEC-S6-03 | Cached successful block, затем у user снят `can_view` | Reload/sort и попытаться открыть report | 403/`denied`; UI очищает stale rows и показывает denied state без data flash | SI-02, SI-06 |
| SEC-S6-04 | Production header profile и страницы viewer/author/admin | Загрузить shell/report, попытаться inline script/style и inspect headers/cookie | Page 200/—; CSP не допускает inline, HSTS присутствует, cookie flags exact; payload не выполняется | SI-13, SI-19 |

### 7.8 S7a/S7b — authoring UI

| ID | Предусловие | Действие | Ожидаемый HTTP status + `error_class` | Покрывает |
|---|---|---|---|---|
| SEC-S7-01 | Author имеет `can_edit/can_use`, но не `can_view_pii` | Preview draft с PII/secret sentinels | 200/—; обе sensitive cells masked, raw absent from editor state/logs | SI-06, SI-07 |
| SEC-S7-02 | Draft не имеет total sort либо пытается sensitive link trigger | Seal через UI | 422/`sql_rejected` для sort/seal validation либо prior PUT 400/`invalid_request` для trigger; UI не ослабляет metadata | SI-08 |
| SEC-S7-03 | Editor имеет `can_edit`, не `can_publish` | Нажать publish с валидным CSRF | 403/`denied`; UI не скрывает server refusal и event не создан | SI-02 |
| SEC-S7-04 | Editor не имеет `can_manage_acl` | Открыть/сохранить ACL editor прямым URL/API | GET/PUT 403/`denied`; ACL не раскрыт и не изменён | SI-02 |
| SEC-S7-05 | Второй editor сохранил новую version | Первый сохраняет stale form и затем reload | 409/`conflict`; UI показывает чужие изменения и не перезаписывает их | SI-02 |

### 7.9 S8 — drill-down

| ID | Предусловие | Действие | Ожидаемый HTTP status + `error_class` | Покрывает |
|---|---|---|---|---|
| SEC-S8-01 | Есть valid link; attacker подставляет link другой source revision | POST drill с чужим `link_id` | 403/`denied`; target не вызывается | SI-02 |
| SEC-S8-02 | Link valid, но user не имеет target `can_view` | POST drill с теми же values/CSRF, что control | Control 200/—; negative 403/`denied`; ни одной target row | SI-02 |
| SEC-S8-03 | Source или target больше не current published либо hash stale | Replay старого link request | 403/`denied`; stale mapping не выполняется | SI-02 |
| SEC-S8-04 | Независимые fixtures: valid source `none`; неизвестный source alias; существующие sources `pii` и `secret`; отдельно injected dangling и injected sensitive mappings ниже application validation | На fresh draft выполнить PUT каждого mapping; valid control затем seal/drill; отдельно seal каждого injected draft | `none`: PUT 200/—, seal 201/—, drill 200/—; неизвестный alias: PUT 400/`invalid_request`, version и children неизменны; `pii`/`secret`: PUT 400/`invalid_request`, version и children неизменны; injected dangling и sensitive seal: каждый 400/`invalid_request`, revision не создана; raw sensitive values отсутствуют в params/URL | SI-06, SI-08 |
| SEC-S8-05 | Client знает target report/mapping | Добавить unknown `target_report_id`/`mapping` в `DrillRequest` | 400/`invalid_request`; backend использует только immutable server link | SI-02 |

### 7.10 S9 — CSV export

| ID | Предусловие | Действие | Ожидаемый HTTP status + `error_class` | Покрывает |
|---|---|---|---|---|
| SEC-S9-01 | Viewer имеет `can_view`, но не `can_export`; control отличается только flag | Export | Control 200/—; negative 403/`denied`, zero CSV bytes и target не вызывается | SI-02 |
| SEC-S9-02 | CSV содержит none/PII/secret sentinels, user без PII right | Export и дождаться terminal status | CSV 200/—, status 200/— succeeded; none raw, PII/secret=`***`, raw sentinels отсутствуют | SI-06, SI-07 |
| SEC-S9-03 | Огромное raw PII маскируется в короткий marker рядом с tight byte cap | Экспортировать без и с `can_view_pii` | Без права 200/— по размеру masked bytes; с правом 422/`byte_cap` до bytes либо bounded truncated outcome; raw не появляется в error/log | SI-07 |
| SEC-S9-04 | Header/data начинаются с `=`, `+`, `-`, `@` или содержат их после `;`, TAB, CR, LF и возможных `"` | Export и открыть bytes как RFC 4180 | 200/—; каждый field начинается с safe apostrophe после disclosure conversion, такой же apostrophe стоит перед prefix после каждого `;`, TAB, CR и LF; desktop Excel не находит формул ни при разделителе `,`, ни при `;` и TAB (`docs/security/s12-csv-excel/`) | SI-06 |
| SEC-S9-05 | Export stream активен | Разорвать client socket и затем читать status | HTTP n/a; status endpoint 200/— с `cancelled/cancelled`; partial file не принимается UI | SI-05, SI-18 |

### 7.11 S10 — admin, journal, retention и extension registry

| ID | Предусловие | Действие | Ожидаемый HTTP status + `error_class` | Покрывает |
|---|---|---|---|---|
| SEC-S10-01 | Active author session с valid CSRF | Вызвать каждый `/api/v1/admin/*` class и direct UI route | API 403/`denied`; UI не показывает data/menu; handler side effects отсутствуют | SI-02 |
| SEC-S10-02 | Author знает чужой trace; admin и owner — controls | Читать status и общий journal | Чужой trace 404/`not_found`, как неизвестный; owner/admin 200/—; admin journal author 403/`denied` | SI-18 |
| SEC-S10-03 | Есть running run, old terminal run, expired/active sessions и immutable history | Purge без CSRF, затем valid dry-run/run | Без CSRF 403/`csrf`; valid 200/—; удалены только eligible terminal/expired rows, history/running сохранены | SI-12, SI-18 |
| SEC-S10-04 | Secret/auth sentinels уже сохранены | Просмотреть все admin list/detail/journal responses и logs | 200/—; только configured booleans и safe grant metadata, ни одного secret/envelope/env sentinel | SI-14, SI-17 |
| SEC-S10-05 | Extension disabled либо upstream отсутствует | Вызвать ext route, затем catalog/health/core run | Ext 503/`extension_unavailable`; core controls 200/—; readiness не зависит от extension | SI-20 |
| SEC-S10-06 | Dependency с test advisory/license policy violation и clean control | Запустить CI dependency/license/SBOM gate | HTTP n/a; violating fixture exit nonzero, clean graph exit 0 и содержит SBOM; secrets отсутствуют в artifact | SI-19 |
| SEC-S10-07 | Extension с сохранённым token; control без token | PATCH `base_url` без `auth` на другой scheme, host или порт; на другой path того же origin; на другой origin с `auth` | Другой origin без `auth` — 400/`invalid_request` с `extension.auth_required`, row не изменена; тот же origin, `auth` и row без token — 200/— (ревью 2026-10-24, находка 8) | SI-14 |

### 7.12 X1 — external NL integration

| ID | Предусловие | Действие | Ожидаемый HTTP status + `error_class` | Покрывает |
|---|---|---|---|---|
| SEC-X1-01 | Viewer session и author control | POST `/api/ext/nl/v1/ask` | Author 200/—; viewer 403/`denied`; upstream на negative не вызван | SI-20 |
| SEC-X1-02 | Author не имеет `can_edit` указанного report | Ask с `report_slug`/`draft_version` | 403/`denied`; draft/SQL не отправлены upstream | SI-02, SI-20 |
| SEC-X1-03 | Stub записывает full body и case-insensitive header map; fixtures без/с extension auth и без/с разрешённым draft context; sentinels во всех исключённых fields и SQLplus credentials/log fields | Выполнить ask для каждого fixture | 200/—; body keys ровно `question,connection_context,draft_context`; `connection_context` соответствует bounded `ConnectionContext` из `API.md`, а non-null `draft_context` keys ровно `title,description,sql_text,parameters`; headers ровно `Host,Content-Length,Content-Type,Accept,X-SQLplus-Trace-Id` плюс `Authorization` только в auth fixture; values совпадают с `API.md`, лишние sentinels отсутствуют; application logs не содержат question/answer/auth | SI-17, SI-20 |
| SEC-X1-04 | Stub возвращает script markup, hostile SQL и misleading metadata | Получить answer/suggestion, ничего не подтверждать | 200/—; UI escaped; draft/target/run SQL не изменены и не исполнены; дальнейший save проходит обычные guards | SI-19, SI-20 |
| SEC-X1-05 | Stub timeout/reset/invalid response; параллельно core route healthy | Выполнить ask и core request | Ask 503/`connection` либо `extension_unavailable` по стадии контракта; core 200/—, pool/readiness не повреждены | SI-20 |

## 8. Покрытие `ARCHITECTURE.md` §7

| Требование §7 | Инварианты | Наблюдаемое покрытие |
|---|---|---|
| Author — privileged principal; connection = data zone | SI-01, SI-02, SI-21 | SEC-S2C-01, SEC-S2C-07, SEC-S4B-02 |
| Minimal grants, revoke function EXECUTE/TEMP, grant audit и warning | SI-03 | SEC-S2C-03, SEC-S2C-04, SEC-S2C-09, SEC-S2C-10, SEC-S3B-02 |
| `BEGIN READ ONLY` не sandbox | SI-04 | SEC-S3A-01, SEC-S3A-03, SEC-S3B-02 |
| Budgets, concurrency, queue и deadline | SI-05 | SEC-S3B-03–SEC-S3B-05, SEC-S3B-08 |
| Единая disclosure policy и порядок masking/caps | SI-06, SI-07 | SEC-S3B-06, SEC-S6-01, SEC-S7-01, SEC-S9-02, SEC-S9-03 |
| Sensitive columns не links/URL | SI-08 | SEC-S4A-03, SEC-S6-02, SEC-S8-04 |
| Argon2id, lockout, rotation, expiries и revocation | SI-09–SI-11 | SEC-S2B-01–SEC-S2B-05 |
| Session-bound CSRF и cookie flags | SI-12, SI-13 | SEC-S2B-06, SEC-S2B-07, SEC-S6-04 |
| Write-only versioned secrets, rotation и key recovery | SI-14, SI-15 | SEC-S2C-05, SEC-S2C-06, SEC-S2C-08, SEC-S10-04 |
| Bootstrap/recovery и emergency revoke | SI-16 | SEC-S2B-08 |
| CSP, HSTS, dependency/license audit и SBOM | SI-19 | SEC-S6-04, SEC-S10-06 |
| Per-user RLS отсутствует в v1 | SI-21 | SEC-S2C-07 и architecture scope review |
| Threat model до кода; negatives по слайсам; adversarial audit S12 | Весь документ | §7 и §10 этого документа |

Все требования §7 имеют хотя бы одну проверку. Logging SI-17, fail-closed и
privacy/retention SI-18 и external boundary SI-20 уточняют явные требования
WorkOrder и `ARCHITECTURE.md` §§9–10.

## 9. Границы v1 и явные риски

| Нет в v1 | Следствие безопасности |
|---|---|
| Tenants | `login`/`slug` и ACL глобальны; connection не tenant. Развёртывание нельзя продавать как tenant-isolated без изменения модели из `ARCHITECTURE.md` §11 |
| Скрытие slug от author | Author и admin отличают занятый slug: create отвечает `409 conflict`, `GET report` на неизвестный slug — `404 not_found`. Viewer этого не отличает: неизвестный slug — тот же `403 denied`, что закрытый report (SEC-S4A-05) |
| Защита target от чужих links | Author, который видит target, может сослаться на него; publish несовместимого contract target тогда блокируется, а publisher без доступа к source видит `409` без slug (SEC-S4B-07) |
| Sensitive report parameters | Все parameters могут попасть в shareable URL. Отчёт с PII/secret input запрещён, пока не появится opaque/server-side state |
| Per-user target RLS | Author изолирован только target role/connection zone и видит все доступные ей SELECT/functions; viewer ACL не ограничивает author inference |
| OIDC | Используется local password lifecycle; phishing, password policy и recovery burden остаются у operator/admin |
| Keyset pagination | OFFSET меняет snapshot между страницами; это риск согласованности, а не access-control boundary |
| CSV formula guard для любого reader | Guard CSV рассчитан на `,` по RFC 4180 и на `;`, TAB, CR, LF, по которым режет Excel (SEC-S9-04); reader, который режет по другому символу (пробел, вертикальная черта) и вычисляет формулы, не защищён. Apostrophe остаётся видимой частью текста ячейки |
| Secret scan по смыслу | `tools/secret_scan.py` узнаёт credential по формату: ключи провайдеров, private key, JWT, пароль в URL, `SQLPLUS_SECRET_KEY` и `SQLPLUS_TARGET_PASSWORD_*` в присваивании, файлы ключей по имени. Пароль в обычном присваивании (`password = "..."`), случайная строка без префикса и незнакомый формат не находятся, review diff остаётся обязательным. SHA-256 слабого пароля в выводе и allowlist перебирается: найденный настоящий credential ротируют, а не вносят в allowlist. Push только с изменениями `*.md` до следующего push с кодом не проверяют ни pre-push hook, ни CI |
| Передача сборки третьим лицам | License policy допускает GPL-3.0-or-later у pglast и LGPL-3.0-only у psycopg для установки владельцем на своей инфраструктуре. Передача сборки, wheel или образа третьим лицам — другая модель поставки: без нового решения по GPL она не разрешена. Notices поставки есть с S14a3c, но wheel pglast не несёт текста GPL, а react-remove-scroll-bar — текста MIT. Политика — решение о допуске, не юридическое заключение; лицензии native libraries внутри psycopg-binary в SBOM не видны (`LICENSES.md`) |
| Scheduler/saved views/pivot | Нет фоновых principals или новых persistent result stores; их добавление потребует отдельной threat model |
| Реальная NL integration | Core schema/route не доказывают безопасный egress. X1 остаётся optional и не входит в release gate |

Out-of-scope не является контролем. Нельзя компенсировать отсутствующий
security mechanism скрытым operational assumption или UI-only запретом.

## 10. Открытые adversarial-пункты S12

Идентификаторы здесь обозначают audit questions, а не уже пройденные тесты.

| ID | Проверить в S12 | Решение/gate |
|---|---|---|
| S12-AUTH-01 | Timing/user enumeration для unknown login, bad password и lock transition; distributed guessing и lockout DoS | Закрыт 2026-10-24: единый `401` без `423`, Argon2id без блокировки строки, ingress rate-limit обязателен; измеренный residual risk принят — §5.1 |
| S12-AUTH-02 | Session/CSRF races: concurrent login, refresh, password/role change, logout-all; replay старых cookies/reset links | Закрыт 2026-10-24: ни одна отозванная identity и ни один ротированный CSRF token не проходят guard после commit — refresh и auth handlers повторяют решение под блокировкой строки session; deactivation и `revoke-all` гасят reset links (`reset_epoch`); residual окно принятого запроса — §5.2 |
| S12-TARGET-01 | Production TLS identity: `sslmode`, CA/hostname, DNS и credential rotation | Закрыт 2026-10-24: удалённый target только `verify-full` по `SQLPLUS_TARGET_SSLROOTCERT`, строки до среза не подключаются, TLS profile не зависит от PG* окружения; ротация CA и пароля — §1.3; residual — `system` store и отсутствие CRL. Credential: вход только SCRAM-SHA-256, пароль не уходит открытым текстом или md5, сервер без обмена session не получает (S12-TARGET-05); `env` называет только `SQLPLUS_TARGET_PASSWORD_*`, смена host или port требует secret (S12-TARGET-06) |
| S12-TARGET-02 | Реальные side effects доступных functions: `dblink`, large objects, `pg_notify`, FDW, untrusted extensions, SECURITY DEFINER/search_path | Закрытый deny/grant corpus по поддерживаемому PostgreSQL 16 и документированный residual author risk |
| S12-TARGET-03 | Grant audit TOCTOU после изменения grants и pool reuse | Закрыт 2026-10-24: audit — снимок на `checked_at`, его обновляют только create и явный audit, PATCH connect-полей и secret очищает; run по нему не блокируется; PATCH и deactivate доходят до каждого процесса API через committed row; lease не выдаётся на pooled session старше часа; residual — блок среза выше и §1.3 |
| S12-DISC-01 | PII/secret sentinels во всех pre/post-header errors, CSV partial files, caches, telemetry, crash dumps и accessibility tree | Zero raw sentinel вне явно разрешённого PII response. API-часть закрыта 2026-10-24: ошибки до и после header, partial CSV, исключение после первого byte, NOTICE target, stdout/stderr и старт с malformed `SQLPLUS_DATABASE_URL` — §6.3; web-часть закрыта 2026-10-26: DOM, accessibility tree, адреса и storage вкладки, кэш router и queries после конца session — §6.4; cache headers — S12-WEB-01 |
| S12-CRYPTO-01 | Nonce uniqueness, AAD row swapping, bad tags, crash mid-rotation, lost key version, backup+keyring restore | Полный restore даёт secrets; DB-only backup — нет; partial rotation невозможна |
| S12-NL-01 | SSRF, DNS rebinding, redirect, HTTP cleartext, proxy env, response/body limits и upstream auth scoping | До closure X1 production enable запрещён либо risk явно принят |
| S12-NL-02 | Prompt/data exfiltration, malicious suggestion, HTML/Markdown rendering и сохранение draft | Доказать неизменность fixed outbound body/header allowlist из `API.md`, закрыть renderer allowlist и требовать обычный save/preview/seal path |
| S12-DOS-01 | Fairness/starvation, slow clients, queue churn, compressed/request bombs, huge cell и cancellation storms | Пороговые измерения S1b/S13 и отсутствие pool/session leak |
| S12-WEB-01 | CSP (`script-src`, `object-src`, `base-uri`, `frame-ancestors`), HSTS, cookie scope, CORS, cache headers и XSS в metadata/NL/error strings | Browser tests на production header profile без unsafe inline/eval. Частично 2026-10-24: `Cache-Control: no-store` на каждом response API, CORS не включён (ни одного `Access-Control-*`, preflight — `404 not_found`) — `api/tests/test_web_profile_s12.py`; CSP и HSTS профиля HTML shell — `web/tests/foundation.spec.ts`; cookie scope: имя `__Host-sqlplus_session`, точный разбор `Cookie`, два значения — `401` (§5.3) — `api/tests/test_cookie_scope_s12.py`. 2026-10-25: XSS-корпус metadata, admin-списков и error strings — `web/tests/xss-corpus.spec.ts`; `message_key` только собственный ключ таблицы сообщений; модальные overlay без CSP-нарушения — `web/tests/foundation.spec.ts` ([s12-web-xss.md](../s12-web-xss.md)). 2026-10-28: production-раздача HTML — `sqlplus serve` с `SQLPLUS_WEB_ROOT` и тем же профилем; foundation, catalog, csrf-fetch-site, report-export, report-stream и admin-users проходят на ней без Vite preview ([s14a-web-shell.md](../s14a-web-shell.md)). Открыто: HSTS в браузере по настоящему TLS — `M-INSTALL` (S14a5) |
| S12-AUDIT-01 | Log injection, trace spoofing, journal ACL, retention races, IP/user-agent privacy и operator tampering | Safe structured schema; documented external log trust/retention |
| S12-SUPPLY-01 | Locked dependencies, advisories, licenses, SBOM completeness, artifact provenance и secret scan | Reproducible clean gate либо release blocked. Secret scan закрыт 2026-10-26: `tools/secret_scan.py --history` по рабочему дереву и всем refs — 0 находок вне allowlist из 6 sentinels, workflow `secret-scan.yml`; residual — §9. License policy утверждена 2026-10-26: `docs/security/s12-licenses/policy.json` v2, copyleft только у названных пакетов, Python-пакет без expression — по записи `reviewed` с точной версией; job `verify` — `PASS web=522 api=40 license-policy=PASS`; residual — §9. Provenance artifacts — 2026-10-28: `tools/provenance.py record|verify`, release blocked = exit 1 на грязном дереве, toolchain вне контракта и любом расхождении второй сборки; wheel, sdist и `web/dist` одного commit совпадают байт в байт; notices поставки — `tools/notices.py --check` ([s14a-supply.md](../s14a-supply.md)). Доработка по ревью — 2026-11-06: `verify` проверяет toolchain манифеста и второй сборки, build-зависимости wheel закреплены с хешами, пакет без текста лицензии — FAIL (reviewed-тексты upstream с SHA-256), правило release build — чистый clone тега со сверкой SHA. Открыто: прогон job `delivery` в ubuntu-контейнере; выпуска по правилу ещё не было |

S12 может ужесточить controls, но не ослаблять SI-01…SI-21 без явного
изменения архитектуры и повторного design review.

## 11. Решения и согласованность S1a4

- 2026-09-12, подготовка S1aR: SEC-X1-03 согласован с тремя обязательными
  полями `UpstreamAskRequest` из `API.md` и `EXTENSIONS.md` §4.2;
  `connection_context` проверяется по bounded metadata contract.

- 2026-09-12, подготовка S1aR: §7.0 разделяет раннюю проверку зависимостей
  S2b/S2c и интеграционные сценарии S4a/S10; ранний слайс не требует
  успешного preview до появления executor/API. R1 ещё не пройден.

- Зафиксированы отсутствовавшие численные значения session policy:
  idle TTL 30 минут, absolute TTL 12 часов; idle refresh ограничен absolute
  expiry. Эти значения являются контрактом S2b и могут быть уменьшены
  deployment policy, но не увеличены без изменения этого документа.
- Значения report parameters не логируются и не сохраняются в `run`; допустим
  только `params_hash`. Это совпадает с `EXEC_PIPELINE.md` §4.3.
- `API.md` и `EXEC_PIPELINE.md` задают единый `details.name` для
  `invalid_parameter`: report parameter name, `"sort"` либо null для ошибки
  всего parameters object.
- `API.md` и `DATA_MODEL.md` запрещают `pii`/`secret` source columns не только
  как link trigger, но и в `LinkSpec.mapping`; draft save и seal выполняют
  независимую validation до записи.
- `DATA_MODEL.md` разделяет wire/storage формы hashes: 64-character hex для
  content hashes, 32-byte `bytea` для session/CSRF и Argon2id text для password.
