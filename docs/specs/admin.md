# Capability: admin

## Requirement: /admin доступен только роли admin
Каждый `/api/v1/admin/*` и UI `/admin/*` SHALL требовать role admin. Author/viewer с валидным CSRF SHALL получать HTTP 403 и `error_class=denied` без side effects; пункт меню SHALL быть скрыт (`docs/ACCEPTANCE.md` UX-8; `docs/API.md` Admin; `docs/SCREENS.md` §6).

### Scenario: SEC-S10-01 — author на admin API и UI получает 403
- **GIVEN** active author session с valid CSRF
- **WHEN** вызывают каждый class `/api/v1/admin/*` и direct UI route `/admin/*`
- **THEN** API даёт HTTP 403 и `error_class=denied`; UI не показывает data/menu (`route.forbidden`); handler side effects отсутствуют

## Requirement: управление пользователями и одноразовый сброс пароля
Admin SHALL видеть список пользователей с фильтрами role/is_active/search и
подписанной keyset pagination по lower(login), user_id. Создание SHALL применять
общую password policy и case-insensitive uniqueness login. PATCH SHALL принимать
только display_name/role/is_active; изменение роли или деактивация атомарно
отзывают все сессии, а деактивация ещё и гасит выданные reset links
(`reset_epoch`, S12-AUTH-02). Reactivation не восстанавливает отозванные
сессии и ссылки.
Reset link SHALL использовать configured public origin и текущий password state;
выдача SHALL после блокировки строки user повторно блокировать и проверять
session admin (активность и CSRF), так что запрос, принятый guard до commit
`sqlplus sessions revoke-all` или отзыва этой session, даёт HTTP 401 и ссылку
не выпускает (S12-AUTH-02);
пароль, hash и token не попадают в список, логи, URL экрана или browser cache.

### Scenario: S10-ACCEPTANCE-01 — первый запуск после отказа расширения
- **GIVEN** admin создаёт viewer и подключение через UI; тестовый отчёт и ACL
  подготовлены через API на этом подключении; у viewer ещё нет запусков
- **WHEN** включённое расширение без X1 adapter отвечает на HTTP ask отказом,
  затем новый viewer входит и открывает отчёт через UI
- **THEN** ask даёт 503 `extension_unavailable`, `reason=unreachable` и
  `message_key=extension.adapter_unavailable`; SQL возвращает 42 в таблице,
  статус `succeeded`, completeness `complete`; admin видит в журнале тот же
  Trace ID, пользователя, отчёт и подключение
- **Verification**: `web/tests/admin-acceptance.spec.ts`; форма вопроса X1
  этим сценарием не проверяется, запрос к guard выполняется через HTTP.

### Scenario: S10-USERS-01 — создание, фильтры и отзыв сессий
- **GIVEN** admin и действующая сессия редактируемого пользователя
- **WHEN** admin создаёт viewer, фильтрует список, меняет имя, роль и активность
- **THEN** новый viewer может войти; duplicate login даёт 409; фильтры и cursor
  сохраняются в URL; изменение имени оставляет сессии, роль/deactivation отзывают
  их в той же транзакции; role/deactivation требуют подтверждения в UI

### Scenario: S10-USERS-02 — одноразовая ссылка и безопасный интерфейс
- **GIVEN** admin выпускает reset link через явное действие
- **WHEN** пользователь меняет пароль по ссылке, затем повторяет её
- **THEN** первый reset даёт 204 и отзывает сессии, повтор даёт 400; UI показывает
  ссылку только в текущем диалоге, очищает её при закрытии и temporary password
  после ответа; viewer/author не получают admin data или menu

### Scenario: S12-AUTH-02 — выдача ссылки после revoke-all ничего не выпускает
- **GIVEN** admin `POST /api/v1/admin/users/{user_id}/reset-link` прошёл guard и
  задержан перед своей transaction
- **WHEN** выполняют `sqlplus sessions revoke-all` либо другой admin деактивирует
  выдающего, затем запрос отпускают; контроль — без отзыва
- **THEN** запрос даёт HTTP 401 и `error_class=unauthenticated`, ссылки нет;
  контроль даёт HTTP 201, и его ссылка сбрасывает пароль (HTTP 204)

## Requirement: управление подключениями без раскрытия секрета
Admin SHALL управлять подключениями через `/admin/connections`: фильтры,
cursor и выбранный detail сохраняются в URL. Создание использует серверные
connection test и grant audit; credential вводится только для записи и очищается
после ответа. Изменение секрета/активности и полная замена ACL требуют подтверждения.

