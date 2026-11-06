# SQLplus web

Реестр `/admin/extensions`: список с фильтром и cursor в URL, создание,
карточка, включение/отключение, write-only токен и подтверждение удаления.
Проверки и границы: [s10-extensions-ui.md](../s10-extensions-ui.md).

S10 discovery: shell author/admin показывает «Спросить» только по enabled
registry; viewer не читает discovery. `/ask` при пустом реестре показывает
404, при ошибке — повтор, при enabled — состояние недоступности до X1.
Реализация и проверки: [s10-discovery-ui.md](../s10-discovery-ui.md).

Интерфейс S5a/S5b и экран отчёта S6a/S6b: вход, оболочка, темы light/dark/system, поиск отчётов
через Ctrl+K, мобильная навигация, подтверждение выхода и страницы 403/404.
Каталог включает папки, debounced поиск, статусы и курсорную пагинацию;
фильтры сохраняются в URL. Reset flow проверен для anonymous и active session,
истёкшей и повторной ссылки. Каталог и маршрут отчёта используют настоящий API и его ACL.
Отчёт строит форму по metadata, загружает NDJSON в AG Grid Community Infinite
Row Model и сохраняет параметры, сортировку и позицию в canonical URL.
ECharts строит bar/line-график по уже загруженным строкам; таблица доступна
при ошибке графика. Форматирование сохраняет точность bigint/numeric.
S6b принят: актуальные доказательства — в [передаче](../docs/SESSION_HANDOFF.md).

S10 users: `/admin/users` показывает список с фильтрами по имени/логину,
роли и активности; фильтры и cursor сохраняются в URL. Администратор создаёт
пользователей, меняет имя/роль/активность и выпускает одноразовую ссылку
сброса пароля. Смена роли и отключение требуют подтверждения и отзывают
сессии; изменение своего доступа возвращает на вход. Временный пароль
очищается после ответа, reset URL существует только в открытом диалоге.
На узком экране фильтры открываются в Sheet, таблица прокручивается
горизонтально. Проверки — `tests/admin-users.spec.ts`; состояние среза —
[s10-users.md](../s10-users.md).

S10 connections: `/admin/connections` использует существующий API S2c.
Фильтры, cursor и выбранная карточка сохраняются в URL. Доступны создание,
изменение metadata/SSL/лимитов, отключение, проверка соединения, аудит прав
БД и полная замена ACL для ролей и отдельных пользователей. Смена активности,
секрета и ACL требует подтверждения; секрет очищается после ответа и никогда
не читается из API. Новый хост или порт сохраняется только с новым
секретом, имя переменной `env` — только `SQLPLUS_TARGET_PASSWORD_[A-Z0-9_]+`
(S12-TARGET-06). Список и карточка проверены при 1440 и 390 px, включая
клавиатуру и axe с адресной проверкой incomplete. Проверки —
`tests/admin-connections.spec.ts` и `tests/admin-connections-endpoint.spec.ts`;
результаты — [s10-connections.md](../s10-connections.md).

S10 retention: на Runs доступны расчёт пакета и отдельное подтверждение очистки
старых запусков/сессий. Каждый пакет требует нового действия; ошибка не повторяет
удаление. Проверки — [s10-retention-ui.md](../s10-retention-ui.md).

S10 runs: `/admin/runs` читает журнал `GET /api/v1/admin/runs` страницами
по 50. Фильтры состояния, класса ошибки, полноты, trace ID и интервала
начала, отбор по пользователю/отчёту/подключению и cursor хранятся в URL;
время в URL — UTC, в форме — местное. Неверные trace и время отклоняются
до запроса, неверная ссылка открывает страницу ошибки. Карточка запуска
читает `GET /api/v1/runs/{trace_id}` и ведёт к связанным запускам.
Успех, timeout, schema drift и aborted от reaper проверены на реальных
запусках, экран — с клавиатуры, в обеих темах и при 390 px. Проверки —
`tests/admin-runs.spec.ts`; результаты — [s10-runs-ui.md](../s10-runs-ui.md).

