# Capability: auth

## Requirement: пароль хранится как Argon2id, lockout сериализуется
Сервис SHALL хранить только Argon2id в `app_user.password_hash` и SHALL NOT возвращать или логировать plaintext либо hash. Пять неверных попыток активного user SHALL атомарно выставлять `locked_until = now + 15 minutes`. Попытка SHALL учитываться до Argon2id verify — в короткой транзакции под `FOR UPDATE` строки user; verify SHALL выполняться после её commit без блокировки строки и без удерживаемого assist connection, а session SHALL выдаваться во второй транзакции под `FOR UPDATE` только если проверенный hash всё ещё текущий и user active. Пока lock действует, login SHALL NOT проверять password и SHALL отвечать тем же HTTP 401 и `error_class=unauthenticated`, тем же телом (кроме `trace_id`) и той же Argon2id-работой (dummy verify), что неизвестный login и неверный пароль; HTTP 423 и `error_class=locked` в контракте нет (S12-AUTH-01). Неизвестный login и неверный пароль SHALL давать одинаковый HTTP 401 и `error_class=unauthenticated` (`docs/SECURITY.md` §5.1, SI-09; `docs/API.md` «Классы ошибок»).

### Scenario: SEC-S2B-02 / SI-09 — lockout после пяти неверных паролей
- **GIVEN** active unlocked user с известным password sentinel и управляемыми часами
- **WHEN** проверяют stored hash, затем пять раз вводят неверный password, шестой раз во время lock и после 15 минут — правильный password
- **THEN** `password_hash` — валидный Argon2id, raw sentinel в row отсутствует; попытки 1–5 дают HTTP 401 и `error_class=unauthenticated`; во время lock правильный password даёт тот же HTTP 401 и `error_class=unauthenticated` без `locked_until`, session не создана, `failed_attempts` и `locked_until` не изменились; после окна правильный login даёт HTTP 200, `failed_attempts=0` и новую `session` row

### Scenario: S12-AUTH-01 — известный и неизвестный login неразличимы через lockout
- **GIVEN** active user, login, которого нет, неактивный user и управляемые часы
- **WHEN** восемь раз подряд вводят неверный password для user и для несуществующего login, затем правильный password user во время lock и после него
- **THEN** каждая пара ответов — HTTP 401 и `error_class=unauthenticated` с одинаковым телом кроме `trace_id`; каждая попытка выполняет ровно один Argon2id verify: stored hash до lock и после него, dummy — во время lock, для несуществующего login и неактивного user; правильный password во время lock не создаёт session и не меняет `failed_attempts`/`locked_until`, после lock — HTTP 200

### Scenario: S12-AUTH-01 — Argon2id без блокировки строки user
- **GIVEN** active user и Argon2id verify его правильного password, удержанный тестом
- **WHEN** пока verify удержан, другая транзакция берёт `FOR UPDATE NOWAIT` строки user, меняет password hash, деактивирует user или меняет роль; отдельно десять параллельных неверных попыток при часах, расширяющих окно между чтением строки и записью счётчика
- **THEN** `FOR UPDATE NOWAIT` проходит, попытка уже учтена (`failed_attempts=1`); после смены password или деактивации — HTTP 401 и `error_class=unauthenticated` без session, после смены роли — HTTP 200 с текущей ролью и `failed_attempts=0`; из десяти параллельных попыток все дают HTTP 401, `failed_attempts=5`, stored hash проверен ровно пять раз

## Requirement: login выдаёт новые session и CSRF secrets
Успешный login SHALL создавать новые session и CSRF secrets из CSPRNG и SHALL NOT переиспользовать предъявленную cookie. В `session` SHALL храниться только 32-byte SHA-256 (`token_hash`, `csrf_hash`). Idle TTL SHALL быть 30 минут, absolute TTL — 12 часов; `expires_at` SHALL NOT сдвигаться (`docs/SECURITY.md` §5.2, SI-10; `docs/DATA_MODEL.md` Identity).

### Scenario: LOC1 — вход с кириллическим login в другом регистре
- **GIVEN** active user создан с login «Пользователь» и известным паролем
- **WHEN** выполняют `POST /api/v1/auth/login` с тем же паролем и login «пользователь», затем «ПОЛЬЗОВАТЕЛЬ»
- **THEN** каждый запрос даёт HTTP 200 и session cookie

### Scenario: SEC-S2B-01 / SI-10 — login не принимает attacker-fixed cookie
- **GIVEN** browser предъявляет attacker-fixed cookie; harness захватывает выданные session и CSRF secrets
- **WHEN** выполняют успешный login, затем `GET /api/v1/auth/csrf` и `GET /api/v1/auth/me` с новой и со старой cookie
- **THEN** login, CSRF и новая cookie дают HTTP 200; старая cookie даёт HTTP 401 и `error_class=unauthenticated`; выданные secrets различны и отсутствуют в БД; `token_hash` и `csrf_hash` имеют по 32 bytes и равны SHA-256 соответствующих secrets

### Scenario: SEC-S2B-03 / SI-11 — idle и absolute expiry не реактивируются
- **GIVEN** session создана при frozen clock с `idle_expires_at` и `expires_at`
- **WHEN** вызывают authenticated GET до границ, на `now >= idle_expires_at`, на `now >= expires_at` и idle refresh перед absolute limit
- **THEN** до границы HTTP 200; при `now >=` любой границы HTTP 401 и `error_class=unauthenticated`; `expires_at` не сдвинут; expired/revoked row не становится active

