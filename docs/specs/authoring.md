# Capability: authoring

## Requirement: slug new зарезервирован для маршрута создания
`POST /api/v1/reports` SHALL отклонять slug `new` в любом регистре с HTTP 400 `invalid_request` без создания report: `/authoring/new` зарезервирован для формы создания. Форма SHALL зеркально проверять это ограничение, показывать ошибку поля slug и переводить фокус к нему; серверный HTTP 400 SHALL также показывать ошибку поля. Остальные допустимые slug, включая `news` и `new-report`, SHALL сохранять доступность создания и повторного открытия.

### Scenario: S7a1 — зарезервированный slug не создаёт недоступный отчёт
- **GIVEN** author имеет connection `can_use` и открыл `/authoring/new`
- **WHEN** вводят `NEW` в форме; отдельно отправляют API POST со slug `new`, `NEW` и `New`, а также положительные контроли `news` и `new-report`
- **THEN** форма показывает ошибку slug с фокусом и остаётся на `/authoring/new`; reserved API POST даёт HTTP 400 `invalid_request`, report не создан; controls дают HTTP 201 и draft доступен при повторном открытии

## Requirement: presentation имеет закрытую схему и типизированные ссылки
`visualization` SHALL быть `table|chart`. `chart` SHALL требовать `chart_config`; `table` MAY иметь config для переключения вида. Config SHALL иметь ровно `type`, `x`, `y`, `series`, `stacked`: `type=bar|line`, `x/y` — имена колонок, `series` — имя либо null, `stacked` — boolean (true только с series). Ссылки SHALL указывать на visible nonsensitive scalar columns; `y` SHALL быть numeric; `x/series` SHALL быть text/varchar/uuid/boolean, numeric или date/timestamp/timestamptz. Unknown fields, callbacks, HTML и произвольные ECharts options SHALL отклоняться. `format` SHALL быть null либо закрытым object: `plain`, `text`, `number`, `percent`, `date`, `datetime`, `boolean`; только number/percent имеют обязательный strict integer `decimals=0..6`. Совместимость типов — `docs/API.md` Presentation.

### Scenario: R1-A07 — REF-1 config сохраняется и переносится в revision
- **GIVEN** preview захватил `month:date`, `sales_amount:numeric`, `category_name:varchar`, все visible с sensitivity none
- **WHEN** сохраняют canonical REF-1 bar config из `docs/ACCEPTANCE.md`, затем seal и Git round-trip; отдельно проверяют line и series null
- **THEN** PUT HTTP 200 и seal HTTP 201; chart config и допустимые formats переносятся без изменения; legacy plain/text сохраняют совместимость

### Scenario: R1-A07 — malformed presentation не изменяет draft или revision
- **GIVEN** config с unknown key/type, несуществующей/hidden/sensitive колонкой, nonnumeric y либо несовместимым format
- **WHEN** выполняют PUT; отдельно inject metadata перед seal и импортируют canonical Git JSON
- **THEN** PUT HTTP 400 invalid_request и draft не изменён; seal HTTP 422 sql_rejected с seal.invalid_presentation без revision; CLI import завершается ненулевым кодом без новых report/draft/revision

## Requirement: draft save с optimistic version, проигравший не пишет
`PUT` draft SHALL требовать expected `version`. Два PUT с одной version SHALL давать ровно один HTTP 200; второй SHALL давать HTTP 409 и `error_class=conflict` без изменения body (`docs/DATA_MODEL.md` draft; `docs/API.md` Authoring).

### Scenario: SEC-S4A-02 — второй PUT той же version даёт 409
- **GIVEN** два editors прочитали одну `version`
- **WHEN** выполняют два PUT с одинаковой expected version
- **THEN** один HTTP 200, второй HTTP 409 и `error_class=conflict`; проигравшее body ничего не меняет; `report_draft.version` увеличена только победителем

### Scenario: SEC-S7-05 — stale form в UI не перезаписывает чужой draft
- **GIVEN** второй editor сохранил новую version
- **WHEN** первый сохраняет stale form и затем reload
- **THEN** HTTP 409 и `error_class=conflict`; UI показывает чужие изменения (`draft.conflict`) и не перезаписывает их; `report_draft.sql_text` равен версии второго editor