### Scenario: S10-CONNECTIONS-01 — создание и обслуживание подключения
- **GIVEN** admin и доступная PostgreSQL с read-only ролью
- **WHEN** admin создаёт подключение, проверяет связь, обновляет аудит и отключает его
- **THEN** UI показывает безопасные metadata и результат аудита; ошибки остаются
  ошибками; отмена подтверждения не меняет подключение; секрет не попадает в URL
  или ответы и не остаётся в форме после успеха/ошибки

### Scenario: S10-CONNECTIONS-02 — ACL и доступность интерфейса
- **GIVEN** новое подключение без ACL и отдельная сессия author
- **WHEN** admin подтверждает замену ACL с can_use для author, затем удаляет правило
- **THEN** подключение появляется и исчезает из списка выбора author; прямой admin
  UI недоступен author/viewer; detail восстанавливается после reload; интерфейс
  доступен с клавиатуры и на 390 px без горизонтальной прокрутки страницы

## Requirement: чужой run status скрыт, журнал только admin
`GET /runs/{trace_id}` SHALL быть доступен owner и admin. Общий journal SHALL быть только admin. Чужой trace для author SHALL давать HTTP 404 и `error_class=not_found`, как неизвестный (`docs/SECURITY.md` SI-18; `docs/API.md` Runs).

### Scenario: SEC-S10-02 — чужой trace 404, journal author 403
- **GIVEN** author знает чужой trace; admin и owner — controls
- **WHEN** читают status и общий journal
- **THEN** чужой trace даёт HTTP 404 и `error_class=not_found`, как неизвестный; owner/admin дают HTTP 200; admin journal для author даёт HTTP 403 и `error_class=denied`

## Requirement: журнал фильтруется без потери audit outcomes
`GET /api/v1/admin/runs` SHALL возвращать `Page<AdminRun>` с независимыми
фильтрами user/report/connection, status/error_class/completeness, exact trace
и полуинтервалом `[started_from, started_to)` в UTC. Подписанный D11 cursor
SHALL сохранять порядок `started_at DESC, trace_id DESC`, включая совпадающее
время и весь диапазон UUID. Неверные, неизвестные и повторные query fields,
подменённые либо несовместимые с фильтрами cursors SHALL давать 400.
Preview SHALL находить report через draft, view/drill/export — через revision;
ext без report/connection SHALL оставаться в списке с nullable именами.
Ответ SHALL содержать только RunStatus и user_login/report_id/report_slug/connection_name.

### Scenario: S10-RUNS-01 — фильтры, keyset и безопасный DTO
- **GIVEN** admin и запуски разных пользователей/отчётов со всеми состояниями,
  включая одинаковое время, preview и ext без report/connection
- **WHEN** admin комбинирует фильтры и читает страницы, между страницами
  появляется более новый запуск
- **THEN** порядок стабилен, прежние строки не теряются и не повторяются;
  границы времени соблюдены; DTO совпадает с деталями run плюс report_id и три имени;
  parameters, budget, SQL text и secrets отсутствуют

### Scenario: S10-RUNS-02 — фактические результаты runtime
- **GIVEN** viewer запускает отчёт, другой запуск получает timeout,
  просроченный running завершается штатным reaper
- **WHEN** admin читает журнал по trace/status/error_class
- **THEN** видны succeeded, failed/timeout и aborted/deadline_reaper;
  viewer/author не могут прочитать журнал даже с неверными query fields

## Requirement: журнал запусков в интерфейсе Admin
`/admin/runs` SHALL быть доступен только admin. Фильтры status/error_class/
completeness, exact trace, интервал начала и отбор по user/report/connection
SHALL храниться в URL в формате API (время — RFC 3339 UTC, в форме — местное).
Неверные trace и время SHALL отклоняться в форме до запроса, неверная ссылка —
страницей ошибки без запроса. Detail SHALL читать `GET /api/v1/runs/{trace_id}`,
показывать только поля RunStatus и имена журнала и вести к связанным запускам.

### Scenario: S10-RUNS-03 — фильтры, detail и состояния журнала в интерфейсе
- **GIVEN** admin и реальные запуски viewer: успех, timeout, schema drift,
  aborted от штатного reaper и 51 запуск одного отчёта
- **WHEN** admin фильтрует журнал, открывает detail, переходит к запускам
  пользователя и отчёта, листает страницы и перезагружает экран