## Requirement: logout и смена identity отзывают предусмотренные sessions
Active session SHALL требовать `revoked_at IS NULL`, active user и `now` строго раньше обоих expiry. Logout SHALL отзывать только текущую session; logout-all, password change/reset, смена роли и deactivation SHALL отзывать предусмотренные sessions. Reactivation SHALL NOT оживлять отозванную cookie (`docs/SECURITY.md` §5.2; `docs/API.md` Auth). Password change SHALL в своей transaction после блокировки user row повторно блокировать и проверять предъявленную session: если параллельный logout/logout-all отозвал её после guard stage, запрос SHALL дать HTTP 401 `unauthenticated` без изменения password hash, `password_changed_at`, sessions и без выдачи новой session. Revocation (logout-all, password change, role change, deactivation), закоммиченная, пока запрос прошёл session/CSRF stage, но ещё не взял блокировку строки session для idle refresh, SHALL отказывать этому запросу HTTP 401 `unauthenticated` без продления session; запрос, принятый guard до такого commit, завершается от имени принятой identity (S12-AUTH-02, `docs/SECURITY.md` §5.2).

### Scenario: S12-AUTH-02 — revocation во время запроса отказывает ему
- **GIVEN** у user две active sessions; authenticated GET первой session прошёл session stage и задержан перед idle refresh
- **WHEN** второй session выполняют logout-all либо password change, отдельно admin меняет роль или деактивирует user, затем задержанный запрос отпускают
- **THEN** задержанный запрос даёт HTTP 401 и `error_class=unauthenticated`; его cookie и дальше даёт HTTP 401

### Scenario: задержанная смена пароля не обгоняет logout-all
- **GIVEN** у user две active sessions; запрос password change прошёл session/CSRF stage и задержан перед identity-transaction
- **WHEN** параллельный logout-all завершается HTTP 204 и отзывает обе sessions, затем задержанный запрос отпускают
- **THEN** задержанный запрос даёт HTTP 401 и `error_class=unauthenticated`; password hash, `password_changed_at` и sessions не изменены; новая session не создаётся

### Scenario: SEC-S2B-04 — logout и logout-all отзывают cookie
- **GIVEN** у user несколько active sessions
- **WHEN** выполняют logout одной session и отдельно logout-all, затем повторяют authenticated GET отозванными cookies
- **THEN** mutator даёт HTTP 204; каждая отозванная cookie даёт HTTP 401 и `error_class=unauthenticated`; `session.revoked_at` не NULL

### Scenario: SEC-S2B-05 — смена пароля, роли и deactivation отзывают sessions
- **GIVEN** у user несколько sessions и одноразовые reset links
- **WHEN** table-driven выполняют password change, successful reset, role change, deactivation и reactivation
- **THEN** password change, role change и active-state PATCH дают HTTP 200; reset даёт HTTP 204; старые cookies дают HTTP 401 и `error_class=unauthenticated`; used reset token даёт HTTP 400 и `error_class=invalid_request`; reactivation не оживляет cookie

## Requirement: password policy единая, неверный текущий пароль — 400
Новый password SHALL быть 15..1024 characters по Python `len`, без composition rules и без normalization в v1 (решение D5; NIST SP 800-63B-4 для single-factor). Нарушение SHALL давать HTTP 400 `invalid_request` с `details.message_key=auth.password_policy` до Argon2; правило проверяет одна разделяемая функция, которую переиспользуют password reset (S2b3) и temporary password (S10). Неверный `current_password` в `PUT /api/v1/auth/password` (включая пустую строку — это неверный текущий пароль, а не malformed DTO) SHALL давать HTTP 400 `invalid_request` с `details.message_key=auth.current_password_invalid` (решение D6: 401 заставил бы browser сбросить session, SCREENS §2) и SHALL NOT менять `failed_attempts`, `locked_until`, sessions или password hash (`docs/API.md` Auth).

### Scenario: policy и неверный текущий пароль при смене пароля
- **GIVEN** active user с session и известным password sentinel
- **WHEN** отправляют `PUT /api/v1/auth/password` с `new_password` длиной 14, затем ровно 15, ровно 1024 и с не-ASCII characters, затем с неверным (в том числе пустым или длиннее максимума policy) `current_password` и policy-совместимым `new_password`
- **THEN** 14 characters дают HTTP 400 `invalid_request` с `auth.password_policy` без изменения hash и sessions; 15, 1024 и не-ASCII принимаются; неверный `current_password`, включая пустой и длиннее максимума policy, даёт HTTP 400 `invalid_request` с `auth.current_password_invalid` без изменения `failed_attempts`, sessions и hash

### Scenario: успешная смена пароля отзывает все sessions и выдаёт новую
- **GIVEN** у user несколько active sessions и управляемые часы
- **WHEN** выполняют `PUT /api/v1/auth/password` с верным `current_password` и policy-совместимым `new_password`
- **THEN** HTTP 200 `AuthSession`; выданы новые cookie и CSRF secret; каждая старая cookie (включая предъявленную) даёт HTTP 401 и `error_class=unauthenticated`; `password_changed_at = now`; новый hash — валидный Argon2id, принимающий новый sentinel; browser продолжает работать с новой cookie