UI SHALL загружать текущий серверный draft в диалоге конфликта и показывать его SQL рядом с локальным SQL только для чтения. «Загрузить актуальную версию» SHALL заменять локальный draft и expected version; отмена SHALL сохранять локальный текст и блокировать Save/Ctrl+S до загрузки серверной версии. Диалог SHALL получать фокус и возвращать его к Save при закрытии.

### Scenario: SEC-S7-05 — отмена конфликта сохраняет текст, но блокирует stale save
- **GIVEN** две сессии author прочитали одну version; первая сохранила SQL и увеличила version
- **WHEN** вторая сохраняет stale SQL, отменяет диалог, нажимает Ctrl+S и затем загружает актуальную версию
- **THEN** первая попытка даёт HTTP 409; диалог показывает оба SQL; после отмены stale PUT не отправляется; после загрузки локальный SQL и version совпадают с сервером; SQL победителя не изменён

## Requirement: pii и secret не становятся link trigger или mapping source
Колонка с `sensitivity=pii|secret` или `visible=false` SHALL NOT быть `is_link_trigger` или source в `LinkSpec.mapping`. PUT SHALL давать HTTP 400 и `error_class=invalid_request`; seal injected draft SHALL NOT создавать revision (`docs/SECURITY.md` SI-08; `docs/DATA_MODEL.md` CHECK).

### Scenario: SEC-S4A-03 / SI-08 — sensitive column не сохраняется как trigger
- **GIVEN** table-driven source column: `sensitivity=pii`, `secret` либо `visible=false`
- **WHEN** используют колонку как trigger или source mapping и сохраняют; отдельно повторяют validation на seal
- **THEN** HTTP 400 и `error_class=invalid_request`; draft/link/revision не изменены; положительный контроль `visible=true`/`sensitivity=none` проходит HTTP 200

## Requirement: save и preview требуют can_edit и can_use
Save и preview SHALL требовать role author/admin, `can_edit` и connection `can_use`. Снятие только одного права SHALL давать HTTP 403 и `error_class=denied` без обращения к target (`docs/ACCEPTANCE.md` UX-8; `docs/API.md` Authoring; `docs/SECURITY.md` SI-02).

### Scenario: SEC-S4A-04 — без can_edit или can_use save/preview 403
- **GIVEN** table-driven отсутствие `can_edit` или connection `can_use`; валидные role и CSRF
- **WHEN** выполняют save и preview
- **THEN** оба controls дают HTTP 200; каждый negative даёт HTTP 403 и `error_class=denied`; target на negative не вызывается

## Requirement: author публикует эталоны без правки web/
Автор SHALL создавать и публиковать отчёт через `/authoring` без изменения файлов `web/` и без деплоя. Новый отчёт SHALL открываться тем же `/r/$slug`. Seal без `sort_contract` SHALL не создавать revision (`docs/ACCEPTANCE.md` UX-1, UI-9; `docs/SCREENS.md` Author editor).

### Scenario: UX-1 — три эталона через UI, diff web/ пуст
- **GIVEN** роль `acc_author`; дерево `web/` зафиксировано хешем относительно HEAD слайса
- **WHEN** в `/authoring` создают `REF-3`, `REF-2`, `REF-1` по `docs/ACCEPTANCE.md` §4 без `revision_link`, со slug `order_lines_ui`, `orders_by_month_category_ui`, `sales_by_month_category_ui` (§4.5), делают preview, seal и publish; `acc_viewer` открывает каталог и `/r/sales_by_month_category_ui`
- **THEN** ни один файл под `web/` не изменён; viewer видит три title; `/r/sales_by_month_category_ui` рендерит грид колонок §4.1, не 404 и не заглушку; seal без `sort_contract` даёт HTTP 422 и `error_class=sql_rejected` и не создаёт `report_revision`

## Requirement: preview соблюдает disclosure даже для author без can_view_pii
Author preview SHALL маскировать `secret` всегда и `pii` при отсутствии `can_view_pii`. Raw sentinel SHALL NOT попадать в editor state и logs (`docs/SECURITY.md` SI-06; `docs/EXEC_PIPELINE.md` §5).

### Scenario: SEC-S7-01 — preview маскирует pii и secret без can_view_pii
- **GIVEN** author имеет `can_edit`/`can_use`, но не `can_view_pii`; draft с PII/secret sentinels
- **WHEN** выполняют preview draft
- **THEN** HTTP 200; обе sensitive cells masked (`***`, `masked=true`); raw отсутствует в editor state и logs; `run.kind=preview`

