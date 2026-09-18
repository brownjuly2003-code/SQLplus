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
Active session SHALL требовать `revoked_at IS NULL`, active user и `now` строго раньше обоих expiry. Logout SHALL отзывать только текущую session; logout-all, password change/reset, смена роли и deactivation SHALL отзывать предусмотренные sessions. Reactivation SHALL NOT оживлять отозванную cookie (`docs/SECURITY.md` §5.2; `docs/API.md` Auth).

### Scenario: SEC-S2B-04 — logout и logout-all отзывают cookie
- **GIVEN** у user несколько active sessions
- **WHEN** выполняют logout одной session и отдельно logout-all, затем повторяют authenticated GET отозванными cookies
- **THEN** mutator даёт HTTP 204; каждая отозванная cookie даёт HTTP 401 и `error_class=unauthenticated`; `session.revoked_at` не NULL

### Scenario: SEC-S2B-05 — смена пароля, роли и deactivation отзывают sessions
- **GIVEN** у user несколько sessions и одноразовые reset links
- **WHEN** table-driven выполняют password change, successful reset, role change, deactivation и reactivation
- **THEN** password change, role change и active-state PATCH дают HTTP 200; reset даёт HTTP 204; старые cookies дают HTTP 401 и `error_class=unauthenticated`; used reset token даёт HTTP 400 и `error_class=invalid_request`; reactivation не оживляет cookie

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