## Requirement: password reset выполняется одноразовым подписанным token
`POST /api/v1/auth/password/reset` SHALL быть публичным (без session и CSRF) со строгим body `PasswordResetRequest`; `token` и `new_password` — plain strings без DTO-границ (F-S2b2-2/F-S2b2-8): нарушение формы JSON даёт `request.invalid`, пустой или длиннее максимума policy `new_password` — `auth.password_policy`, а пустой, длиннее небольшого фиксированного максимума или malformed `token` — тот же reset-invalid `message_key`, что и любой другой отказ token, до любого HMAC. Token SHALL иметь форму `<user_id>.<exp>.<mac>`: `exp` — Unix seconds, `mac` — unpadded base64url HMAC-SHA256 от `sqlplus:v2:reset:<user_id>:<exp>:<password_changed_at как integer microseconds>:<lower-case hex SHA-256 от UTF-8 password_hash>:<reset_epoch>` (решение D13; `v2` добавил `app_user.reset_epoch`, S12-AUTH-02) с ключом `K_reset = HKDF-SHA256(master 32-byte SQLPLUS_SECRET_KEY, info=sqlplus:v1:reset-token)` (RFC 5869, stdlib `hmac`, без новых зависимостей; одна переиспользуемая функция `hkdf_sha256`). Десятичные части канонические: `user_id` — `[1-9][0-9]{0,18}`, `exp` — `[1-9][0-9]{0,11}`; запись с ведущим нулём — тот же `auth.reset_token_invalid`. Ни `password_changed_at`, ни hash, ни `reset_epoch` в token не входят, hash не покидает процесс и не логируется; verification пересчитывает MAC из текущей строки user, а каждая запись пароля сохраняет Argon2id hash со свежей salt, поэтому успешный reset и смена пароля инвалидируют каждую ранее выданную ссылку даже при одинаковом чтении часов, без новой control-plane таблицы. Deactivation и `sqlplus sessions revoke-all` SHALL поднимать `reset_epoch`, поэтому ссылка, выданная до них, SHALL NOT оживать после reactivation; смена роли его не трогает. Lifetime — из семантики `ResetLinkRequest`: default 900 s, range 60..86400. Reset SHALL выполняться одной transaction с заблокированной строкой user (`FOR UPDATE`); token проверяется первым — форма, MAC в constant time, expiry по часам, прочитанным после блокировки в той же transaction, active user, текущие `password_changed_at`, password hash и `reset_epoch` — и только принятый token доходит до password policy. Malformed, expired, forged, replayed token и token неактивного user SHALL давать HTTP 400 `invalid_request` с одним `details.message_key=auth.reset_token_invalid` для всех причин; пароль, нарушающий policy, SHALL давать HTTP 400 `auth.password_policy` без изменений и с сохранением ссылки. Успех SHALL атомарно записывать новый Argon2id hash, `password_changed_at = now`, `failed_attempts = 0`, `locked_until = NULL`, отзывать каждую session user и не создавать session: HTTP 204 без body. Все timestamps — из часов приложения (`docs/API.md` «Users», «Auth»; `docs/SECURITY.md` §5.2, SI-11, SI-16).

### Scenario: успешный reset отзывает sessions и гасит каждую ссылку
- **GIVEN** у user несколько sessions, несколько reset links и действующий lockout; часы управляемые
- **WHEN** выполняют reset по одной ссылке, затем повторяют её и каждую ранее и позднее выданную ссылку, затем login старым и новым паролем
- **THEN** reset даёт HTTP 204 без body и без `Set-Cookie`; каждая старая cookie даёт HTTP 401 и `error_class=unauthenticated`; каждая ссылка и повтор — HTTP 400 `invalid_request`; `password_changed_at = now`, `failed_attempts=0`, `locked_until IS NULL`; старый пароль даёт 401, новый — HTTP 200; новая session не создаётся

### Scenario: смена пароля гасит неиспользованную ссылку
- **GIVEN** у user session и неиспользованная reset link
- **WHEN** выполняют `PUT /api/v1/auth/password`, затем reset по ссылке
- **THEN** смена даёт HTTP 200; reset даёт HTTP 400 `invalid_request` с `auth.reset_token_invalid`

### Scenario: D13 — ссылка одноразова при любом разрешении часов
- **GIVEN** active user; управляемые часы не двигаются
- **WHEN** выполняют reset ссылкой L1, выпускают L2, выполняют reset ссылкой L2 при том же чтении часов и повторяют L2 и L1; отдельно ставят `password_changed_at` равным чтению часов, выпускают ссылку и выполняют `PUT /api/v1/auth/password` без сдвига часов
- **THEN** оба reset дают HTTP 204 при неизменном `password_changed_at`; повтор L2 и L1 и ссылка после смены пароля дают HTTP 400 `invalid_request` с `auth.reset_token_invalid`

### Scenario: S12-AUTH-02 — deactivation и revoke-all гасят reset links
- **GIVEN** у user неиспользованные reset links, выданные admin
- **WHEN** user деактивируют и реактивируют; отдельно выполняют `sqlplus sessions revoke-all`; отдельно меняют только роль; отдельно ссылку выдают при неактивном user и затем реактивируют его
- **THEN** ссылки, выданные до deactivation или revoke-all, дают HTTP 400 `invalid_request` с `auth.reset_token_invalid` и после reactivation; `revoke-all` печатает число отозванных sessions; ссылка после revoke-all, ссылка после смены роли и ссылка, выданная при неактивном user, после reactivation дают HTTP 204