## Requirement: S7a2 — параметры и подтверждённый Preview
Design SHALL сохранять ordered ParameterSpec вместе с SQL одним full-replacement PUT.
Имена уникальны, соответствуют ASCII identifier длиной 1..128, не используют
`__sqlplus_`; ui_type совместим с pg_type, allowed_values содержат не более 1000
wire values. `sensitivity=none` фиксирована; bigint/numeric остаются строками.
Первое неверное поле SHALL получать фокус. Preview values SHALL использовать
общую с экраном отчёта форму и canonical `params` search с replace при запуске;
reload восстанавливает значения.

Preview/Ctrl+Enter SHALL сначала успешно сохранять dirty draft и отправлять его
version. Перед запросами SHALL проверяться вся форма, включая presentation;
ошибка проверки или save SHALL сохранять прежний capture и доступ к неверному
полю с фокусом, исключая POST preview. Только после успешного save (либо для
чистого draft) SHALL очищаться capture и rows перед POST preview. Ответ
предварительного PUT SHALL NOT восстанавливать capture. UI SHALL принимать результат
только после trailer и EOF, затем читать новый draft и объявлять version через
aria-live. До этого rows, captured columns и fingerprint не считаются актуальными.
Любое изменение SQL, определения или значения параметра SHALL очищать capture;
правки во время PUT/Preview сохраняются локально, устаревший ответ их не заменяет.

### Scenario: S7a2 — REF-3, предел, пустая выборка и предупреждения
- **GIVEN** SQL с optional `:order_id`, корректные определения и wire values
- **WHEN** author нажимает Ctrl+Enter; отдельно запускает пустую выборку и запрос с неуникальными key columns
- **THEN** успешный save предшествует Preview; rows, pg types и короткий fingerprint видимы; version увеличивается; `run.empty`, `run.truncated` и `preview.key_columns_not_unique` различимы

### Scenario: S7a2 — позиция ошибки и отказы
- **GIVEN** синтаксическая ошибка после кириллицы на третьей строке SQL
- **WHEN** Preview возвращает `sql_rejected` с position; отдельно выполняют DML CTE с position=null
- **THEN** UI локализует message_key; line/column — 1-based Unicode characters, преобразованные в UTF-16 offset CodeMirror, а не индекс byte; курсор и lint marker указывают позицию, редактор получает фокус; при null остаётся сообщение без позиции

### Scenario: S7a2 — асинхронные отказы не подтверждают capture
- **GIVEN** отсутствует can_use, неверен parameter, превышен timeout или занята очередь; отдельно другой editor изменяет draft до либо после NDJSON header
- **WHEN** запускают Preview
- **THEN** UI различает `run.denied`, `run.invalid_parameter`, `run.timeout`, `run.queue_timeout`, `run.draft_conflict`; invalid parameter получает фокус; JSON 409 и terminal draft_conflict блокируют Save/Preview до reload; capture отсутствует

### Scenario: S7a2 — masked payload не попадает в React state
- **GIVEN** preview header помечает PII/secret column как masked
- **WHEN** reader получает rows и успешный trailer
- **THEN** masked values заменяются до возврата из reader; NDJSON, DOM, React state, URL и browser console проверяются на отсутствие raw sentinels; неполный stream и записи после trailer отклоняются

### Scenario: S7a3 — Preview сохраняет доступ к ошибке, но не подтверждает старый capture
- **GIVEN** успешный capture и последующая presentation-only правка
- **WHEN** Preview запускают с пустой подписью; отдельно предварительный PUT возвращает 400 с column field; отдельно после успешного PUT POST Preview удерживают и завершают connection error
- **THEN** локальная ошибка не отправляет PUT/POST, обе ошибки сохраняют Columns editor и фокус неверного поля; исправленная подпись сохраняется обычным Save с capture; после успешного предварительного PUT старый capture отсутствует во время POST и после его ошибки

## Requirement: S7a3 — metadata, сортировка, график и бюджеты в одном Save
Columns SHALL показывать captured columns в исходном порядке; name, pg_type и
position не редактируются. Label SHALL содержать 1..256 Unicode characters;
format choices SHALL соответствовать pg_type, decimals — целое 0..6 только для
number/percent, «Нет» — null. Visible, sortable, is_key и sensitivity редактируются;
is_link_trigger показан read-only и в S7b1 вычисляется по links. До capture SHALL отображаться
`draft.empty_columns`.

