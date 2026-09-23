# Capability: auth

## Requirement: пароль хранится как Argon2id, lockout сериализуется
Сервис SHALL хранить только Argon2id в `app_user.password_hash` и SHALL NOT возвращать или логировать plaintext либо hash. Пять неверных попыток активного user SHALL атомарно выставлять `locked_until = now + 15 minutes`; пока lock действует, login SHALL отвечать HTTP 423 и `error_class=locked` без поля `locked_until`. Неизвестный login и неверный пароль SHALL давать одинаковый HTTP 401 и `error_class=unauthenticated` (`docs/SECURITY.md` §5.1, SI-09; `docs/API.md` «Классы ошибок»).

### Scenario: SEC-S2B-02 / SI-09 — lockout после пяти неверных паролей
- **GIVEN** active unlocked user с известным password sentinel и управляемыми часами
- **WHEN** проверяют stored hash, затем пять раз вводят неверный password, шестой раз во время lock и после 15 минут — правильный password
- **THEN** `password_hash` — валидный Argon2id, raw sentinel в row отсутствует; попытки 1–5 дают HTTP 401 и `error_class=unauthenticated`; во время lock HTTP 423 и `error_class=locked` без `locked_until`; после окна правильный login даёт HTTP 200, `failed_attempts=0` и новую `session` row

## Requirement: login выдаёт новые session и CSRF secrets
Успешный login SHALL создавать новые session и CSRF secrets из CSPRNG и SHALL NOT переиспользовать предъявленную cookie. В `session` SHALL храниться только 32-byte SHA-256 (`token_hash`, `csrf_hash`). Idle TTL SHALL быть 30 минут, absolute TTL — 12 часов; `expires_at` SHALL NOT сдвигаться (`docs/SECURITY.md` §5.2, SI-10; `docs/DATA_MODEL.md` Identity).

### Scenario: SEC-S2B-01 / SI-10 — login не принимает attacker-fixed cookie
- **GIVEN** browser предъявляет attacker-fixed cookie; harness захватывает выданные session и CSRF secrets
- **WHEN** выполняют успешный login, затем `GET /api/v1/auth/csrf` и `GET /api/v1/auth/me` с новой и со старой cookie
- **THEN** login, CSRF и новая cookie дают HTTP 200; старая cookie даёт HTTP 401 и `error_class=unauthenticated`; выданные secrets различны и отсутствуют в БД; `token_hash` и `csrf_hash` имеют по 32 bytes и равны SHA-256 соответствующих secrets

### Scenario: SEC-S2B-03 / SI-11 — idle и absolute expiry не реактивируются
- **GIVEN** session создана при frozen clock с `idle_expires_at` и `expires_at`
- **WHEN** вызывают authenticated GET до границ, на `now >= idle_expires_at`, на `now >= expires_at` и idle refresh перед absolute limit
- **THEN** до границы HTTP 200; при `now >=` любой границы HTTP 401 и `error_class=unauthenticated`; `expires_at` не сдвинут; expired/revoked row не становится active

## Requirement: logout и смена identity отзывают предусмотренные sessions
Active session SHALL требовать `revoked_at IS NULL`, active user и `now` строго раньше обоих expiry. Logout SHALL отзывать только текущую session; logout-all, password change/reset, смена роли и deactivation SHALL отзывать предусмотренные sessions. Reactivation SHALL NOT оживлять отозванную cookie (`docs/SECURITY.md` §5.2; `docs/API.md` Auth). Password change SHALL в своей transaction после блокировки user row повторно блокировать и проверять предъявленную session: если параллельный logout/logout-all отозвал её после guard stage, запрос SHALL дать HTTP 401 `unauthenticated` без изменения password hash, `password_changed_at`, sessions и без выдачи новой session.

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

## Requirement: logout очищает cookie теми же атрибутами
`POST /api/v1/auth/logout` и `POST /api/v1/auth/logout-all` SHALL отвечать HTTP 204 без body и SHALL выдавать ровно одну строку `Set-Cookie: sqlplus_session=""; Max-Age=0; HttpOnly; Secure; SameSite=Lax; Path=/` без `Domain` (`Expires` в прошлом рядом с `Max-Age=0` допустим). Logout SHALL отзывать только текущую session; logout-all — каждую session user, включая текущую (`docs/SECURITY.md` §5.3).