### Scenario: S12-AUTH-02 — одна ссылка, два параллельных reset
- **GIVEN** одна неиспользованная reset link
- **WHEN** два reset с разными паролями отправляют одновременно
- **THEN** ровно один даёт HTTP 204, второй — HTTP 400 `invalid_request` с `auth.reset_token_invalid`; login проходит только с паролем победителя; повтор ссылки даёт HTTP 400

### Scenario: token-negatives дают одно неразличимое 400
- **GIVEN** active user и его валидная ссылка
- **WHEN** отправляют malformed shape, `user_id` или `exp` с ведущим нулём, tampered MAC, чужой `user_id`, expired token (часы переведены за `exp`), token под другим key и валидный token деактивированного user
- **THEN** каждый запрос даёт HTTP 400 `invalid_request` с `details.message_key=auth.reset_token_invalid` и одинаковым телом кроме `trace_id`, без изменения rows и sessions

### Scenario: FALSE-REJECT CONTROL — свежая и граничные ссылки сбрасывают
- **GIVEN** active user
- **WHEN** сбрасывают пароль свежей ссылкой с default lifetime, ссылкой с 60 s minimum за мгновение до expiry, ссылкой с 86400 s maximum, затем паролями ровно 15, ровно 1024 и с не-ASCII characters
- **THEN** каждый сброс даёт HTTP 204; login каждым новым паролем даёт HTTP 200

### Scenario: policy violation на валидном token не гасит ссылку
- **GIVEN** у user валидная ссылка и active session
- **WHEN** отправляют reset с пустым, 14-character и длиннее максимума `new_password`, затем с policy-совместимым паролем по той же ссылке
- **THEN** каждый отказ — HTTP 400 `invalid_request` с `auth.password_policy` без изменения hash, `password_changed_at`, sessions; та же ссылка затем даёт HTTP 204

## Requirement: reset-mode возвращает к login после успеха
Reset-mode `/login#reset_token=…` SHALL сразу очищать fragment и хранить token только в памяти. Успешный reset SHALL очищать auth/CSRF/query cache, показывать обычную guest login form с сообщением об успехе и фокусом на login, в том числе при active session этого или другого principal. Invalid/expired/replayed token SHALL показывать одно accessible сообщение без раскрытия пользователя (`docs/SCREENS.md` §3; `plan.md` S5b).

### Scenario: S5b — reset success, active session, expiry и replay
- **GIVEN** настоящая reset link и anonymous browser либо active session этого или другого principal
- **WHEN** меняют пароль, входят новым паролем, повторяют ссылку; отдельно открывают expired link
- **THEN** success даёт HTTP 204 и guest login с focused login и сообщением; session сбрасываемого user отозвана; token отсутствует в URL/referrer/storage/console; replay/expiry дают одно focused invalid-link сообщение; reload требует повторного открытия ссылки

## Requirement: операторский CLI — admin create, reset-link, revoke-all
`sqlplus admin create --login L --display-name N` SHALL создавать активного `admin`: пароль читается с `--password-stdin` как bytes и декодируется strict UTF-8 (невалидный UTF-8 — ненулевой exit с сообщением об этом; читается не более 4 × 1024 + 2 bytes, более длинный ввод — ошибка policy без дочитывания; ровно один завершающий `\n` или `\r\n` отбрасывается, одиночный `\r` и второй terminator остаются частью пароля) или из интерактивного prompt с вводом дважды, никогда из argv; применяется единая password policy. Проверки имён SHALL NOT быть мягче DDL: login 1..128 characters и display name 1..256 characters, оба без окружающих пробелов, так что CHECK violation не превращается в общую строку ошибки. Существующий case-insensitive login — в том числе проигранная гонка на `app_user_login_ci_uq` — завершает команду ненулевым code с тем же сообщением «login already exists», ничего не создавая. `sqlplus admin reset-link --login L [--expires-in-seconds N]` SHALL печатать только `reset_url` и `expires_at` (RFC 3339, равный expiry token); `reset_url` = `SQLPLUS_PUBLIC_ORIGIN` + `/login#reset_token=<URL-encoded token>`; ссылка — ожидаемый output команды и не логируется. `sqlplus sessions revoke-all` SHALL в одной transaction сначала блокировать все строки `app_user` (`SELECT id FROM app_user ORDER BY id FOR UPDATE`, тот же порядок блокировок: user row, затем session rows), затем отзывать каждую session с `revoked_at IS NULL`, включая истёкшие, в той же transaction поднимать `reset_epoch` каждого user (гасит все выданные reset links, в том числе выпущенные через скомпрометированную admin session; S12-AUTH-02) и печатать только число отозванных sessions. Каждый путь отзыва (CLI, logout, logout-all и `revoke_user_sessions`, отзыв предъявленной cookie при login) SHALL писать `revoked_at = greatest(now, created_at)`, чтобы часы, отстающие от часов создавшего row хоста, не нарушали `session_time_order_ck`. CLI использует sync psycopg с `SQLPLUS_DATABASE_URL`; успех — exit 0; любая ошибка — ненулевой exit и одна строка stderr; ошибка аргументов (неизвестная option или subcommand, неверное целое, отсутствующий обязательный аргумент — на верхнем уровне и в каждой subcommand) SHALL давать exit 2 и одну строку stderr без значений из argv, `--help` работает как обычно; пароль (stdin и prompt), `--login` и `--display-name` SHALL подчиняться тому же правилу текста, что HTTP strict JSON (одна функция `is_contract_text`: без U+0000, кодируемы в UTF-8), нарушение — ненулевой exit с одной строкой, называющей аргумент, но не значение, ничего не создаётся; недоступная `assist` DB (сбой подключения) — одна строка о недоступности базы без DSN, host и текста driver, а ошибка driver после подключения (deadlock, lock timeout, cancel) — общая строка `<command> failed`; пароль, hash, token, key и DSN SHALL NOT появляться ни в одном output (`docs/SECURITY.md` SI-16, §7.1; `docs/API.md` «Users»).