Sort contract SHALL поддерживать добавление, удаление и изменение порядка.
Tie-breaker доступен только is_key; снятие is_key снимает соответствующий
tie-breaker. Отсутствие tie-breaker SHALL показывать inline предупреждение
«без tie-breaker отчёт нельзя запечатать», но SHALL NOT запрещать Save.
Server seal остаётся окончательной проверкой total sort.

Visualization SHALL редактировать table/chart и закрытый ChartConfig формой.
Choices SHALL исключать hidden/sensitive и несовместимые типы. Скрытие или смена
sensitivity использованной колонки SHALL удалять её из choices, сохраняя ссылку
до явного исправления; Save SHALL показывать field error с фокусом. Выбор chart
без полного config SHALL показывать ошибку первого неверного поля с фокусом.
Table SHALL сохранять ненулевой config. Stacked доступен только с series.
Preview графика SHALL использовать общий ReportChart и строки последнего
успешного Preview, с доступной таблицей; без строк — явное пояснение.

Budget/export_budget и export_allowed SHALL редактироваться под parameters
Design. Пять caps из API SHALL принимать положительные целые либо пустое поле
(profile default); пояснение SHALL говорить, что caps только ужесточают default.
Все writable поля SHALL сохраняться единственным full-replacement PUT.
Presentation-only правки SHALL сохранять capture и preview rows; SQL/parameter/
column-shape правки SHALL очищать capture. Правки presentation во время запроса
SHALL оставаться локально. PUT 400 invalid_request SHALL показывать
`request.invalid` и фокусировать указанное details поле, иначе первый control
активной вкладки.

### Scenario: S7a3 — REF-1 и presentation-only round-trip
- **GIVEN** author выполнил Preview SQL и parameters REF-1 из `docs/ACCEPTANCE.md` §4.1
- **WHEN** задаёт labels/formats, key columns month/category_id, sort month/category_id с tie-breaker category_id, canonical bar config при table, budgets и export_allowed; сохраняет и reload
- **THEN** GET draft совпадает с формой, включая config при table; schema_fingerprint и last_preview_at сохранены; последующая SQL правка очищает capture и серверный fingerprint

### Scenario: S7a3 — неверный график и ограничения сортировки
- **GIVEN** config использует visible nonsensitive numeric y и category x/series
- **WHEN** скрывают использованную колонку или делают её sensitive; отдельно выбирают chart без полного config и пытаются назначить tie-breaker non-key колонке
- **THEN** choices исключают недоступные колонки, Save не отправляет PUT и фокусирует неверное поле; прямой API PUT даёт 400 invalid_request без изменения draft; non-key tie-breaker недоступен; отсутствие tie-breaker не блокирует Save

## Requirement: seal и publish в UI не ослабляют server refusal
Seal без total sort SHALL отклоняться. Publish без `can_publish` SHALL давать HTTP 403 и `error_class=denied`. ACL editor без `can_manage_acl` SHALL не раскрывать и не менять ACL (`docs/API.md` Authoring; `docs/SCREENS.md` §4).

### Scenario: SEC-S7-02 — seal без sort_contract или с sensitive trigger
- **GIVEN** draft не имеет total sort либо пытается sensitive link trigger
- **WHEN** вызывают seal через UI
- **THEN** HTTP 422 и `error_class=sql_rejected` для sort/seal validation либо prior PUT HTTP 400 и `error_class=invalid_request` для trigger; UI не ослабляет metadata; `report_revision` не создана

### Scenario: SEC-S7-03 — publish без can_publish даёт 403
- **GIVEN** editor имеет `can_edit`, не `can_publish`; валидный CSRF
- **WHEN** открывают меню Publish; отдельно принудительно вызывают API publish либо снимают право после открытия подтверждения
- **THEN** HTTP 403 и `error_class=denied`; UI не скрывает server refusal (`run.denied`); `publication_event` не создан

Меню SHALL отключать Publish/Retire без `can_publish`, показывая причину.
Принудительный API request SHALL сохранять серверный 403; отказ запроса из
уже открытого подтверждения SHALL показывать `run.denied` без смены статуса.
Seal dirty формы SHALL требовать Save перед подтверждением. Успешный Seal
SHALL объявлять revision number/id, возвращать фокус к Seal и читать draft.
Отказ total sort SHALL переводить фокус в sort editor вкладки «Колонки»,
`seal.invalid_presentation` — во вкладку «Визуализация», отсутствующий или
устаревший Preview — к действию Preview. SQL/parameter ошибки SHALL сохранять
серверную позицию и переводить фокус в Design/editor. Seal `conflict` SHALL
использовать существующий диалог загрузки актуального draft; в S7b1
resource.conflict сначала перечитывает draft и проверяет связи, переходя на
Links при несовместимости цели, иначе сохраняя этот диалог.
Изменение version при повторном чтении после успешного действия SHALL также
открывать этот диалог после закрытия подтверждения; локальный текст и expected
version SHALL NOT незаметно заменяться данными другой сессии.