### Scenario: logout и logout-all очищают cookie точной строкой
- **GIVEN** у user несколько active sessions
- **WHEN** выполняют logout одной session, затем отдельно logout-all
- **THEN** каждый mutator даёт HTTP 204 без body и ровно одну строку `Set-Cookie` `sqlplus_session=""; Max-Age=0; HttpOnly; Secure; SameSite=Lax; Path=/`; после logout отозвана только текущая session, после logout-all — каждая session user

## Requirement: сервисная операция изменения user отзывает sessions
Role change и deactivation через сервисную операцию изменения user SHALL в одной transaction с заблокированной строкой user отзывать все его sessions; reactivation SHALL NOT ничего отзывать и SHALL NOT оживлять отозванные cookie; неизменённое значение SHALL быть no-op без revocation (`docs/SECURITY.md` §7.0). Timestamps SHALL вычисляться часами приложения после блокировки строки. HTTP `PATCH /api/v1/admin/users/{user_id}` остаётся заглушкой до S10.

### Scenario: role change, deactivation и reactivation через сервисную операцию
- **GIVEN** у user несколько active sessions и управляемые часы
- **WHEN** сервисная операция меняет role, отдельно деактивирует, отдельно реактивирует user и повторно применяется с неизменённым значением
- **THEN** role change и deactivation отзывают все sessions: каждая отозванная cookie даёт HTTP 401 и `error_class=unauthenticated`; reactivation не оживляет отозванную cookie; no-op ничего не отзывает; `revoked_at` равен значению часов приложения

## Requirement: CSRF проверяется до role и resource ACL
Authenticated POST/PUT/PATCH/DELETE, кроме public login/reset, SHALL требовать `X-CSRF-Token`, привязанный к найденной session. Отсутствующий или чужой token SHALL давать HTTP 403 и `error_class=csrf` до lookup `report_acl` и `connection_acl`. `GET /api/v1/auth/csrf` SHALL менять только CSRF secret (`docs/SECURITY.md` §5.3, SI-12; `docs/API.md` guard order).

### Scenario: SEC-S2B-06 / SI-12 — POST без CSRF-токена не доходит до ACL
- **GIVEN** существующий report; author без `can_edit` имеет две active sessions с разными CSRF; control author имеет `can_edit` и `can_use`
- **WHEN** вызывают `PUT /api/v1/reports/{slug}/draft` с valid `PutDraftRequest` без token, с token другой session, со своим token и как authorized control
- **THEN** без/с чужим token — HTTP 403 и `error_class=csrf`, report/`report_acl`/connection lookup не вызваны; свой token без `can_edit` — HTTP 403 и `error_class=denied`, report/ACL lookup вызван, connection lookup не вызван; authorized control — HTTP 200

## Requirement: cookie flags exact, raw secrets не покидают Set-Cookie
Cookie `sqlplus_session` SHALL иметь атрибуты `HttpOnly; Secure; SameSite=Lax; Path=/` без `Domain`. Responses и structured logs SHALL NOT содержать raw cookie, password, CSRF или reset token вне разрешённых token fields и `Set-Cookie` (`docs/SECURITY.md` §§5.3, 6.2, SI-13).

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
Все auth timestamps (`session.created_at`, `last_seen_at`, `expires_at`, `idle_expires_at`, `revoked_at`, `app_user.locked_until`) SHALL вычисляться одним injectable clock приложения (UTC, microseconds) и передаваться в SQL параметром; SQL SHALL NOT использовать для них `now()`, `current_timestamp` или column defaults. Каждое сравнение сохранённого deadline с часами и каждый записываемый timestamp SHALL использовать значение часов, прочитанное ПОСЛЕ блокировки соответствующей row в той же транзакции, что и решение: session stage (`FOR SHARE`), idle refresh и CSRF rotation (`FOR UPDATE` session row с повторной проверкой revoked/active/idle/absolute), login (`FOR UPDATE` `app_user`) и password change (`FOR UPDATE` `app_user`, затем `FOR UPDATE` session row предъявленной session с той же повторной проверкой). Wire timestamps SHALL быть RFC 3339 UTC с суффиксом `Z` и шестью цифрами microseconds (`docs/API.md` «Идентификаторы и время»).