### Scenario: LOC1 — login, отличающийся только регистром кириллицы, отклоняется
- **GIVEN** существует user с login «Пользователь»
- **WHEN** выполняют `sqlplus admin create --login пользователь --display-name LOC1 --password-stdin` с policy-совместимым паролем
- **THEN** exit ненулевой, stdout пустой, stderr — ровно строка `sqlplus: admin create: the login already exists` с завершающим newline; в `app_user` остаётся один row; unique index отклоняет прямую вставку login «пользователь» с `UniqueViolation`

### Scenario: SEC-S2B-08 / SI-16 — CLI bootstrap, replay и global revoke
- **GIVEN** чистая `assist`, затем созданный CLI admin с активными sessions
- **WHEN** пытаются bootstrap admin по HTTP (`/api/v1/bootstrap`, `/api/v1/setup`, `/api/v1/auth/register`), создают admin CLI, логинятся, повторяют used reset token и выполняют `sqlplus sessions revoke-all`
- **THEN** HTTP bootstrap даёт HTTP 404 и `error_class=not_found`; `admin create` — exit 0 без secrets в output, login работает; replay даёт HTTP 400 `invalid_request`; `revoke-all` — exit 0, каждая отозванная cookie даёт HTTP 401 и `error_class=unauthenticated`

### Scenario: admin create читает пароль как strict UTF-8 и не мягче DDL
- **GIVEN** чистая `assist`
- **WHEN** передают в `--password-stdin` невалидный UTF-8, пароль с `\r\n`, `\n`, одиночным `\r`, двумя terminators, 1024 четырёхбайтовых characters с `\r\n` и ввод длиннее 4 × 1024 + 2 bytes; передают login или display name пустые, с окружающими пробелами или длиннее границы; запускают create параллельно с незакоммиченным create того же login
- **THEN** невалидный UTF-8 и длинный ввод — ненулевой exit без создания row (длинный ввод прочитан не дальше bound + 1 byte); отбрасывается ровно один terminator; 1024 четырёхбайтовых characters принимаются; неверные имена — ненулевой exit с сообщением о границах, не общая ошибка; проигравший гонку — «login already exists», создан один row

### Scenario: CLI не повторяет argv в ошибках и держит правило текста HTTP
- **GIVEN** чистая `assist` и sentinel-значение в argv
- **WHEN** запускают CLI с неизвестной option, неверным целым, без обязательного аргумента, с неизвестной и без subcommand на каждом уровне; передают в `admin create` пароль (stdin и prompt), login или display name с U+0000 или lone surrogate; затем пароль из кириллицы и emoji; driver падает deadlock после подключения
- **THEN** ошибки аргументов — exit 2, одна строка stderr без sentinel, `--help` — exit 0; нарушение правила текста — ненулевой exit, одна строка с именем аргумента без значения, row не создан; кириллица и emoji приняты, и HTTP login с этим паролем даёт HTTP 200; deadlock — общая строка `<command> failed`, не «база недоступна»

### Scenario: revoke-all переживает сдвиг часов и отзывает истёкшие rows
- **GIVEN** session, созданная API-хостом, чьи часы на час впереди часов CLI, и истёкшая неотозванная session
- **WHEN** выполняют `sqlplus sessions revoke-all`
- **THEN** exit 0, stdout — `2`; `revoked_at` сдвинутой session равен её `created_at`, истёкшей — чтению часов CLI; сдвинутая cookie даёт HTTP 401; без доступной `assist` DB каждая команда CLI даёт одну строку stderr о недоступности базы без DSN

### Scenario: reset-link CLI печатает только ссылку и срок
- **GIVEN** active user и `SQLPLUS_PUBLIC_ORIGIN=https://testserver`
- **WHEN** выполняют `sqlplus admin reset-link --login L`, затем сбрасывают пароль по напечатанной ссылке
- **THEN** exit 0; stdout — ровно две строки: `reset_url` (origin + `/login#reset_token=` + token) и `expires_at` в RFC 3339, равный expiry token; сброс даёт HTTP 204; без origin, с некорректным origin, с неизвестным login или lifetime вне 60..86400 — ненулевой exit, одна строка stderr с причиной и без secrets

## Requirement: logout очищает cookie теми же атрибутами
`POST /api/v1/auth/logout` и `POST /api/v1/auth/logout-all` SHALL отвечать HTTP 204 без body и SHALL выдавать ровно одну строку `Set-Cookie: __Host-sqlplus_session=""; Max-Age=0; HttpOnly; Secure; SameSite=Lax; Path=/` без `Domain` (`Expires` в прошлом рядом с `Max-Age=0` допустим). Logout SHALL отзывать только текущую session; logout-all — каждую session user, включая текущую (`docs/SECURITY.md` §5.3).

