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
Publish target revision, чей `param_contract_hash` не совпадает с published source `revision_link`, SHALL давать HTTP 409 и `error_class=conflict` с safe slugs и SHALL NOT менять current publication (`docs/DATA_MODEL.md` Seal; `docs/API.md` Publish). Details SHALL называть только reports, которые publisher видит (`can_edit` либо published + `can_view`); невидимый SHALL блокировать publish так же, без slug и trigger column.

### Scenario: SEC-S4B-04 — несовместимый hash цели не публикуется
- **GIVEN** published source link хранит старый target contract
- **WHEN** публикуют несовместимую target revision
- **THEN** HTTP 409 и `error_class=conflict` с safe slugs; current publication и events не изменены

## Requirement: link называет только цель, которую видит автор
Автор видит report, как GET report: с `can_edit` в любом состоянии, с `can_view` — опубликованный. `PUT draft` SHALL принимать новую цель link, только если автор её видит; неизвестный id и невидимый report SHALL давать один HTTP 400 `invalid_request`. Цель, уже сохранённая в draft, SHALL оставаться после потери права. Seal SHALL отвечать невидимой цели тем же HTTP 409 `conflict`, что неизвестной или с другим hash, до сравнения mapping с параметрами цели (`docs/API.md` LinkSpec; `docs/SECURITY.md` SEC-S4B-07; ревью 2026-10-24, находка 6).

### Scenario: SEC-S4B-07 — link и publish не раскрывают невидимый report
- **GIVEN** author без прав на published target, с `can_view` на unpublished target и с `can_edit` на третий; неизвестный id; отдельно два published source с links на report author, из которых author видит один
- **WHEN** author сохраняет draft с каждой целью, затем теряет право на сохранённую; seal-ит link на цель со stale hash, с неверным именем параметра до и после потери права; публикует несовместимую ревизию своего report
- **THEN** неизвестный id, невидимая и unpublished цели — один HTTP 400; цель по `can_edit` и сохранённая после потери права — HTTP 200; seal невидимой цели — тот же HTTP 409, что stale hash, а не 400 по имени параметра, и revision не создана; publish — HTTP 409 со slug только видимого source, без обоих — пустой список; публикация не изменена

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
как текст; без видимых slugs SHALL показывать
`publication.incompatible_contract_hidden` без списка (ревью 2026-10-24,
находка 6); отказ SHALL NOT менять публикацию.
Если свежее чтение перед Retire не содержит published_revision_id, UI SHALL обновить строку статуса, не открывать подтверждение и не отправлять POST, объявить «Опубликованной ревизии нет: отчёт уже снят с публикации.» и вернуть фокус к Seal; отсутствие revision_id при подтверждении Publish/Retire SHALL закрыть диалог без POST и объявить причину.

### Scenario: S7a4 — публикация и снятие через редактор
- **GIVEN** author имеет can_publish и sealed revision; viewer получает can_view через API
- **WHEN** author подтверждает Publish; viewer открывает отфильтрованный каталог и `/r/$slug`; затем author подтверждает Retire
- **THEN** published report доступен viewer и рендерит grid; Retire показывает retired и исключает report из viewer catalog; replay Publish сохраняет event_id без второго события

### Scenario: S7a4 — конкурентное снятие публикации
- **GIVEN** editor показывает published report, который другая сессия уже сняла с публикации
- **WHEN** author выбирает ещё включённый Retire в устаревшем меню
- **THEN** свежее чтение показывает retired без published revision; подтверждение не открывается, POST retire не отправляется; aria-live объявляет отсутствие публикации, фокус возвращается к Seal

### Scenario: S7a4 — 409 publish без видимых отчётов
- **GIVEN** author подтверждает Publish sealed revision; связанные отчёты несовместимы
- **WHEN** `409` называет пустой список, затем видимый и небезопасный slug
- **THEN** пустой список даёт `publication.incompatible_contract_hidden` без списка; второй ответ — `publication.incompatible_contract` и только безопасный slug текстом; статус остаётся draft

## Requirement: история ревизий и откат через UI не меняют публикацию
Экран `/authoring/$slug/history` SHALL показывать ревизии отчёта от новой к
старой страницами по 20, отмечая текущую опубликованную ревизию и ревизию,
чьё последнее publication event — retire. Выбранная ревизия и сторона
сравнения SHALL храниться в URL как десятичные строки без округления; сторона
по умолчанию — предыдущая ревизия — в URL SHALL NOT записываться. Экран SHALL
показывать unified diff SQL, отличия параметров, колонок, связей и настроек
и полное содержимое выбранной ревизии; всё содержимое ревизий SHALL
выводиться как текст, не как разметка. Первая ревизия SHALL показываться
целиком без ошибки. Отсутствие `can_edit` SHALL вести на страницу Forbidden,
а неверный search — на `route.invalid_search` без вызовов report API.
Неуспешный запрос списка, ревизии или сравнения SHALL иметь собственное
сообщение и повтор и SHALL NOT выглядеть как пустой ответ.

