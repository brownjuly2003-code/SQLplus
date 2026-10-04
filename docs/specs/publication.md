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

## Requirement: ACL precondition предотвращает потерянное изменение
PUT report ACL SHALL принимать optional `expected_entries` с теми же strict
правилами и unique principals, что у `entries`; explicit null SHALL давать
400 invalid_request. После report row lock и повторного can_manage_acl SHALL
отдельно читать stored ACL и сравнивать набор principals (role либо integer
user id) и шесть boolean, игнорируя порядок. Несовпадение SHALL давать
409 conflict с message_key `acl.changed`, не меняя rows, даже если entries
равны stored ACL. Проверка SHALL предшествовать lookup user ids из entries
и проверке последнего manager; expected ids SHALL NOT искаться в app_user.
Без поля SHALL оставаться unconditional replacement прежних клиентов.
UI SHALL всегда передавать loaded precondition; GET/PUT responses SHALL
сохранять ровно report_id и entries. Оба списка SHALL входить в лимит body 1 MiB.

### Scenario: ACL1 — устаревший ACL не возвращает отозванное право
- **GIVEN** два manager прочитали один ACL, второй уже заменил его: добавил principal, снял одно из шести прав у существующего principal либо удалил principal
- **WHEN** первый сохраняет с прежним expected_entries; отдельно body равен текущим rows, удаляет последнего manager либо содержит unknown user id
- **THEN** каждый stale PUT даёт 409 conflict / acl.changed, ACL второго manager сохранён; снятое право и удалённый principal не возвращаются

### Scenario: ACL1 — два конкурентных PUT имеют одного победителя
- **GIVEN** два manager с отдельными сессиями имеют одинаковый expected_entries; третья транзакция держит report row lock
- **WHEN** оба PUT с разными entries ожидают Lock в pg_stat_activity, затем holder освобождает report
- **THEN** ровно один PUT даёт 200, другой 409 conflict / acl.changed; stored rows точно равны ACL победителя

### Scenario: ACL1 — допустимые сохранения не отвергаются
- **GIVEN** legacy PUT без expected_entries; отдельно свежий GET после чужой замены, иной порядок expected list, entries прошлого PUT, изменение ACL другого report либо display_name/is_active пользователя
- **WHEN** сохраняют допустимые entries с effective manager
- **THEN** legacy PUT остаётся unconditional даже после чужой замены; свежая/переставленная precondition и прошлый PUT response принимаются с 200; другой report и user metadata не вызывают конфликт

### Scenario: ACL1 — право, отозванное до блокировки, даёт 403, а не acl.changed
- **GIVEN** manager прошёл guard; третья транзакция держит report row lock, его PUT с expected_entries ожидает Lock в pg_stat_activity; control отличается только тем, что право не отзывают
- **WHEN** прямым UPDATE снимают его can_manage_acl, затем holder освобождает report
- **THEN** control даёт HTTP 200; negative даёт HTTP 403 и `error_class=denied`, а не 409 acl.changed; rows равны состоянию после отзыва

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