### Scenario: logout и logout-all очищают cookie точной строкой
- **GIVEN** у user несколько active sessions
- **WHEN** выполняют logout одной session, затем отдельно logout-all
- **THEN** каждый mutator даёт HTTP 204 без body и ровно одну строку `Set-Cookie` `__Host-sqlplus_session=""; Max-Age=0; HttpOnly; Secure; SameSite=Lax; Path=/`; после logout отозвана только текущая session, после logout-all — каждая session user

## Requirement: сервисная операция изменения user отзывает sessions
Role change и deactivation через сервисную операцию изменения user SHALL в одной transaction с заблокированной строкой user отзывать все его sessions, а deactivation — ещё и поднимать `reset_epoch`, гася выданные reset links; reactivation SHALL NOT ничего отзывать и SHALL NOT оживлять отозванные cookie и links; неизменённое значение SHALL быть no-op без revocation (`docs/SECURITY.md` §7.0). Timestamps SHALL вычисляться часами приложения после блокировки строки. HTTP `PATCH /api/v1/admin/users/{user_id}` остаётся заглушкой до S10.

### Scenario: role change, deactivation и reactivation через сервисную операцию
- **GIVEN** у user несколько active sessions и управляемые часы
- **WHEN** сервисная операция меняет role, отдельно деактивирует, отдельно реактивирует user и повторно применяется с неизменённым значением
- **THEN** role change и deactivation отзывают все sessions: каждая отозванная cookie даёт HTTP 401 и `error_class=unauthenticated`; reactivation не оживляет отозванную cookie; no-op ничего не отзывает; `revoked_at` равен значению часов приложения

## Requirement: CSRF проверяется до role и resource ACL
Authenticated POST/PUT/PATCH/DELETE, кроме public login/reset, SHALL требовать `X-CSRF-Token`, привязанный к найденной session. Отсутствующий или чужой token SHALL давать HTTP 403 и `error_class=csrf` до lookup `report_acl` и `connection_acl`. `GET /api/v1/auth/csrf` SHALL менять только CSRF secret (`docs/SECURITY.md` §5.3, SI-12; `docs/API.md` guard order) и SHALL ротировать его, только если `Sec-Fetch-Site` отсутствует либо единственный и равен `same-origin` или `none`; другой SHALL давать HTTP 403 `csrf` после session stage без изменения `csrf_hash` (SEC-S2B-09). Idle refresh изменяющего запроса SHALL под `FOR UPDATE` строки session повторно сверять её `csrf_hash` с принятым token; logout, logout-all и password change SHALL повторять эту сверку под блокировкой в своей transaction, как и выдача reset link (`docs/specs/admin.md`). Ротация, закоммиченная до этой блокировки, SHALL давать HTTP 403 `csrf` без изменений и без отзыва session (S12-AUTH-02).

### Scenario: S12-AUTH-02 — ротация CSRF во время запроса отказывает старому token
- **GIVEN** admin `PATCH /api/v1/admin/users/{user_id}` прошёл session/CSRF stage и задержан перед idle refresh; отдельно logout, logout-all и password change прошли guard и задержаны перед своей transaction
- **WHEN** та же session ротирует CSRF через `GET /api/v1/auth/csrf`, затем задержанный запрос отпускают
- **THEN** задержанный запрос даёт HTTP 403 и `error_class=csrf`; роль, password и sessions не изменены; session продолжает работать с новым token

### Scenario: SEC-S2B-06 / SI-12 — POST без CSRF-токена не доходит до ACL
- **GIVEN** существующий report; author без `can_edit` имеет две active sessions с разными CSRF; control author имеет `can_edit` и `can_use`
- **WHEN** вызывают `PUT /api/v1/reports/{slug}/draft` с valid `PutDraftRequest` без token, с token другой session, со своим token и как authorized control
- **THEN** без/с чужим token — HTTP 403 и `error_class=csrf`, report/`report_acl`/connection lookup не вызваны; свой token без `can_edit` — HTTP 403 и `error_class=denied`, report/ACL lookup вызван, connection lookup не вызван; authorized control — HTTP 200

### Scenario: SEC-S2B-09 — cross-site навигация не ротирует CSRF
- **GIVEN** active session и token открытой вкладки
- **WHEN** `GET /api/v1/auth/csrf` приходит с `Sec-Fetch-Site` `cross-site`, `same-site`, `Same-Origin`, пустым, двумя заголовками `same-origin` и списком `same-origin, cross-site`; затем с `same-origin`, `none` и без заголовка; отдельно `cross-site` без cookie; в браузере — ссылка со страницы `127.0.0.1` на `localhost`
- **THEN** первые — HTTP 403 `csrf`, `csrf_hash` прежний, logout с прежним token — HTTP 204; `same-origin`, `none` и без заголовка — HTTP 200 с новым token; без cookie — HTTP 401; в браузере навигация несёт cookie и получает HTTP 403, а вкладка выходит с token из login
- **Verification**: `api/tests/test_csrf_fetch_site_s12.py`, `web/tests/csrf-fetch-site.spec.ts`.