### Scenario: frozen clock задаёт времена session
- **GIVEN** управляемые часы приложения на момент `t0`
- **WHEN** выполняют успешный login
- **THEN** HTTP 200; `created_at = last_seen_at = t0`, `expires_at = t0 + 12 hours`, `idle_expires_at = t0 + 30 minutes`; `session_expires_at` и `idle_expires_at` в response — те же моменты в формате `YYYY-MM-DDTHH:MM:SS.ffffffZ`

### Scenario: задержанный idle refresh не оживляет истёкшую session
- **GIVEN** request A прошёл session stage на 29-й минуте и задержан перед idle refresh
- **WHEN** часы переходят на `idle_expires_at`, request B с той же cookie получает ответ, затем A отпускают
- **THEN** B и A дают HTTP 401 и `error_class=unauthenticated`; cookie после этого даёт HTTP 401; session row не изменена

## Requirement: строка Set-Cookie session фиксирована
Успешный login SHALL выдавать ровно одну строку `Set-Cookie: sqlplus_session=<token>; HttpOnly; Secure; SameSite=Lax; Path=/`, где `<token>` — unpadded base64url от 32 bytes CSPRNG. Строка SHALL NOT содержать `Domain`, `Max-Age` или `Expires`: expiry обеспечивает сервер. CSRF token SHALL иметь ту же форму, а `token_hash`/`csrf_hash` SHALL быть SHA-256 ASCII bytes wire-строки. `ip` и `user_agent` session SHALL оставаться NULL: v1 не хранит client data (`docs/SECURITY.md` §5.3).

### Scenario: cookie line exact
- **GIVEN** active unlocked user
- **WHEN** выполняют успешный login
- **THEN** HTTP 200; единственный `Set-Cookie` равен `sqlplus_session=<token>; HttpOnly; Secure; SameSite=Lax; Path=/`, `<token>` — 43 символа base64url без `=`; session row имеет `ip IS NULL` и `user_agent IS NULL`

## Requirement: истёкший lock и неактивный user при login
После окончания lock первая неверная попытка SHALL начинать новое окно из пяти попыток: `failed_attempts=1`, `locked_until=NULL`, HTTP 401 и `error_class=unauthenticated`; пятая неверная попытка нового окна SHALL снова ставить lock на 15 minutes. Login неактивного user SHALL обрабатываться как login неизвестного: dummy Argon2id verify, HTTP 401 и `error_class=unauthenticated` с тем же телом, в том числе при действующем `locked_until`, без изменения `failed_attempts` и `locked_until`. Lockout `docs/SECURITY.md` §5.1 описан для active user, а `is_active=false` по `docs/API.md` «Session, CSRF, role и ACL» даёт 401; поэтому HTTP 423 получает только active user, и login не раскрывает lock-состояние деактивированной учётной записи.

### Scenario: истёкший lock начинает новое окно попыток
- **GIVEN** user после пяти неверных попыток и управляемые часы, сдвинутые на 15 minutes
- **WHEN** вводят неверный password, ещё четыре неверных, затем правильный во время нового lock и после него
- **THEN** первая неверная попытка даёт HTTP 401 и `error_class=unauthenticated`, `failed_attempts=1`, `locked_until IS NULL`; после пятой `locked_until = now + 15 minutes`; правильный password во время lock даёт HTTP 423 и `error_class=locked`, после lock — HTTP 200

### Scenario: неактивный user с действующим lock получает 401, а не 423
- **GIVEN** inactive user с `failed_attempts=5` и `locked_until` в будущем
- **WHEN** вводят его правильный password
- **THEN** HTTP 401 и `error_class=unauthenticated`, тело совпадает с ответом на неизвестный login кроме `trace_id`; `failed_attempts` и `locked_until` не изменились; session не создана