- **THEN** каждый outcome виден в строке и detail с ключом `run.*` из SCREENS
  §2.3; URL восстанавливает фильтры и страницу; невозможный набор фильтров
  показывает `admin.empty`; неверные значения и ссылки не дают запроса;
  viewer/author получают 403; экран доступен с клавиатуры и на 390 px

## Requirement: purge удаляет только eligible terminal и expired session
Retention purge SHALL требовать CSRF и admin. SHALL удалять только terminal runs старше `keep_days` и expired sessions; running runs и immutable history SHALL сохраняться (`docs/DATA_MODEL.md` Retention; `docs/SECURITY.md` SI-12, SI-18).

### Scenario: SEC-S10-03 — purge без CSRF 403, valid не трогает running
- **GIVEN** есть running run, old terminal run, expired/active sessions и immutable history
- **WHEN** purge без CSRF, затем valid dry-run и run
- **THEN** без CSRF HTTP 403 и `error_class=csrf`; valid HTTP 200; удалены только eligible terminal/expired rows; history и running сохранены
- **Verification**: `api/tests/test_retention_s10.py` — dry-run, bounded batches,
  строгая граница cutoff, effective expiry и revoke, все terminal statuses,
  изменение политики, отсутствие политики, SKIP LOCKED, сохранность истории,
  session → CSRF → admin и строгий body.

### Scenario: S10-RETENTION-01 — расчёт и подтверждение каждого пакета
- **GIVEN** admin открыл Runs, есть старые завершённые запуски и истёкшие сессии
- **WHEN** admin рассчитывает пакет, отменяет подтверждение, затем подтверждает удаление
- **THEN** расчёт и отмена не удаляют строки; подтверждение удаляет только один пакет;
  следующий пакет требует нового расчёта и подтверждения; изменение параметров
  сбрасывает расчёт; pending блокирует повтор и закрытие; ошибка не вызывает retry
- **Verification**: `web/tests/admin-retention.spec.ts` — реальный API, отмена,
  сессии, пустой пакет, изменение размера, удержанный запрос, 503, axe и 390/1440 px.

## Requirement: admin DTO не содержит secret envelope
Admin list/detail/journal SHALL отдавать только configured booleans и safe grant metadata. Secret, envelope, `env_var` и auth token SHALL NOT появляться в responses и logs (`docs/SECURITY.md` SI-14, SI-17; `docs/API.md` ConnectionAdmin/ExtensionAdmin).

### Scenario: SEC-S10-04 — admin responses без secret sentinels
- **GIVEN** secret/auth sentinels уже сохранены
- **WHEN** просматривают все admin list/detail/journal responses и logs
- **THEN** HTTP 200; только configured booleans и safe grant metadata; ни одного secret/envelope/env sentinel

## Requirement: token extension не уходит на новый origin
PATCH, который переносит `base_url` row с сохранённым `auth_ref` на другой origin — scheme, host или порт (по умолчанию 80 у `http` и 443 у `https`), — без поля `auth` SHALL давать HTTP 400 `invalid_request` с `extension.auth_required` под блокировкой строки и SHALL NOT записывать ни одно поле тела. Другой path или query того же origin SHALL сохранять token; сохранённый URL, который не разбирается, SHALL считаться другим origin. Форма реестра SHALL до запроса переключать действие с токеном на «Заменить» и показывать `extension.auth_required` (`docs/API.md` Extensions CRUD; `docs/SECURITY.md` SEC-S10-07; ревью 2026-10-24, находка 8).

### Scenario: SEC-S10-07 — новый origin без auth не сохраняется
- **GIVEN** extension с сохранённым token и extension без token
- **WHEN** admin PATCHes `base_url` без `auth` на другой host, scheme, порт, host с точкой в конце и subdomain, в том числе вместе с name и enabled; на другой path, query, явный порт 443 и host в другом регистре; затем на другой origin с новым token и с `auth=null`; row без token — на другой origin; row, чей сохранённый URL не разбирается, — на прежний URL
- **THEN** первые — HTTP 400 `invalid_request` с `extension.auth_required`, row не изменена, token не в ответе; тот же origin — HTTP 200 с прежним token; с `auth`, с `null` и без сохранённого token — HTTP 200; неразборчивый URL — HTTP 400; форма не отправляет PATCH, пока не выбраны новый token или удаление
- **Verification**: `api/tests/test_extension_origin_s12.py`, `web/tests/admin-extensions.spec.ts`.