## Requirement: cookie flags exact, raw secrets не покидают Set-Cookie
Cookie `__Host-sqlplus_session` SHALL иметь атрибуты `HttpOnly; Secure; SameSite=Lax; Path=/` без `Domain`. Responses и structured logs SHALL NOT содержать raw cookie, password, CSRF или reset token вне разрешённых token fields и `Set-Cookie` (`docs/SECURITY.md` §§5.3, 6.2, SI-13).

### Scenario: SEC-S2B-07 / SI-13 — sentinels не попадают в тело и логи
- **GIVEN** sentinels в password, cookie, CSRF и reset token
- **WHEN** выполняют login, CSRF rotation, reset-link issue/reset, password change и logout и проверяют responses, `Set-Cookie` и structured logs
- **THEN** login, CSRF rotation и password change дают HTTP 200; reset-link — HTTP 201; reset и logout — HTTP 204; cookie flags exact; sentinels отсутствуют вне разрешённых token fields и `Set-Cookie`

## Requirement: публичного HTTP bootstrap admin нет
Первый admin SHALL создаваться только CLI `sqlplus admin create`. Password reset token SHALL быть одноразовым. `sqlplus sessions revoke-all` SHALL быть доступен operator. Публичного HTTP bootstrap SHALL NOT существовать (`docs/SECURITY.md` SI-16; `docs/API.md` Auth/Admin).

### Scenario: SEC-S2B-08 / SI-16 — HTTP bootstrap даёт 404
- **GIVEN** clean `assist`, затем active sessions
- **WHEN** пытаются bootstrap admin по HTTP, создают admin CLI, replay used reset token и выполняют global revoke CLI
- **THEN** HTTP bootstrap даёт HTTP 404 и `error_class=not_found`; CLI success exit 0 без secrets в output; replay даёт HTTP 400 и `error_class=invalid_request`; revoked cookie даёт HTTP 401 и `error_class=unauthenticated`

## Requirement: JSON body auth-запросов разбирается строго
Request body `POST /api/v1/auth/login` SHALL разбираться строго, без FastAPI body validation и без HTTP 422 (`docs/API.md` «Base path и представления»). Body SHALL иметь media type `application/json` (параметры вроде `charset=utf-8` допустимы), SHALL декодироваться как strict UTF-8 без BOM и SHALL быть одним JSON object. Duplicate object keys, неизвестные fields, отсутствующее обязательное field, не-string значение, `NaN`/`Infinity`/`-Infinity`, строка с lone surrogate (`\ud800`) или U+0000, JSON syntax error и другой media type SHALL давать HTTP 400 и `error_class=invalid_request` с `details.message_key=request.invalid`; envelope SHALL NOT повторять отклонённый input. `LoginRequest.login` и `LoginRequest.password` SHALL быть непустыми строками; `password` длиннее 1024 characters SHALL отклоняться до Argon2id как HTTP 400. Well-formed login с password ровно 1024 characters и login в другом регистре SHALL проходить как обычный login. Raw body SHALL быть не больше 1 MiB (1 048 576 bytes); больший body SHALL давать HTTP 400 и `error_class=invalid_request` с `details.message_key=request.invalid`, остаток SHALL NOT читаться. Валидный JSON с whitespace в пределах лимита SHALL приниматься так же, как компактный.

### Scenario: strict body — malformed login даёт 400, никогда 422
- **GIVEN** active unlocked user с password ровно 1024 characters
- **WHEN** отправляют login с syntax error, duplicate key, unknown field, missing field, non-string value, `NaN`, lone surrogate, U+0000, password 1025 characters, пустыми строками, `Content-Type: text/plain` и body 1 048 577 bytes, затем well-formed login с тем же password и login в другом регистре — компактный и с 65 536 ведущими пробелами
- **THEN** каждый malformed request даёт HTTP 400 и `error_class=invalid_request` с `details.message_key=request.invalid` без отражения input; оба well-formed login дают HTTP 200

## Requirement: auth timestamps берутся из часов приложения
Все auth timestamps (`session.created_at`, `last_seen_at`, `expires_at`, `idle_expires_at`, `revoked_at`, `app_user.locked_until`) SHALL вычисляться одним injectable clock приложения (UTC, microseconds) и передаваться в SQL параметром; SQL SHALL NOT использовать для них `now()`, `current_timestamp` или column defaults. Каждое сравнение сохранённого deadline с часами и каждый записываемый timestamp SHALL использовать значение часов, прочитанное ПОСЛЕ блокировки соответствующей row в той же транзакции, что и решение: session stage (`FOR SHARE`), idle refresh и CSRF rotation (`FOR UPDATE` session row с повторной проверкой revoked/active/idle/absolute, у изменяющего запроса — и `csrf_hash`), login (`FOR UPDATE` `app_user` — и в транзакции учёта попытки, и в транзакции выдачи session) и password change (`FOR UPDATE` `app_user`, затем `FOR UPDATE` session row предъявленной session с той же повторной проверкой). Wire timestamps SHALL быть RFC 3339 UTC с суффиксом `Z` и шестью цифрами microseconds (`docs/API.md` «Идентификаторы и время»).

### Scenario: frozen clock задаёт времена session
- **GIVEN** управляемые часы приложения на момент `t0`
- **WHEN** выполняют успешный login
- **THEN** HTTP 200; `created_at = last_seen_at = t0`, `expires_at = t0 + 12 hours`, `idle_expires_at = t0 + 30 minutes`; `session_expires_at` и `idle_expires_at` в response — те же моменты в формате `YYYY-MM-DDTHH:MM:SS.ffffffZ`