S9b добавляет «Экспорт CSV» при `can_export && export_allowed`: подтверждение,
необязательный BOM для Excel, ожидание и отмену. Отправляются применённые
параметры и сортировка из URL без offset/page_size; правки формы учитываются
после «Выполнить». Скачивание начинается только после EOF и `succeeded`
с совпадающими trace, revision и byte_count. Пустой CSV сохраняет заголовки,
усечение явно показано; ошибки и отмена не создают файл. Уход со страницы
или смена применённых параметров прерывают запрос. Проверки:
`tests/report-export.spec.ts` и `tests/report-export-acceptance.spec.ts`
(×1M, PII, formula guard, сортировка); результаты — в
[передаче S9b](../s9b-export.md).
Пустое состояние проверяется с клавиатуры и axe в светлой теме при 1440 px
и тёмной при 390 px; `violations` и `incomplete` должны быть пустыми.
Слой «Нет строк» остаётся ниже заголовков грида; слой загрузки не меняется.

Редактор S7a1/S7a2/S7a3/S7a4/S7b1/S7b2: author/admin создаёт отчёт через `/authoring/new` с безопасным выбором источника и редактирует SQL в CodeMirror 6 PostgreSQL на `/authoring/$slug`. Save и Ctrl+S отправляют SQL, параметры, presentation и links одним full-replacement PUT с optimistic version. Preview/Ctrl+Enter сохраняет изменения, загружает ограниченный NDJSON в AG Grid, показывает captured columns/fingerprint и читает новую version только после trailer и EOF. Значения Preview восстанавливаются из URL; SQL-ошибки отмечены в редакторе, маскирование выполняется до React state. SQL и параметры очищают устаревший результат; presentation-only правки сохраняют capture. Правки сохраняются при незавершённом запросе. Конфликт Save или Preview блокирует запись до загрузки серверной версии. Несохранённые изменения требуют подтверждения выхода; вкладки сохраняются в URL. CodeMirror использует Shadow DOM и constructable stylesheets, сохраняя CSP `style-src 'self'` без inline style tags.

Колонки редактируются в порядке capture: подписи, совместимые formats, visible/sortable/is_key и sensitivity; имена, типы и position фиксированы, link trigger показан read-only по текущим links. Контракт сортировки упорядочен, tie-breaker доступен только ключевой колонке; его отсутствие предупреждает о невозможности seal, но не блокирует Save. Визуализация сохраняет закрытый chart_config даже при виде «Таблица», предлагает только eligible колонки и использует общий ReportChart по строкам последнего Preview с таблицей рядом. После reload строки требуют нового Preview. Бюджеты и export_allowed находятся под параметрами Design; пустые caps используют profile defaults, числовые caps могут только ужесточать их. S7a3 проверяется `web/tests/authoring-columns.spec.ts` (real API/REF-1, WCAG/CSP и narrow layout) и focused контрактными тестами `tests/test_authoring_presentation_s7a3.py`.

Стек закреплён в `package.json` и `package-lock.json`: Node 24.21+, Vite 8.3.5,
React 19.2.8, TypeScript 6.0.3 strict, Tailwind 4.3.3, shadcn/ui (код
компонентов в `src/`, CLI — `npx shadcn@4.22.1` по `components.json`),
TanStack Router 1.170.35 и Query 5.102.8, AG Grid Community/React 36.1.0.
Golos Text и шрифт иконок AG Grid поставляются локально; лицензия AG Grid —
`src/assets/LICENSE.ag-grid.txt`. Встроенный data-font заменён локальным WOFF2,
поэтому CSP не требует `data:` для шрифтов. Сборка кладёт текст OFL-1.1 Golos
Text к его woff2 (`assets/golos-text-OFL-<hash>.txt`), а
`public/THIRD-PARTY-NOTICES.txt` — notices пакетов bundle — в корень `dist`;
после смены lock его переписывает `tools/notices.py web`
([s14a-supply.md](../s14a-supply.md)).

Preview проверяет всю форму до запросов: неверная подпись или отказ предварительного Save сохраняют capture и доступ к полю с фокусом. После успешного предварительного Save старый capture очищается и возвращается только после trailer, EOF и GET draft; ожидающий или неуспешный Preview его не подтверждает. Обычный presentation-only Save сохраняет capture. Регрессии порядка Save/Preview проверяет `tests/authoring-columns.spec.ts` в браузере на реальном API.