### Scenario: S7a4 — подтверждение и отказ Seal
- **GIVEN** previewed draft без sort contract; отдельно dirty draft или сохранённый draft без актуального Preview
- **WHEN** выбирают Seal и подтверждают чистый draft
- **THEN** dirty draft требует Save без POST seal; серверный 422 не создаёт revision, показывает русский текст и фокусирует sort editor либо Preview; успех объявляет ревизию и возвращает фокус к Seal

### Scenario: SEC-S7-04 — ACL editor без can_manage_acl недоступен
- **GIVEN** editor не имеет `can_manage_acl`
- **WHEN** открывают и сохраняют ACL editor прямым URL и API
- **THEN** GET/PUT дают HTTP 403 и `error_class=denied`; ACL не раскрыт и не изменён; UI `/authoring/$slug?tab=acl` показывает denied, не форму

## Requirement: S7b2 — редактор ACL отчёта
Вкладка `/authoring/$slug?tab=acl` SHALL существовать как форма только при
`can_manage_acl` из GET report. Без права SHALL показывать `run.denied` без
формы и SHALL NOT отправлять GET ACL либо principals. ACL SHALL загружаться
лениво при первом открытии, отдельно от draft loader. Любой ACL 403 denied
SHALL удалять entries и directory/picker data из памяти и показывать denied.
ACL SHALL иметь независимые исходный список, dirty state и подтверждённый
PUT full replacement с CSRF; Save draft SHALL NOT отправлять ACL, Save ACL
SHALL NOT отправлять draft. Смена вкладки SHALL сохранять локальные ACL edits.
Каждый PUT ACL SHALL передавать `expected_entries` из исходного GET либо
последнего успешного PUT — того же списка, по которому вычисляется summary.
UI SHALL NOT перечитывать GET ACL перед открытием подтверждения.
Неактивная вкладка ACL SHALL ничего не добавлять на страницу; её состояние SHALL сохраняться до выхода из редактора.
Unsaved ACL SHALL также включать подтверждение выхода из редактора и
beforeunload; чистые draft и ACL SHALL NOT требовать подтверждения.
Принудительный forbidden/not-found SHALL NOT спрашивать подтверждение.
Dirty draft, Save и Seal SHALL оставаться независимыми от dirty ACL.

Таблица SHALL иметь principal, шесть capabilities, доступное имя каждой
checkbox и удаление строки. Уже добавленные роли/users SHALL NOT предлагаться
повторно. Имена SHALL разрешаться через active-user directory с limit=100,
максимум 10 страниц до нахождения ids; отсутствующий после успешного чтения
user SHALL показываться по id как неактивный или недоступный. Отказ directory
SHALL показывать ошибку с повтором, а не отсутствие пользователя. Picker SHALL
не отправлять запрос и не показывать список при пустом после trim search,
показывая «Введите имя или login пользователя.» через aria-describedby.
Непустой search SHALL иметь debounce 300 мс, limit=20, cursor и «Показать ещё»
по 20; отказ любой страницы
SHALL иметь повтор без ложного пустого состояния.
Если все пользователи загруженных страниц уже добавлены, но есть cursor,
picker SHALL показывать `acl.page_in_table` — «Все найденные на этой странице
пользователи уже в таблице.» — и «Показать ещё». «Нет пользователей для
добавления.» SHALL появляться только без cursor и доступных пользователей.
После добавления роли/user фокус SHALL получать «Просмотр» новой строки;
после удаления — «Удалить» следующей, иначе предыдущей строки, иначе role select.
Picker и summary SHALL NOT иметь внутреннюю вертикальную прокрутку.