### Scenario: задержанный idle refresh не оживляет истёкшую session
- **GIVEN** request A прошёл session stage на 29-й минуте и задержан перед idle refresh
- **WHEN** часы переходят на `idle_expires_at`, request B с той же cookie получает ответ, затем A отпускают
- **THEN** B и A дают HTTP 401 и `error_class=unauthenticated`; cookie после этого даёт HTTP 401; session row не изменена

## Requirement: строка Set-Cookie session фиксирована
Успешный login SHALL выдавать ровно одну строку `Set-Cookie: __Host-sqlplus_session=<token>; HttpOnly; Secure; SameSite=Lax; Path=/`, где `<token>` — unpadded base64url от 32 bytes CSPRNG. Строка SHALL NOT содержать `Domain`, `Max-Age` или `Expires`: expiry обеспечивает сервер. CSRF token SHALL иметь ту же форму, а `token_hash`/`csrf_hash` SHALL быть SHA-256 ASCII bytes wire-строки. `ip` и `user_agent` session SHALL оставаться NULL: v1 не хранит client data (`docs/SECURITY.md` §5.3).

### Scenario: cookie line exact
- **GIVEN** active unlocked user
- **WHEN** выполняют успешный login
- **THEN** HTTP 200; единственный `Set-Cookie` равен `__Host-sqlplus_session=<token>; HttpOnly; Secure; SameSite=Lax; Path=/`, `<token>` — 43 символа base64url без `=`; session row имеет `ip IS NULL` и `user_agent IS NULL`

## Requirement: S12-WEB-01 — session cookie под префиксом `__Host-` читается по точному имени
Session cookie SHALL называться `__Host-sqlplus_session`: под этим префиксом browser не примет cookie с этим именем от соседнего subdomain, потому что требует `Secure`, `Path=/` и отсутствия `Domain`. Session stage SHALL читать cookie из всех полей `Cookie` сам: имя сравнивается побайтно, вокруг имени и значения отбрасываются только SP и HTAB, значение не раскавычивается. Имя с любым отличием (старое `sqlplus_session`, Unicode whitespace по краям, другой регистр, percent-encoding) SHALL NOT давать session; два значения этого имени в одном поле или в разных SHALL давать HTTP 401 `unauthenticated`, какое бы из них ни было действующим (`docs/SECURITY.md` §5.3, §10 S12-WEB-01).

### Scenario: S12-WEB-01 — подброшенная cookie не становится session
- **GIVEN** действующие sessions victim и tosser
- **WHEN** `GET /api/v1/auth/me` получает token victim под старым именем, под точным именем с U+00A0, U+0085 или U+001C впереди или с U+00A0 в конце, в нижнем или верхнем регистре, percent-encoded или в кавычках; затем оба token под точным именем в одном поле в любом порядке и в двух полях, один token дважды, token рядом с malformed значением
- **THEN** каждый ответ — HTTP 401 `unauthenticated`

### Scenario: S12-WEB-01 — подлинная cookie не теряется среди посторонних
- **GIVEN** действующие sessions victim и tosser
- **WHEN** token victim под точным именем приходит один, среди посторонних cookies, во втором поле `Cookie` или рядом с token tosser под именем с U+00A0 или U+0085 впереди либо под старым именем
- **THEN** HTTP 200, `login` — victim; logout очищает cookie строкой `__Host-sqlplus_session=""; Max-Age=0; HttpOnly; Secure; SameSite=Lax; Path=/`, и тот же token даёт HTTP 401

## Requirement: истёкший lock и неактивный user при login
После окончания lock первая неверная попытка SHALL начинать новое окно из пяти попыток: `failed_attempts=1`, `locked_until=NULL`, HTTP 401 и `error_class=unauthenticated`; пятая неверная попытка нового окна SHALL снова ставить lock на 15 minutes. Login неактивного user SHALL обрабатываться как login неизвестного: dummy Argon2id verify, HTTP 401 и `error_class=unauthenticated` с тем же телом, в том числе при действующем `locked_until`, без изменения `failed_attempts` и `locked_until`. Lockout `docs/SECURITY.md` §5.1 описан для active user, а `is_active=false` по `docs/API.md` «Session, CSRF, role и ACL» даёт 401; lock-состояние login не раскрывает ни для active, ни для деактивированной учётной записи: обе отвечают тем же 401 (S12-AUTH-01).

### Scenario: истёкший lock начинает новое окно попыток
- **GIVEN** user после пяти неверных попыток и управляемые часы, сдвинутые на 15 minutes
- **WHEN** вводят неверный password, ещё четыре неверных, затем правильный во время нового lock и после него
- **THEN** первая неверная попытка даёт HTTP 401 и `error_class=unauthenticated`, `failed_attempts=1`, `locked_until IS NULL`; после пятой `locked_until = now + 15 minutes`; правильный password во время lock даёт тот же HTTP 401 и `error_class=unauthenticated`, после lock — HTTP 200

### Scenario: неактивный user с действующим lock получает тот же 401
- **GIVEN** inactive user с `failed_attempts=5` и `locked_until` в будущем
- **WHEN** вводят его правильный password
- **THEN** HTTP 401 и `error_class=unauthenticated`, тело совпадает с ответом на неизвестный login кроме `trace_id`; `failed_attempts` и `locked_until` не изменились; session не создана