## Подготовка

S7a4 добавляет меню Seal, Publish и Retire с подтверждением, примечанием,
выбором sealed revision и отдельным Idempotency-Key на действие. Seal требует
сначала сохранить изменения. Сетевой повтор до ответа использует тот же key/body;
серверные отказы показываются с фокусом на исправлении. Заголовок показывает
catalog status, опубликованную ревизию и draft version. Real API сценарии,
replay и WCAG light/dark описаны в `tests/authoring-publish.spec.ts`; браузерный
gate выполняет контроллер на iMac.

S7b1 реализует Links на `/authoring/$slug?tab=links`: Add/Edit/Remove,
debounced published target picker с cursor, mapping parameters и label.
Mapping поддерживает собственные ключи constructor/toString/**proto**.
Сетевой отказ каталога виден с повтором даже без связей.
Источники — только visible none columns; mode фиксирован navigate.
Current target contract проверяется при загрузке links, открытии вкладки
и перед Save/Seal; ошибки получают текст, фокус строки и aria-live.
Обновление контракта сохраняет surviving mapping и запрашивает недостающий.
Optional/default параметры не требуют mapping; self-link и разные labels
на одном trigger разрешены. Target ids разрешаются через published catalog
(limit 100, максимум 10 страниц). Backend и generated types не меняются.
Real API проверки находятся в новом `tests/authoring-links.spec.ts`; браузерный
gate на iMac остаётся обязательным. В его axe audit unreviewed incomplete
считается ошибкой; Radix focusable-modal-open проверяется обходом фокуса и
попытками фокусировки перечисленных фоновых узлов. Drill относится к S8.

S7b2 добавляет ленивую вкладку ACL только для `can_manage_acl`: таблицу шести
прав, поиск активных пользователей с debounce 300 мс и страницами по 20
(пустой поиск показывает подсказку без запроса) и отдельную подтверждённую
полную замену. Имена строк разрешаются страницами по 100, максимум 10 страниц.
Правки сохраняются между вкладками и не входят в Save черновика; unsaved ACL
включает подтверждение выхода и beforeunload.
Неактивная ACL-вкладка не выводит содержимое в DOM, сохраняя состояние до выхода.
Каждый PUT отправляет `expected_entries` из GET или последнего успешного PUT,
без дополнительного GET перед подтверждением. 409 `acl.changed` показывает
«ACL отчёта изменён после загрузки формы. Перечитайте список и повторите правки.»;
остальные 409 показывают `acl.last_manager`. Отказ сохраняет исходный список
и правки; «Перечитать» доступно после 409/400 или failed load.
403 очищает ACL; после успеха перечитываются capabilities для ACL и Publish/Retire.
Потеря только управления оставляет «ACL сохранён.» рядом с denied, потеря
доступа к отчёту или `can_edit` переводит на `/403` без подтверждения выхода,
в том числе при сохранённых `can_view` и `can_manage_acl`.
Статус успеха очищается при новой правке, подтверждении следующего сохранения,
перечитывании ACL и уходе с вкладки. Report reads используют общий счётчик
запросов: поздний snapshot не отменяет свежий denied.
Полностью добавленная страница поиска с cursor показывает `acl.page_in_table`
и продолжение; пустой текст допустим только без cursor.
Ошибки чтения ACL и справочника имеют retry; прочие ошибки проверки прав —
«Повторить проверку прав». Добавление и удаление передают фокус соседним контролам.
`tests/authoring-acl.spec.ts` содержит 30 сценариев (`--list`): реальные
grants и server refusals, независимость draft/ACL, выход и self-removal,
keyboard/focus/WCAG в обеих темах и узкий экран; ACL1 покрывает stale save,
перечитывание, loaded precondition в request log, два последовательных save
и повтор после потерянного ответа PUT.
Браузерные проверки этого среза запускает гейт на iMac.
В ACL-аудите `aria-hidden-focus` / `focusable-modal-open` проверяется попыткой
фокуса каждого указанного фонового узла и удержанием Tab/Shift+Tab в AlertDialog.
`color-contrast` / `elmPartiallyObscuring` проверяется тем же способом, что в Seal:
непрозрачность поверхности и повторное измерение каждого спорного текста при
скрытой фоновой странице, без violations/incomplete. Прочие `incomplete` остаются ошибкой.

S7b3 добавляет экран истории `/authoring/$slug/history`; в шапке редактора на
него ведёт ссылка «История». Слева список ревизий страницами по 20 с `cursor`
в URL, справа выбранная ревизия: сведения о seal, события публикации, выбор
стороны сравнения и вкладки «SQL», «Параметры», «Колонки», «Связи»,
«Настройки». SQL и unified diff показывает read-only CodeMirror в shadow root
(`components/sql-view.tsx`), отличия метаданных — таблица «операция, путь,
было, стало» под которой идёт полное содержимое ревизии.
Loader читает только первую страницу и карточку отчёта; следующие страницы,
ревизию и сравнение читает react-query в компоненте, поэтому «Показать ещё» и
выбор строки не заменяют экран состоянием загрузки и не теряют фокус.
Сторона сравнения по умолчанию берётся из загруженного списка или из ответа
diff и в URL не пишется. Id ревизий в search читаются и пишутся как строки
(`lib/report-state.ts`): JSON-разбор округлил бы bigint. Повторённый id-ключ
(`revision_id`, `against_revision_id`, `connection_id`) кодек возвращает в
адрес как пришёл, а отказывает ему валидатор маршрута — `route.invalid_search`:
роутер просит текст адреса раньше валидации, и исключение в кодеке оставило бы
пустую страницу.
Секции списка и ревизии — grid с колонкой `minmax(0, 1fr)`: длинная строка SQL
прокручивается внутри своего view и не расширяет страницу ни на какой ширине.
Откат читает версию черновика при открытии подтверждения и отправляет её в
`POST /rollback`; отказ 409 показывает `resource.conflict` и
`history.rollback_refused`, отказ 403 при доступном черновике — `run.denied`.
После успеха редактор объявляет «Черновик создан из r<n>» и ставит фокус на
строку статуса (`lib/rollback-notice.ts`).
`tests/authoring-history.spec.ts` содержит 14 сценариев (`--list`): список и
сравнение в URL, DoD отката при неизменной публикации, пустая история и
первая ревизия, Forbidden и неверные ссылки, разметка как текст, конфликт
версии и отказ по правам источника, сбои запросов с повтором, страницы
списка, ссылка из редактора, клавиатура и WCAG в обеих темах, узкий экран.

S7b завершён: `tests/authoring-links-acceptance.spec.ts` содержит 5 тестов
(`--list`; весь набор — 218 тестов в 22 файлах). Спек создаёт через API три
носителя `_s7b` с содержимым §4.1–§4.3 `docs/ACCEPTANCE.md` (папка `S7b`,
опубликованы без связей), а связи, ACL и откат выполняет через UI. Связь §4.2
на REF-2 и связь §4.1 на REF-1 создаются в редакторе связей и проходят Save,
Seal и Publish; затем API подтверждает, что у published-ревизии источника
одна связь с trigger, mapping, label, `mode=navigate` и hash текущего
контракта цели, а `is_link_trigger` стоит только у триггера.
Три контроля DoD идут на тех же отчётах. Цель, получившая до Seal источника
новую published-ревизию с другим контрактом параметров, даёт ошибку во
вкладке «Связи»: Seal не отправляет ни одного запроса и не создаёт ревизию,
а «Обновить контракт» требует mapping нового обязательного параметра. Автор
с одним `can_edit` видит во вкладке ACL отказ без запросов к ACL, прямой GET
получает 403 `denied`. Откат REF-1 к r1 на экране истории даёт черновик с SQL
r1 побайтно, без связи и с `base_revision_id` r1; опубликованной остаётся r2.
`acc_viewer` получает `can_view` во вкладке «Права доступа» и открывает три
отчёта из каталога. После проверок спек восстанавливает ACL через API и
снимает носители с публикации через UI Retire, также после неуспешного теста.
Slug носителей фиксированы: внутри одной базы спек не повторяется
(`--repeat-each`). Снимки `docs/img/s7b-links-light.png`, `s7b-acl-dark.png`,
`s7b-history-light.png`, `s7b-history-mobile.png` перезаписываются только с
`SQLPLUS_UPDATE_SCREENSHOTS=1`. Компонентные спеки S7b по `--list`:
`tests/authoring-links.spec.ts` — 25, `tests/authoring-acl.spec.ts` — 30,
`tests/authoring-history.spec.ts` — 14. Drill по этим связям — S8.

S8b добавляет drill на экране отчёта. Ячейка с `links[]` своей колонки
показывает значение кнопкой с подсказкой — label связи; при нескольких связях
кнопка открывает меню с labels в порядке ответа. `Enter` на ячейке делает то
же, что клик: кнопка не входит в Tab order, фокус остаётся у ячейки грида.
Удержанный `Enter` не выбирает пункт открывшегося меню, `Escape` возвращает
фокус ячейке. Меню не модальное (`modal={false}`): модальное меню Radix
блокировало прокрутку страницы элементом `<style>`, который CSP приложения
(`style-src 'self'`) отклонял; с S12-WEB-01 блокировка идёт без него (см.
CSP ниже). Кнопка занимает высоту строки и не уже 24px.
NULL-триггер остаётся текстом. `POST /drill` получает
`source_revision_id`, `link_id`, значения видимых `sensitivity=none` колонок
строки без обрезанных ячеек, `offset=0` и `page_size=100`; второй drill до
ответа первого не запускается. Ответ читает общий NDJSON-reader
(`lib/report-data.ts`): descriptor с лишним, пропущенным или неверным полем
отклоняет весь блок. Блок передаётся гриду цели через `lib/drill-block.ts`
один раз — первому запросу нового грида при совпадении slug, params, пустой
сортировке, нулевом offset и колонках ревизии; любая навигация после самого
перехода его сбрасывает. Поэтому Back, Forward, reload, «Повторить» и открытие
URL в другой сессии выполняют `/run`. Состояние покидаемого отчёта
(`slug/params/sort/offset`) добавляется в `path` (`drillSearch`), breadcrumb
«Путь переходов» строит URL frame из `path` (`frameSearch`), и он побайтно
равен URL, на который возвращает Back: ключи search пишутся в одном порядке.
Названия отчётов в breadcrumb берутся из тех же запросов, что читает loader;
в URL остаются только slug. Глубина больше 5, нескалярные params и state
больше 64 KiB отклоняются до запроса (`report.drill_depth_limit`,
`run.invalid_parameter`, `report.drill_state_limit`). Отказ `/drill`
показывает alert над таблицей; строки, URL и фокус остаются на месте. После
перехода фокус получает `h1` цели. С начала навигации перехода покидаемый
экран не пишет в URL поздние sort, scroll и submit: роутер собрал бы их
относительно адреса цели.

`tests/report-drill.spec.ts` содержит 8 сценариев (`--list`) на реальном API:
клик по ссылке даёт один `/drill` без `/run` цели, а Back, Forward и reload
идут через `/run`; `Enter` на ячейке, меню нескольких связей с клавиатуры и
мышью, удержанный `Enter` и self-link; отказ 403 с alert `run.denied`, фокусом
на ячейке и повтором (ответ подменён один раз настоящим envelope); пять
frames, отказ шестого без запроса и breadcrumb, равный сохранённым URL; drill
в то же состояние как новый frame со своим ответом; три сцены light/dark/mobile
с axe WCAG 2.2 A/AA, где `violations` и `incomplete` — ошибка, проверкой CSP и
отсутствия горизонтальной прокрутки страницы. Unit-тесты того же среза:
`tests/report-state.spec.ts` — frames, порядок ключей и пределы,
`tests/report-stream.spec.ts` — descriptors, ответ drill и одноразовая
передача блока. Fixture публикует носители в папке «Эталоны»:
`drill_categories` («Категории: переходы») с двумя связями на `category_id`,
одной на `odd_id` (NULL в каждой второй строке) и self-link на
`category_name`, добавленным второй ревизией, и цели `drill_products`,
`drill_suppliers`. Снимки `docs/img/s8b-drill-{light,dark,mobile}.png`
перезаписываются только с `SQLPLUS_UPDATE_SCREENSHOTS=1`.

S8c завершает S8 приёмкой и продуктовый код не меняет:
`tests/report-drill-acceptance.spec.ts` содержит 8 сценариев (`--list`) на
реальном API, весь набор после S8c — 239 тестов в 24 файлах. Спек сам создаёт
через API три носителя с содержимым и связями канона —
`sales_by_month_category_s8`, `orders_by_month_category_s8`, `order_lines_s8`
на `conn_nw`, папка `S8`, — выдаёт `acc_viewer` право `can_view` и в конце
снимает носители с публикации, также после неуспешного теста. Сценарии:
читатель проходит REF-1 → REF-2 → REF-3 из каталога с сортировкой и
`offset=40`, Back дважды и breadcrumb возвращают параметры, сортировку и
offset; скопированный адрес REF-3 открывает в другой сессии тот же экран одним
`/run`, а без `can_view` на REF-3 — `/403` без запросов run и drill; после
снятия `can_view` с цели та же ссылка получает `403 denied` без записи run и
alert `run.denied`, после перезагрузки ссылки в ячейке нет; `link_id` другой
ревизии и тело REF-1 на адресе другого отчёта — `403 denied`, поля `target`,
`target_slug` и `mapping` в теле — `400 invalid_request`, запрос без
CSRF-токена — `403 csrf`; NULL-триггер не даёт ссылки, тело с его строкой —
`400 invalid_request`; цепочка до REF-3 проходится одной клавиатурой от
палитры (`Control+k`) с точным списком остановок Tab до первой ячейки грида;
публикация ревизии REF-3 с новым обязательным параметром — `409` со списком
источников в редакторе; `pii`-колонки нет среди вариантов «Колонка-триггер», а
`PUT draft` со связью на неё — `400 invalid_request`. Отсутствие run в отказах
drill `denied` и `invalid_request` проверяется ответом `404` на
`GET /api/v1/runs/{trace_id}`. Спек идёт в режиме `serial`, `--repeat-each`
для него не годится: slug носителей фиксированы.

S7a5 завершён: `tests/authoring-acceptance.spec.ts` содержит 6 тестов (проверено
`node node_modules/@playwright/test/cli.js test tests/authoring-acceptance.spec.ts --list`). Автор создаёт
REF-3 → REF-2 → REF-1 с `_ui` slug на Northwind через UI, включая параметры,
preview, metadata, полный sort, formats и chart_config, seal/publish.
Viewer проверяет каталог, грид, переключение графика и маскирование ship_name.
API-записи используются только для ACL (редактор ACL — S7b), в отдельной
сессии. После проверок, в том числе неуспешных, afterEach снимает публикации
через Retire и восстанавливает ACL, сохраняя общий каталог для других specs.
В том же spec — отсутствие reference slug в именах файлов/каталогов и содержимом
web/src, неизменность `git status --porcelain -- web/` и SHA-256 отсортированного
списка путей с байтами файлов web/ (удалённый файл вносит фиксированный маркер),
отсутствие revision при Seal без sort, позиция парсера и конфликт двух editors.
Отдельный тест проверяет выравнивание статуса с Save под кнопками на desktop/mobile
и одну строку кнопок на desktop; bounding boxes приложены к отчёту теста.

Код снимает все три вкладки в light/dark/mobile; attachments идут в test-results.
Три представительных снимка находятся в
`docs/img/s7a-authoring-{light,dark,mobile}.png`: Design с preview в light,
Columns в dark, Visualization на 390×844. Они перезаписываются только с
`SQLPLUS_UPDATE_SCREENSHOTS=1` через S7a0 helper. Далее LOC1, затем S7b.

Нужны Node 24.x и Python-окружение backend из [api/README.md](../api/README.md).
Системный Node 22 на Windows заменять не требуется:

```powershell
cd D:\SQLplus\web
$env:Path = 'D:\SQLplus\.tools\node-v24.21.0-win-x64;' + $env:Path
npm ci
npm exec playwright install chromium
```

Если Python находится вне `api/.venv`, задайте `SQLPLUS_PYTHON` полным путём
к исполняемому файлу этого окружения.

## Запуск

Запустите backend по его README, затем настройте адрес прокси:

```powershell
$env:SQLPLUS_API_ORIGIN = 'http://127.0.0.1:8000'
npm run dev
```

Интерфейс доступен на `http://localhost:5173`. Все API-запросы проходят через
прокси `/api`; браузер получает cookie в том же origin. Без переменной прокси
использует `http://127.0.0.1:8765`, адрес тестовой fixture.

## Контракт и проверки

```powershell
npm run api:generate
npm run api:check
npm run build
npm run format:check
npm test
```

Генератор вызывает `create_app().openapi()` офлайн через
`tools/export_openapi.py`: без startup, базы и HTTP `/openapi.json`.
Сгенерированный `src/api/generated.ts` хранится в Git. Узкий override позволяет
`openapi-typescript` использовать закреплённый TypeScript 6 вместо его peer 5.x;
совместимость проверяют генерация и typecheck.

Playwright открывает видимый Chromium, запускает настоящий API на 8765 и
собранный интерфейс на 4173. Нужен настроенный локальный PostgreSQL 16, как
для API-тестов. Fixture создаёт две базы с проверяемыми именами `sqlplus_test_*`
и удаляет обе после прогона: метаданные и изолированный target для drift/queue.
Отчётные fixtures читают
`northwind` и `northwind_100k` через `northwind_ro`; эти источники не изменяются.
Нужны их локальные подключения из backend acceptance-окружения.
Порты 8765 и выбранный порт preview должны быть доступны. По умолчанию preview
использует 4173; адрес можно выбрать через `SQLPLUS_WEB_URL=http://localhost:5173`.
Браузер и сервер используют один адрес; работающий preview переиспользуется.
Журнал различает `[API fixture]` и `[Vite preview]` и показывает адрес запущенного
preview. Лимит старта API — 180 секунд, preview — 60 секунд. Для подробной
диагностики готовности серверов задайте `DEBUG=pw:webserver`.
При аварийном завершении fixture остаток можно убрать командой
`node scripts/e2e-api.mjs --cleanup`.

Тесты проверяют настоящие сессии и cookie, CSRF после reload, logout-all,
безопасные redirect, очистку cache при 401, ACL-поиск, темы и клавиатуру.
Набор проверяет папки за первой страницей, фильтры и Back,
сохранение видимых строк при пагинации после cold reload, пустые состояния,
schema drift и reset success/expiry/replay с очисткой fragment/cache/CSRF.
40 проверок отчёта покрывают metadata, wire types, URL/new tab/reload/Back,
сортировку и abort, короткие byte-pages, row/cell caps, NDJSON trailer,
PII masking, ACL/CSRF, draft/publication, графики/formats, семь отдельных
состояний, M-FIRST и доступность в трёх layouts.
16 сценариев S7a2 проверяют параметры, Preview, позиции SQL-ошибок, фокус
после смены вкладки, конфликты, маскирование, stale capture и WCAG/CSP.
Axe проверяет все WCAG 2.2 A/AA нарушения и сохраняет полный JSON аудита
в `web/test-results/` и attachments Playwright. Для `aria-hidden-focus` / `focusable-modal-open`
тест явно проверяет Tab/Shift+Tab и попытку фокусировки каждого найденного
фонового элемента, включая focus guards Radix: фокус остаётся внутри видимой
модалки. В тесте Seal рассмотрены три случая `incomplete`: в открытом меню
`aria-valid-attr-value` / `controlsWithinPopup` — axe не определяет, существует ли
id из `aria-controls` у триггера с `aria-haspopup`; тест проверяет, что это id
единственного видимого `role="menu"`. В диалоге подтверждения
`aria-hidden-focus` / `focusable-modal-open` относится к частям страницы, которые
Radix скрывает вокруг областей `aria-live` (в редакторе скрывается не весь `#root`);
тест проверяет удержание фокуса, включая узел внутри shadow root CodeMirror.
Там же `color-contrast` / `elmPartiallyObscuring` относится к описанию,
перенесённому на две строки: тест проверяет непрозрачность поверхности диалога
и при скрытой странице под ним требует, чтобы axe измерил текст диалога без
нарушений и `incomplete` (описание: 6,57:1 в светлой теме и 7,81:1 в тёмной
при пороге 4,5:1). Прочие результаты `incomplete` считаются ошибкой.
По умолчанию скриншоты сохраняются в `web/test-results/screenshots/`, не меняя `docs/img/`.
Переменная `SQLPLUS_UPDATE_SCREENSHOTS=1` обновляет следующие скриншоты, хранящиеся в Git.
Текущие скриншоты каталога — `docs/img/s5b-catalog-{light,dark,mobile}.png`;
скриншоты S5a остаются в `docs/img/s5a-shell-{light,dark,mobile}.png`.
Экран отчёта — `docs/img/s6a-report-{light,dark,mobile}.png`.
График — `docs/img/s6b-report-{light,dark,mobile}.png`.

M-FIRST ×100k можно повторить отдельно: `npm test -- tests/report-performance.spec.ts`.
По умолчанию JSON сохраняется только в `web/test-results/`; `SQLPLUS_UPDATE_EVIDENCE=1` обновляет файл evidence, хранящийся в Git.
Логин выполнен до таймера; 3 прогрева отбрасываются, затем берутся 20 замеров.
Клиент: `performance.now()` от `page.goto` до видимой data cell;
сервер: terminal `run.duration_ms` первого view с offset=0. Между прогонами
проверяется отсутствие running/queued run. Windows p95: 622 мс ≤1000 у клиента,
35 мс ≤300 у сервера. Выборка, железо, версии и hashes исходников —
[JSON evidence](../docs/evidence/s6b-m-first-windows-100k.json).

## Границы S6a/S6b

Главная страница показывает доступный каталог. После reload URL с cursor
начинает с указанной страницы; «Показать ещё» сохраняет её и добавляет следующие.
Отчёт показывает реальные metadata и строки. Дефолтный view cap — 500;
меньший бюджет ревизии учитывается. Короткие страницы добираются без пропусков;
row cap и cell-only truncation завершают подгрузку. Пустая выборка, неверный
параметр, таймаут и отсутствие прав имеют отдельные состояния.
Закрытая chart schema, семь состояний и p95 ×100k Windows проверены в S6b.
Редактор описан выше (S7a/S7b), drill — в абзаце S8b, экспорт — в S9b.
В S10 готовы пользователи, подключения, журнал запусков, retention и реестр расширений.
Функциональная приёмка: [s10-acceptance.md](../s10-acceptance.md), новый сквозной
тест и 48 браузерных регрессионных тестов. Нагрузка и память на ×1M — S13/S15.
Раздел `/ask` доступен author/admin при enabled NL-расширении и показывает
состояние недоступности; transport и форма вопроса остаются в X1.

CSRF и reset token хранятся только в памяти; в localStorage записывается тема.
Vite preview отправляет CSP без `unsafe-inline`, HSTS и защитные заголовки.
Блокировка прокрутки модальных overlay Radix пишет стили в constructed
stylesheet: `src/lib/style-singleton.ts` подменяет `react-style-singleton`
через alias в `vite.config.ts`, и CSP не отклоняет `<style>` при каждом
открытии. Враждебные строки на всех поверхностях с текстом author, admin,
target и API проверяет `tests/xss-corpus.spec.ts` (10 тестов), блокировку
прокрутки — тест overlay в `tests/foundation.spec.ts`
([s12-web-xss.md](../s12-web-xss.md)).
Каждый конец session — logout, logout-all, 401, смена своей роли — ведёт на
`/login`. При показе экрана входа `src/router.tsx` сбрасывает матчи router,
queries, блок drill и notice отката, так что страницу прежнего читателя
следующему отвечает сервер. Это и маскирование pii и secret во вкладке
проверяет `tests/disclosure-browser.spec.ts` (3 теста)
([s12-disclosure-web.md](../s12-disclosure-web.md)).
Production-развёртывание ещё не настроено: при публикации нужны HTTPS,
SPA fallback, прокси API и тот же профиль заголовков.