## Requirement: UI реестра сохраняет границы admin и write-only auth
Реестр SHALL быть доступен только admin. Токен SHALL оставаться write-only;
очистка токена и удаление записи SHALL требовать отдельного подтверждения.

### Scenario: S10-EXTENSIONS-01 — управление реестром через интерфейс
- **GIVEN** admin и отдельный реестр расширений
- **WHEN** создаёт запись, меняет enabled и токен, листает/фильтрует реестр,
  отменяет и затем подтверждает удаление
- **THEN** discovery следует enabled; токен не читается обратно; очистка токена
  подтверждается отдельно; conflict сохраняет форму, enabled delete запрещён;
  URL восстанавливает страницу и фильтр, author/viewer не читают admin API
- **Verification**: `web/tests/admin-extensions.spec.ts`, реальные API и CSRF,
  1440/390 px, axe violations, фокус после удаления.

## Requirement: CI dependency/license/SBOM gate не пропускает violation
CI SHALL выполнять dependency/license audit и создавать SBOM. Violating fixture SHALL завершаться nonzero; clean graph SHALL содержать SBOM без secrets (`docs/SECURITY.md` SI-19; `plan.md` S12/S14b).

Офлайн-проверка снимка SHALL отклонять advisory, ошибку/неполный audit report,
расхождение SHA-256 lock-файла, missing/extra/duplicate SBOM component и
отсутствующие license declarations. Ошибки SHALL NOT выводить входные данные.
PASS этой проверки SHALL NOT означать свежий advisory scan, а без
`--license-policy` — и допуск лицензий.

С утверждённой политикой (`docs/security/s12-licenses/policy.json`, версия 2)
проверка SHALL допускать выражение вне общего списка экосистемы только у
названного пакета, Python-пакет без `license_expression` — только по записи
`reviewed` с точными именем и версией, и SHALL отклонять запись политики,
которая ничему в снимке не соответствует (`docs/LICENSES.md`).

### Scenario: S12 — offline supply snapshot fail-closed
- **GIVEN** полный чистый snapshot и его варианты с advisory, подменой lock, неполным SBOM или license metadata
- **WHEN** запускают `python tools/supply_check.py --snapshot <directory>`
- **THEN** чистый snapshot даёт exit 0, каждый нарушенный — exit 1 без echo входных данных

### Scenario: S12 — license policy v2 fail-closed
- **GIVEN** утверждённая политика и варианты снимка: copyleft у неназванного пакета или в другой экосистеме, Python-пакет без expression без записи `reviewed`, `reviewed` другой версии или поверх metadata, неиспользуемая запись
- **WHEN** запускают `python tools/supply_check.py --snapshot <directory> --license-policy <policy>`
- **THEN** снимок проекта даёт `license-policy=PASS`, каждый вариант — exit 1 без echo входных данных

### Scenario: SEC-S10-06 / SI-19 — violating fixture nonzero, clean SBOM
- **GIVEN** dependency с test advisory/license policy violation и clean control
- **WHEN** запускают CI dependency/license/SBOM gate
- **THEN** HTTP n/a; violating fixture exit nonzero; clean graph exit 0 и содержит SBOM; secrets отсутствуют в artifact

## Requirement: Secret scan не пропускает credential в дереве и истории
Secret scan SHALL проверять tracked и untracked, не попавшие под ignore, файлы
рабочего дерева, а с `--history` — каждый blob, путь и commit message всех
refs, включая разрешения конфликтов merge. Находка SHALL называть место,
правило и SHA-256 совпадения и SHALL NOT выводить значение. Allowlist SHALL
сопоставлять пару правило и SHA-256; неизвестное поле, правило, дубль или
пустая причина SHALL отклонять его, неиспользованная запись SHALL давать FAIL
прогона с `--history` (`docs/SECURITY.md` S12-SUPPLY-01, §9).

### Scenario: S12-SUPPLY-01 — secret scan fail-closed
- **GIVEN** credential в файле рабочего дерева, в удалённом из дерева файле, в другой ветке, в разрешении merge, в commit message или файл ключа по имени
- **WHEN** запускают `python tools/secret_scan.py --history --allowlist <file>`
- **THEN** exit 1 и строка с местом, правилом и SHA-256 без значения; чистый репозиторий и находка из allowlist — exit 0; некорректный allowlist или каталог не в корне репозитория — exit 1 без echo входных данных