«Сохранить ACL» SHALL быть доступно только при отличии от исходного ACL.
AlertDialog SHALL назвать количества и имена added/removed/changed principals,
не более 10 имён на группу, затем «и ещё N», с точным общим количеством,
предупредить о полной замене, удерживать фокус и отменяться Escape без PUT.
Двойное подтверждение SHALL отправлять один PUT. Успешный response SHALL стать
исходным ACL, объявляться aria-live и возвращать фокус к Save ACL. Затем GET
report SHALL обновить capabilities и Publish/Retire; потеря can_manage_acl
SHALL скрыть форму и очистить данные, сохранив объявление «ACL сохранён.».
Объявление успеха SHALL очищаться при первой новой правке (checkbox, add,
remove), подтверждении следующего save, начале перечитывания ACL и уходе с
вкладки; возвращение SHALL NOT объявлять старый успех заново.
403 denied при GET report или 200 без can_edit SHALL очищать ACL и переводить
на `/403` без подтверждения выхода, даже при сохранённых can_view/can_manage_acl;
404 — на not-found, остальные ошибки обновления прав SHALL иметь повтор,
сохраняя новый исходный ACL после успешного PUT.
Все report reads, обновляющие editor state (публикация и ACL), SHALL проходить
через одного владельца с ticket при старте запроса; ответ старше последнего
применённого SHALL игнорироваться. Локальный onDenied SHALL считаться новым
состоянием. Публикация SHALL применять report до чтения history.
409 PUT ACL с `message_key=acl.changed` SHALL показывать `acl.changed`:
«ACL отчёта изменён после загрузки формы. Перечитайте список и повторите правки.»,
сохраняя исходный список и edits до успешного «Перечитать». Текст SHALL NOT
приписывать изменение другому пользователю: повтор после потерянного ответа
отказывается так же. Любой другой 409 PUT ACL SHALL показывать `acl.last_manager`:
«Сохранение отклонено: в ACL должен остаться хотя бы один действующий автор или администратор с правом «Управление ACL». Право у зрителей и у неактивных пользователей не считается.», сохраняя исходный ACL и edits;
«Перечитать» SHALL заменять их только успешным серверным чтением. 400 SHALL
показывать request.invalid без смены исходного состояния; 404 SHALL использовать
обычный not-found редактора. Подсказка о пустом наборе manager rights MAY
предупреждать, но SHALL NOT заменять серверную проверку effective manager.
Подсказка SHALL говорить «Ни у кого не отмечено право «Управление ACL». Сервер отклонит такое сохранение.»
«Перечитать» SHALL появляться только после 409/400 сохранения или failed load.

### Scenario: S7b2 — ленивое чтение и независимая форма
- **GIVEN** editor имеет can_manage_acl; отдельно editor имеет только can_edit
- **WHEN** первый открывает ACL tab, меняет права и переключается на Design и обратно; второй открывает прямой URL tab=acl
- **THEN** первый GET ACL происходит только при открытии вкладки, имена разрешены и edits сохранены; Save draft не меняет ACL; второй видит run.denied без формы и без ACL requests; SEC-S7-04 остаётся обязательным

### Scenario: S7b2 — подтверждённая замена и пересчёт прав
- **GIVEN** опубликованный отчёт, owner и другой effective manager
- **WHEN** owner через picker добавляет viewer с can_view и подтверждает; отдельно снимает собственные can_manage_acl/can_publish, сохраняя другого manager
- **THEN** один PUT с CSRF сохраняет grants без записи draft, viewer видит отчёт в каталоге и /r/$slug; успех объявлен и фокус возвращён; свежие capabilities скрывают ACL form и отключают Publish/Retire после self-revocation, сохраняя «ACL сохранён.»; удаление собственной строки с потерей доступа даёт GET report 403 и `/403` без подтверждения выхода

### Scenario: S7b2 — отказы сохраняют честное состояние
- **GIVEN** loaded ACL и локальные edits
- **WHEN** снимают последнее effective can_manage_acl; отдельно API отказывает 400, право снято другой сессией до PUT (403) либо отчёт отсутствует (404); отдельно GET ACL/directory завершается сетевым отказом
- **THEN** 409 acl.last_manager не меняет stored/loaded ACL, edits остаются и «Перечитать» восстанавливает server state; 400 request.invalid сохраняет edits; 403 очищает ACL и показывает denied; 404 показывает not-found; failed GET имеет русский текст и повтор, без утверждения об отсутствии данных

### Scenario: S7b2 — viewer не является effective manager
- **GIVEN** owner — последний effective manager
- **WHEN** снимают его can_manage_acl, но отмечают это право у «Все зрители»
- **THEN** подсказки о пустом наборе прав нет; сервер даёт 409, UI показывает acl.last_manager, stored/loaded ACL не меняется и edits остаются

