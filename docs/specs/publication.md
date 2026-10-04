# Capability: publication

## Requirement: publish требует can_publish независимо от can_edit
`POST` publish/retire SHALL требовать `can_publish`. `can_edit` без `can_publish` SHALL давать HTTP 403 и `error_class=denied` без `publication_event` (`docs/API.md` Publish; `docs/DATA_MODEL.md` publication_event; `docs/SECURITY.md` SI-02).

### Scenario: SEC-S4B-01 — can_edit без can_publish не публикует
- **GIVEN** author имеет `can_edit`, но не `can_publish`; control отличается только этим правом
- **WHEN** публикуют sealed revision
- **THEN** control даёт HTTP 200; negative даёт HTTP 403 и `error_class=denied`; `publication_event` не добавлен; `report.published_revision_id` не изменён

## Requirement: admin не обходит report и connection ACL
Role admin SHALL NOT заменять `can_view` на published run и SHALL NOT заменять `can_use` на preview/publish. Published run с `can_view` SHALL NOT требовать `can_use` (`docs/SECURITY.md` SI-02, SI-21; `docs/API.md` guards).

### Scenario: SEC-S4B-02 — table-driven admin не обходит applicable ACL
- **GIVEN** table-driven admin; все остальные guards разрешены, в каждом case изменено одно право
- **WHEN** A: run без `can_view`; B: run с `can_view`, но без `can_use`; C: preview/publish без `can_use`
- **THEN** A: HTTP 403 и `error_class=denied`, target не вызван; B: HTTP 200, viewer path не требует `can_use`; C: HTTP 403 и `error_class=denied`, target не вызван

## Requirement: нельзя снять последнего can_manage_acl
Full replacement ACL, удаляющий последнее effective `can_manage_acl`, SHALL давать HTTP 409 и `error_class=conflict` и SHALL NOT менять `report_acl` (`docs/DATA_MODEL.md` report_acl; `docs/API.md` ACL).

### Scenario: SEC-S4B-03 — удаление последнего manager даёт 409
- **GIVEN** caller управляет ACL и является последним effective `can_manage_acl`
- **WHEN** full replacement удаляет последнее такое право
- **THEN** HTTP 409 и `error_class=conflict`; прежний ACL сохранён

## Requirement: несовместимый target param contract блокирует publish
Publish target revision, чей `param_contract_hash` не совпадает с published source `revision_link`, SHALL давать HTTP 409 и `error_class=conflict` с safe slugs и SHALL NOT менять current publication (`docs/DATA_MODEL.md` Seal; `docs/API.md` Publish).

### Scenario: SEC-S4B-04 — несовместимый hash цели не публикуется
- **GIVEN** published source link хранит старый target contract
- **WHEN** публикуют несовместимую target revision
- **THEN** HTTP 409 и `error_class=conflict` с safe slugs; current publication и events не изменены

## Requirement: Idempotency-Key replay без второго события
Повтор seal/publish с тем же scoped `Idempotency-Key` и тем же semantic body SHALL возвращать тот же revision/event. Иной body с тем же key SHALL давать HTTP 409 и `error_class=idempotency_conflict` (`docs/API.md` Seal/Publish; `docs/DATA_MODEL.md` seal_idempotency_key).

### Scenario: SEC-S4B-05 — same body replay, иной body conflict
- **GIVEN** первый seal/publish уже committed
- **WHEN** replay key с тем же и затем иным semantic body
- **THEN** same body: seal HTTP 201, publish HTTP 200 и тот же event/revision; иной body: HTTP 409 и `error_class=idempotency_conflict`; второго `publication_event` нет

UI Seal/Publish/Retire SHALL требовать подтверждение и создавать отдельный
Idempotency-Key один раз на подтверждённое действие. Двойная активация SHALL
отправлять одно действие; автоматический повтор после сетевого сбоя до ответа
SHALL использовать тот же key/body. Новое подтверждение SHALL создавать новый
ключ. Publish SHALL показывать выбранную ревизию (по умолчанию последнюю sealed
для текущего draft version, иначе последнюю sealed отчёта). Retire SHALL
передавать current published revision. Успех SHALL обновлять catalog status,
номер published revision и draft version, объявлять ревизию через aria-live и
возвращать фокус к действию. Published SHALL иметь ссылку `/r/$slug`.
`publication.incompatible_contract` SHALL показывать safe slugs из details
как текст; отказ SHALL NOT менять публикацию.
Если свежее чтение перед Retire не содержит published_revision_id, UI SHALL обновить строку статуса, не открывать подтверждение и не отправлять POST, объявить «Опубликованной ревизии нет: отчёт уже снят с публикации.» и вернуть фокус к Seal; отсутствие revision_id при подтверждении Publish/Retire SHALL закрыть диалог без POST и объявить причину.

### Scenario: S7a4 — публикация и снятие через редактор
- **GIVEN** author имеет can_publish и sealed revision; viewer получает can_view через API
- **WHEN** author подтверждает Publish; viewer открывает отфильтрованный каталог и `/r/$slug`; затем author подтверждает Retire
- **THEN** published report доступен viewer и рендерит grid; Retire показывает retired и исключает report из viewer catalog; replay Publish сохраняет event_id без второго события

### Scenario: S7a4 — конкурентное снятие публикации
- **GIVEN** editor показывает published report, который другая сессия уже сняла с публикации
- **WHEN** author выбирает ещё включённый Retire в устаревшем меню
- **THEN** свежее чтение показывает retired без published revision; подтверждение не открывается, POST retire не отправляется; aria-live объявляет отсутствие публикации, фокус возвращается к Seal

## Requirement: sealed aggregate иммутабелен вне HTTP
Прямой DB UPDATE/DELETE `report_revision`, `revision_*` и `publication_event` SHALL получать SQLSTATE 55000 от immutability trigger (`docs/DATA_MODEL.md` triggers; `docs/SECURITY.md` SI-18).

### Scenario: SEC-S4B-06 — прямой UPDATE sealed row даёт SQLSTATE 55000
- **GIVEN** sealed aggregate и publication event существуют
- **WHEN** пытаются прямой DB UPDATE/DELETE вне HTTP
- **THEN** HTTP n/a; SQLSTATE 55000; rows и history неизменны