Откат SHALL требовать подтверждения, которое называет версию заменяемого
черновика и сообщает, что публикация не изменится. Версия SHALL читаться при
открытии подтверждения и передаваться в `POST /rollback`: черновик,
сохранённый другой сессией после этого, SHALL NOT заменяться — UI показывает
`resource.conflict` и `history.rollback_refused`, а следующая попытка читает
версию заново. Двойная активация SHALL отправлять один запрос. Успех SHALL
открывать редактор с объявлением «Черновик создан из r<n>» и SHALL NOT менять
published revision, publication events и то, что видят читатели. 403 на
rollback при доступном черновике SHALL показывать `run.denied`, не меняя
черновик (`docs/SCREENS.md` Revision history; `docs/API.md` History, Diff,
Rollback).

### Scenario: S7b3 — откат к r1 даёт черновик с SQL r1, публикация остаётся
- **GIVEN** r1 была опубликована и снята, r2 опубликована; viewer имеет `can_view`
- **WHEN** author выбирает r1 в истории и подтверждает «Создать черновик из r1»
- **THEN** POST несёт прочитанную версию и id r1; открывается редактор с объявлением; SQL черновика побайтно равен SQL r1, `base_revision_id` — r1, preview сброшен; published revision остаётся r2, viewer видит «Ревизия 2» и её данные

### Scenario: S7b3 — список, выбор и сравнение живут в URL
- **GIVEN** ревизии r1 (снята), r2 (опубликована) и r3 без публикации
- **WHEN** author выбирает r2, переключает вкладку колонок, перезагружает страницу и меняет сторону сравнения на r3 и обратно
- **THEN** строки несут badge «Опубликована» и «Снята с публикации»; diff r1 → r2 показывает удалённую и добавленную строку SQL и изменённую подпись колонки; выбор переживает reload; r3 записывается в `against_revision_id`, предыдущая сторона — нет, и ссылка с ней приводится к той же форме

### Scenario: S7b3 — пустая история и первая ревизия
- **GIVEN** отчёт без ревизий, затем с одной ревизией
- **WHEN** author открывает историю и выбирает r1
- **THEN** пустой отчёт показывает `history.empty` без списка и без error; r1 показывает `history.no_previous` и полное содержимое, сторона сравнения — «нет предыдущей ревизии»

### Scenario: S7b3 — нет can_edit и неверная ссылка
- **GIVEN** author без `can_edit` на отчёт; ссылки с нечисловым, нулевым, превышающим bigint или повторённым id, с `against_revision_id` без `revision_id` и с неизвестным ключом
- **WHEN** экран открывается по этим адресам
- **THEN** без `can_edit` — страница Forbidden, не пустой список; неверные ссылки показывают `route.invalid_search` и не вызывают report API; максимальный bigint id остаётся в URL без округления и даёт `history.revision_not_found`

### Scenario: S7b3 — разметка в SQL, note и подписи остаётся текстом
- **GIVEN** ревизия, чьи SQL-литерал, note и подпись колонки содержат `<script>`, `<img onerror>` и `<b id>`
- **WHEN** author открывает её список, detail, diff и таблицу отличий
- **THEN** строки видны как текст; элементов из них в документе нет, скрипт не выполнен

### Scenario: S7b3 — черновик, изменённый после открытия подтверждения, не заменяется
- **GIVEN** подтверждение отката открыто и показывает версию черновика
- **WHEN** другая сессия сохраняет черновик, после чего author подтверждает откат
- **THEN** HTTP 409; dialog закрыт, показаны `resource.conflict` и `history.rollback_refused`, фокус на кнопке отката; версия и SQL чужого сохранения целы; повторная попытка называет новую версию и выполняет откат

### Scenario: S7b3 — отказы запросов и права источника
- **GIVEN** сбой запроса первой или следующей страницы, ревизии, сравнения; author с `can_edit` без `can_use` источника
- **WHEN** экран загружается и author подтверждает откат
- **THEN** каждый сбой имеет своё сообщение и «Повторить», уже показанное остаётся, пустого состояния нет; rollback даёт 403 и `run.denied`, история остаётся, черновик не изменён

### Scenario: S7b3 — клавиатура, одна отправка и WCAG 2.2
- **GIVEN** история с тремя ревизиями в светлой и тёмной теме
- **WHEN** author только клавиатурой проходит список, вкладки, сторону сравнения и откат; закрывает подтверждение Escape, затем дважды нажимает Enter на «Подтвердить»
- **THEN** стрелки, Home и End двигают фокус, Enter выбирает; Escape ничего не отправляет и возвращает фокус; отправлен один POST; фокус в редакторе на объявлении; axe не находит нарушений A/AA в списке, ревизии, таблице отличий и подтверждении

## Requirement: sealed aggregate иммутабелен вне HTTP
Прямой DB UPDATE/DELETE `report_revision`, `revision_*` и `publication_event` SHALL получать SQLSTATE 55000 от immutability trigger (`docs/DATA_MODEL.md` triggers; `docs/SECURITY.md` SI-18).

### Scenario: SEC-S4B-06 — прямой UPDATE sealed row даёт SQLSTATE 55000
- **GIVEN** sealed aggregate и publication event существуют
- **WHEN** пытаются прямой DB UPDATE/DELETE вне HTTP
- **THEN** HTTP n/a; SQLSTATE 55000; rows и history неизменны
