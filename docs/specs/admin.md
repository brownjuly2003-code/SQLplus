# Capability: admin

## Requirement: /admin доступен только роли admin
Каждый `/api/v1/admin/*` и UI `/admin/*` SHALL требовать role admin. Author/viewer с валидным CSRF SHALL получать HTTP 403 и `error_class=denied` без side effects; пункт меню SHALL быть скрыт (`docs/ACCEPTANCE.md` UX-8; `docs/API.md` Admin; `docs/SCREENS.md` §6).

### Scenario: SEC-S10-01 — author на admin API и UI получает 403
- **GIVEN** active author session с valid CSRF
- **WHEN** вызывают каждый class `/api/v1/admin/*` и direct UI route `/admin/*`
- **THEN** API даёт HTTP 403 и `error_class=denied`; UI не показывает data/menu (`route.forbidden`); handler side effects отсутствуют

## Requirement: чужой run status скрыт, журнал только admin
`GET /runs/{trace_id}` SHALL быть доступен owner и admin. Общий journal SHALL быть только admin. Чужой trace для author SHALL давать HTTP 403 и `error_class=denied` (`docs/SECURITY.md` SI-18; `docs/API.md` Runs).

### Scenario: SEC-S10-02 — чужой trace 403, journal author 403
- **GIVEN** author знает чужой trace; admin и owner — controls
- **WHEN** читают status и общий journal
- **THEN** чужой trace даёт HTTP 403 и `error_class=denied`; owner/admin дают HTTP 200; admin journal для author даёт HTTP 403 и `error_class=denied`

## Requirement: purge удаляет только eligible terminal и expired session
Retention purge SHALL требовать CSRF и admin. SHALL удалять только terminal runs старше `keep_days` и expired sessions; running runs и immutable history SHALL сохраняться (`docs/DATA_MODEL.md` Retention; `docs/SECURITY.md` SI-12, SI-18).

### Scenario: SEC-S10-03 — purge без CSRF 403, valid не трогает running
- **GIVEN** есть running run, old terminal run, expired/active sessions и immutable history
- **WHEN** purge без CSRF, затем valid dry-run и run
- **THEN** без CSRF HTTP 403 и `error_class=csrf`; valid HTTP 200; удалены только eligible terminal/expired rows; history и running сохранены

## Requirement: admin DTO не содержит secret envelope
Admin list/detail/journal SHALL отдавать только configured booleans и safe grant metadata. Secret, envelope, `env_var` и auth token SHALL NOT появляться в responses и logs (`docs/SECURITY.md` SI-14, SI-17; `docs/API.md` ConnectionAdmin/ExtensionAdmin).

### Scenario: SEC-S10-04 — admin responses без secret sentinels
- **GIVEN** secret/auth sentinels уже сохранены
- **WHEN** просматривают все admin list/detail/journal responses и logs
- **THEN** HTTP 200; только configured booleans и safe grant metadata; ни одного secret/envelope/env sentinel

## Requirement: CI dependency/license/SBOM gate не пропускает violation
CI SHALL выполнять dependency/license audit и создавать SBOM. Violating fixture SHALL завершаться nonzero; clean graph SHALL содержать SBOM без secrets (`docs/SECURITY.md` SI-19; `plan.md` S12/S14b).

### Scenario: SEC-S10-06 / SI-19 — violating fixture nonzero, clean SBOM
- **GIVEN** dependency с test advisory/license policy violation и clean control
- **WHEN** запускают CI dependency/license/SBOM gate
- **THEN** HTTP n/a; violating fixture exit nonzero; clean graph exit 0 и содержит SBOM; secrets отсутствуют в artifact