### Scenario: ACL1 — устаревшая форма и перечитывание
- **GIVEN** manager открыл ACL; другая сессия заменила его через API
- **WHEN** manager меняет checkbox и подтверждает; затем нажимает «Перечитать», правит и сохраняет снова
- **THEN** первый PUT передаёт loaded expected_entries и получает 409 acl.changed; stored ACL другой сессии сохранён, исходный список и edit остаются; перечитывание показывает server state и заменяет исходный список; новая правка сохраняется с 200

### Scenario: ACL1 — два последовательных сохранения
- **GIVEN** одна сессия загрузила ACL и меняет права
- **WHEN** подтверждает два последовательных сохранения без чужих изменений
- **THEN** оба PUT дают 200; первый expected_entries равен GET, второй — entries первого PUT response; request log не содержит GET ACL перед подтверждением

### Scenario: ACL1 — повтор после потерянного ответа
- **GIVEN** manager подтвердил сохранение; сервер записал ACL с 200, но ответ до страницы не дошёл
- **WHEN** manager повторяет сохранение той же формы, затем нажимает «Перечитать»
- **THEN** после потери ответа видны service.unavailable и прежняя правка; повторный PUT передаёт expected_entries, загруженные до первого сохранения, и получает 409 acl.changed без записи; перечитывание показывает уже сохранённые rows, форма чистая

### Scenario: S7b2 — подтверждение выхода и чистый control
- **GIVEN** clean draft и одна unsaved ACL edit; отдельно clean draft и clean ACL
- **WHEN** переходят в «Каталог»; в первом случае отменяют, затем подтверждают
- **THEN** отмена оставляет редактор и edit, подтверждение открывает каталог; clean control открывает каталог без диалога

### Scenario: S7b2 — статус относится к последнему сохранению
- **GIVEN** успешный PUT и статус «ACL сохранён.»
- **WHEN** снимают последнее can_manage_acl и подтверждают save; отдельно уходят на Design и возвращаются
- **THEN** первая правка сразу очищает статус; 409 показывает acl.last_manager с пустым статусом; возвращение на вкладку не объявляет старый успех

### Scenario: S7b2 — потеря редактирования при сохранённом просмотре
- **GIVEN** published report; owner имеет can_view/can_edit/can_manage_acl и другой manager обеспечивает cleanup
- **WHEN** owner снимает только свой can_edit и сохраняет ACL
- **THEN** PUT 200 и GET report 200 с can_view/can_manage_acl, но без can_edit, переводят на `/403`, очищают ACL и не спрашивают подтверждение выхода

### Scenario: S7b2 — summary и восстановление после отказов
- **GIVEN** 11 удалённых principals, одна добавленная роль и одна изменённая строка; отдельно server 400 или сетевой отказ GET report после PUT 200
- **WHEN** открывают summary и отменяют; отдельно перечитывают после 400 либо повторяют проверку прав после сетевого отказа
- **THEN** summary показывает точные counts всех трёх групп, десять имён удалённых и «и ещё 1», имена added/changed, отмена не отправляет PUT; 400 имеет «Перечитать» с восстановлением server state; retry прав сохраняет успешный ACL и убирает ошибку

### Scenario: S7b2 — поздний snapshot не возвращает право
- **GIVEN** publication refresh удерживает report response с can_manage_acl; другая сессия снимает это право
- **WHEN** ACL GET даёт 403 и UI показывает denied; затем доставляется старый report response
- **THEN** denied остаётся, таблицы нет и request log содержит ровно один GET ACL

### Scenario: S7b2 — уже добавленная страница поиска
- **GIVEN** zzz_acl_000 … zzz_acl_019 уже в stored ACL
- **WHEN** ищут zzz_acl_0, затем выбирают «Показать ещё»
- **THEN** первая страница показывает acl.page_in_table и продолжение без ложного пустого текста; следующая предлагает zzz_acl_020

## Requirement: S7b1 — редактор связей
Вкладка Links SHALL редактировать ordered draft.links общим Save/Ctrl+S,
full-replacement PUT и optimistic version/conflict flow. PUT SHALL исключать
response link_id; mode SHALL быть navigate. Trigger и mapping sources SHALL
выбираться только из captured visible columns с sensitivity none.
is_link_trigger SHALL быть true ровно для trigger хотя бы одной текущей связи
и false для остальных, без ручного выбора. Duplicate tuple
(trigger_column, target_report_id, label) SHALL отклоняться до Save; self-link
и несколько links одного trigger с различными labels SHALL оставаться допустимыми.
Label SHALL иметь 1..256 characters после trim. Mapping SHALL быть непустым;
required parameter без default SHALL быть mapped; optional/default параметры
MAY оставаться unmapped. Ошибка формы SHALL иметь aria-describedby и фокус.

Target picker SHALL загружаться при первом открытии вкладки, использовать
debounced published search и cursor. Выбор SHALL читать current GET report
parameters/param_contract_hash. Существующие ids SHALL разрешаться по published
catalog с limit 100 и максимум 10 страниц до нахождения всех целей. При загрузке
draft с links и открытии вкладки SHALL проверяться published availability,
совпадение hash, mapping keys и required без default. Отсутствующая цель SHALL
показываться как «не опубликована или недоступна» с id. Сетевой отказ SHALL
показывать невозможность проверки, а не утверждать отсутствие цели.
Отказ загрузки каталога SHALL показывать `links.catalog_failed` с повтором даже
при пустых links; picker SHALL NOT объявлять незагруженный каталог пустым.
Missing/hidden/pii/secret trigger или source SHALL давать текстовую ошибку
при изменении текущих columns, сохраняя link до явного исправления/удаления.

«Обновить контракт» SHALL повторно читать цель, брать новый hash, оставлять
mapping только сохранившихся parameters и запрашивать недостающий mapping.
Пока есть ошибка link, Save и Seal SHALL NOT отправлять PUT/POST seal и SHALL
переводить на Links с фокусом первой ошибочной строки и aria-live reason;
название вкладки SHALL содержать текст ошибки. Seal SHALL перепроверять links
перед подтверждённой записью. PUT 400 invalid_request для links SHALL показывать
invalid_link_source. Seal 409 conflict/resource.conflict SHALL перечитать draft
и проверить current targets: несовместимость SHALL открывать Links, иначе SHALL
сохранять S7a4 conflict dialog. Порядок server seal validation и остальные
S7a4 refusals SHALL NOT ослабляться. Drill остаётся S8.

### Scenario: S7b1 — flags, duplicate и eligibility
- **GIVEN** captured visible none trigger, hidden/pii/secret sources и published target
- **WHEN** создают две links одного trigger с разными labels, пытаются повторить tuple, затем удаляют последнюю link; отдельно скрывают используемую source без удаления
- **THEN** допустимые links сохраняются ordered; duplicate получает field error; flags следуют links; hidden/pii/secret отсутствуют в choices; скрытие сохраняет link с текстовой ошибкой и блокирует запись; forced pii PUT даёт 400 invalid_request без изменения version

### Scenario: S7b1 — несовместимый target до Seal и обновление контракта
- **GIVEN** сохранённая link с hash опубликованной цели
- **WHEN** цель повторно publish с другим name/type/required contract либо retired; отдельно mapping содержит неизвестное имя или не заполняет required без default
- **THEN** current check показывает текстовую ошибку в таблице; Save/Seal не отправляют запись и фокусируют link на Links; обновление контракта сохраняет surviving mapping, требует missing required mapping и после общего Save позволяет Seal

### Scenario: S7b1 — server refusal не заменяется успехом
- **GIVEN/WHEN/THEN** при пустых links первая загрузка каталога завершается сетевым отказом; UI показывает links.catalog_failed с повтором, не сообщает отсутствие целей; после успешного повтора создание связи доступно
- **GIVEN** локальный check прошёл, но PUT отказал с link invalid_request либо target retired между check и POST seal
- **WHEN** API возвращает 400 invalid_request или 409 conflict/resource.conflict
- **THEN** 400 показывает invalid_link_source на Links; 409 перечитывает draft/targets и фокусирует несовместимую link; при совместимых links остаётся прежний conflict dialog; sort/preview/presentation/SQL/permissions refusals сохраняются

### Scenario: S7b1 — FALSE-REJECT CONTROL
- **GIVEN** два target parameters, один mapped, другой optional или required с default; отдельно неизменившиеся target contract и captured columns
- **WHEN** Save/Seal, reload и новый Preview тех же columns; отдельно self-link и две links одного trigger с различными labels
- **THEN** допустимые links сохраняются и Seal создаёт revision с target hash; reload/Preview не показывают ложной ошибки; self-link и разные labels не запрещаются UI
