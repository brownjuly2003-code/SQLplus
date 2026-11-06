# SQLplus v1 — контракт экранов

Статус: контракт S1a5 до реализации frontend. Документ замораживает ровно
семь экранов SQLplus v1, их маршруты, URL-state, роли, HTTP-вызовы и
наблюдаемые состояния. Он предназначен для frontend/backend-разработчиков,
reviewers и QA.

Источники истины: `ARCHITECTURE.md` §§5, 6, 8, 9; `API.md`;
`EXEC_PIPELINE.md`; `SECURITY.md`; `ACCEPTANCE.md` §§9–10. HTTP status,
request/response schema и `error_class` определяет `API.md`; этот документ
определяет только browser navigation и presentation. Слова «должен», «только»
и «запрещено» нормативны.

## 1. Замороженный набор и маршруты

| № | Экран | TanStack Router path | Кто видит |
|---:|---|---|---|
| 1 | Login | `/login` | Anonymous; active session уходит на безопасный `redirect` или `/`, кроме reset-mode |
| 2 | Catalog | `/` | `viewer`, `author`, `admin`; строки уже отфильтрованы backend ACL |
| 3 | Report | `/r/$slug` | Любая authenticated role с применимым `can_view`; unpublished metadata — только editor с `can_edit` |
| 4 | Author editor | `/authoring/new`, `/authoring/$slug` | `author`/`admin`; existing report требует `can_edit`, отдельные действия — свои capabilities |
| 5 | Revision history | `/authoring/$slug/history` | `author`/`admin` + `can_edit` |
| 6 | Admin | `/admin/users`, `/admin/connections`, `/admin/runs`, `/admin/extensions` | Только `admin` |
| 7 | «Спросить» | `/ask` | `author`/`admin`, только когда discovery вернул enabled `kind=nl` |

`/403` и catch-all 404 — системные result pages, а не восьмой и девятый
экраны. Links и ACL входят вкладками в Author editor; Revision history остаётся
отдельным экраном из-за собственного списка, diff и rollback flow.

### 1.1 Typed path и search schema

Все route modules задают `validateSearch`; невалидный search не приводится
молча к другому смыслу. Он показывает `route.invalid_search`, не вызывает
execution API и предлагает удалить query string. Default values
канонизируются и не записываются в URL.

```ts
type UrlScalar = string | number | boolean | null
type UrlParams = Record<string, UrlScalar>
type UrlSort = Array<{
  column: string
  direction: 'asc' | 'desc'
  nulls: 'first' | 'last'
}>
type PathFrame = {
  slug: string
  params: UrlParams
  sort: UrlSort
  offset: number
}
```

| Path | Search schema | Default и ограничение |
|---|---|---|
| `/login` | `{redirect?: string}` | Только same-origin path, начинающийся с `/`; иначе `/`. Fragment `reset_token` включает reset-mode (§3) |
| `/` | `{folder?: string, status?: 'published'|'draft'|'retired', search?: string, cursor?: string}` | Первый cursor и пустой search опускаются. Нет folder = все папки; `folder=` = «Без папки», как в API |
| `/r/$slug` | `{params?: UrlParams, sort?: UrlSort, offset?: number, path?: PathFrame[]}` | `params={}`, sealed sort, `offset=0`, `path=[]`; `offset` — integer ≥ 0, `path.length ≤ 5` |
| `/authoring/new` | `{connection_id?: id}` | ID остаётся decimal string; SQL/secret никогда не входят в URL |
| `/authoring/$slug` | `{tab?: 'design'|'columns'|'visualization'|'links'|'acl', params?: UrlParams}` | `tab='design'`, `params={}`; params относятся только к Preview |
| `/authoring/$slug/history` | `{cursor?: string, revision_id?: id, against_revision_id?: id}` | Выбранная revision и сторона diff shareable; default diff — с предыдущей revision |
| `/admin/users` | `{role?: 'admin'|'author'|'viewer', is_active?: boolean, search?: string, cursor?: string}` | Exact API filters |
| `/admin/connections` | `{is_active?: boolean, search?: string, cursor?: string, connection_id?: id}` | `connection_id` выбирает detail drawer, не раскрывает secret |
| `/admin/runs` | `{user_id?: id, report_id?: id, connection_id?: id, status?: RunStatus, error_class?: string, completeness?: Completeness, trace_id?: uuid, started_from?: timestamp, started_to?: timestamp, cursor?: string}` | Exact API filters; timestamps RFC 3339 UTC |
| `/admin/extensions` | `{enabled?: boolean, cursor?: string, extension_id?: id}` | `extension_id` выбирает detail drawer |
| `/ask` | `{extension?: string, connection_id?: id, report_slug?: string, draft_version?: number}` | `connection_id` выбирается до ask; `report_slug` и positive integer `draft_version` присутствуют вместе, а context фиксирует ту же connection |

Objects/arrays search-кодек TanStack Router сериализует как canonical JSON с
base64url без padding. Decoder ограничивает decoded search 64 KiB. Ключи
`params` сверяются с `RevisionView.parameters`; значения сериализуются в их
wire type. В v1 в URL допустимы только parameters с `sensitivity=none`.
`pii`/`secret` cells, raw rows, SQL, question, answer, tokens и credentials в
URL, browser history и breadcrumb запрещены.

S1b5 проверил reload только на упрощённом `column:direction` codec. Поэтому
описанный canonical JSON/base64url codec, поле `nulls` и восстановление полного
`params/sort/offset/path` остаются обязательным product Playwright control S6a.

При запуске отчёта форма сначала меняет `params` и сбрасывает `offset=0` одним
navigation commit. Infinite scroll обновляет `offset` через `replace`, чтобы
не создавать history entry на каждый block. Сортировка обновляет `sort`,
сбрасывает block cache и `offset=0`, отменяет устаревший request. Drill делает
`push`: текущие `slug/params/sort/offset` добавляются в `path`, а target
становится текущим route. На глубине 5 следующий drill запрещён с
`report.drill_depth_limit`; frontend никогда не отбрасывает старый frame
молча. Browser Back и breadcrumb восстанавливают frame без локального store.

Ответ `/drill` — первый block target: grid target показывает его без второго
запроса. Следующие blocks, сортировку, Back, Forward, reload, breadcrumb и
открытие того же URL в другой сессии выполняет `/run`. Ключи state пишутся в
URL в одном порядке `params`, `sort`, `offset`, `path`, поэтому URL frame в
breadcrumb побайтно совпадает с URL, на который возвращает Back. Если state с
новым frame не помещается в 64 KiB, drill запрещён до запроса с
`report.drill_state_limit`.

## 2. Общая оболочка

После login все экраны используют один shell. Header остаётся видимым, sidebar
сворачивается, main landmark содержит единственный `h1`. Активная role влияет
на видимость navigation, но не заменяет backend guard.

```text
┌────────────────────────────────────────────────────────────────────────────┐
│ SQLplus   [⌘ Найти отчёт  Ctrl+K]        [light|dark|system]  [Имя ▾]      │
├──────────────┬─────────────────────────────────────────────────────────────┤
│ Каталог      │ Breadcrumb                                                  │
│ Авторство *  │                                                             │
│ Спросить  *  │                         main                                │
│ Админка   ** │                                                             │
└──────────────┴─────────────────────────────────────────────────────────────┘
* author/admin и соответствующий discovery/ACL; ** только admin
```

- shadcn/ui: `Button`, `Input`, `Form`, `Dialog`, `AlertDialog`, `Sheet`,
  `Tabs`, `Command`, `Breadcrumb`, `DropdownMenu`, `Select`, `Checkbox`,
  `Switch`, `Tooltip`, `Skeleton`, `Alert`, `Toast` и semantic table wrappers.
- Theme switch имеет modes `light`, `dark`, `system`, хранит выбор в
  `localStorage` key `sqlplus-theme`, а `system` слушает
  `prefers-color-scheme`. Все цвета идут только через shadcn tokens.
- `Ctrl+K` всегда открывает `Command`; поиск вызывает ACL-filtered catalog и
  никогда не показывает viewer draft/retired. `Escape` закрывает overlay,
  focus возвращается инициатору. На macOS acceptance всё равно посылает
  `Control+K`; `Meta+K` может быть дополнительным alias.
- Первый tab stop — skip-link к `main`, затем header, breadcrumb, actions,
  форма и content. Dialog/Sheet удерживает focus только пока открыт; после
  mutation focus переходит к alert/toast или первому invalid field.
- Динамические статусы объявляются через `aria-live="polite"`; destructive и
  blocking errors — через `role="alert"`. ECharts canvas имеет accessible
  name/description, а те же данные доступны в соседней таблице.
- Desktop contract — viewport ≥1280 px. При меньшей ширине sidebar становится
  Sheet, action rows переносятся, формы становятся одноколоночными; таблица не
  превращается в cards и прокручивается по горизонтали внутри main.

### 2.1 Shell HTTP calls

| METHOD PATH | Когда вызывается |
|---|---|
| `GET /api/v1/auth/me` | Root loader каждого cold load; 401 очищает client auth state и ведёт на `/login?redirect=...` |
| `GET /api/v1/auth/csrf` | После reload перед первой authenticated mutation, если token не сохранён только в memory; повтор после session rotation |
| `POST /api/v1/auth/logout` | User подтверждает «Выйти»; затем cookie/client cache очищаются и открывается `/login` |
| `POST /api/v1/auth/logout-all` | User подтверждает «Выйти на всех устройствах» |
| `GET /api/v1/reports?search=...&limit=...` | Debounced Command search; cache key включает principal и filters |
| `GET /api/v1/extensions?kind=nl&limit=100` | Только для `author`/`admin` при shell load; единственный сигнал показа `/ask` |

### 2.2 User-visible message keys

UI показывает стабильный key и локализованный текст, но не raw database,
driver или provider message. `details.message_key` из API выбирает более
точный key, а неизвестный key падает в безопасный `common.error`.

| Key | Текст v1 |
|---|---|
| `common.loading` | «Загрузка…» |
| `common.error` | «Не удалось выполнить действие. Код: {trace_id}.» |
| `service.unavailable` | «SQLplus временно недоступен. Повторите позже.» |
| `request.invalid` | «Запрос содержит неверные данные.» |
| `connection.tls_required` | «Для удалённого сервера выберите режим SSL verify-full: только он проверяет сертификат и имя сервера.» |
| `connection.secret_required` | «При смене хоста или порта введите секрет заново: сохранённый не отправляется на новый адрес.» |
| `extension.auth_required` | «При смене адреса сервиса замените или удалите токен: сохранённый не отправляется на новый адрес.» |
| `acl.load_failed` | «Не удалось загрузить ACL отчёта.» |
| `acl.directory_failed` | «Не удалось загрузить справочник пользователей.» |
| `acl.search_hint` | «Введите имя или login пользователя.» |
| `acl.page_in_table` | «Все найденные на этой странице пользователи уже в таблице.» |
| `acl.no_manager_hint` | «Ни у кого не отмечено право «Управление ACL». Сервер отклонит такое сохранение.» |
| `acl.last_manager` | «Сохранение отклонено: в ACL должен остаться хотя бы один действующий автор или администратор с правом «Управление ACL». Право у зрителей и у неактивных пользователей не считается.» |
| `acl.changed` | «ACL отчёта изменён после загрузки формы. Перечитайте список и повторите правки.» |
| `route.invalid_search` | «Параметры ссылки неверны. Откройте экран без них.» |
| `route.forbidden` | «Недостаточно прав для этого раздела.» |
| `route.not_found` | «Страница не найдена.» |
| `auth.invalid` | «Неверный логин или пароль. После пяти неудачных попыток вход блокируется на 15 минут.» |
| `auth.rate_limited` | «Слишком много попыток входа с этого адреса. Подождите минуту и повторите.» (HTTP 429 от nginx на login, `deploy/nginx/sqlplus.conf`) |
| `catalog.empty` | «Доступных отчётов нет.» |
| `catalog.no_matches` | «По вашему запросу ничего не найдено.» |
| `catalog.schema_drift` | «Схема источника изменилась.» |
| `run.empty` | «По заданным параметрам строк нет.» |
| `run.truncated` | «Показана не вся выборка. Уточните параметры или используйте экспорт.» |
| `run.timeout` | «Время выполнения отчёта истекло. Уточните параметры и повторите.» |
| `run.denied` | «Нет прав на выполнение отчёта.» |
| `run.invalid_parameter` | «Проверьте значение параметра. Параметр: {name}.» (`name=null` → «Проверьте значение параметра.») |
| `run.schema_drift` | «Схема источника изменилась. Отчёт требует обновления.» |
| `run.queue_timeout` | «Очередь занята. Повторите позже.» |
| `run.connection_unavailable` | «Источник данных недоступен. Повторите позже.» |
| `run.unsupported_output_type` | «Тип данных источника не поддерживается.» |
| `run.driver_error` | «Источник не смог вернуть результат. Код: {trace_id}.» |
| `run.byte_cap_too_small` | «Результат не помещается в установленный лимит.» |
| `run.sql_rejected` | «SQL не прошёл проверку.» |
| `parse_error` | «Ошибка синтаксиса SQL.» |
| `one_select_statement_required` | «Нужен один запрос SELECT.» |
| `multiple_statements_not_allowed` | «Допустим только один SQL-запрос.» |
| `data_modification_not_allowed` | «Изменение данных запрещено, в том числе внутри WITH.» |
| `select_into_not_allowed` | «SELECT INTO запрещён.» |
| `row_locking_not_allowed` | «Блокировка строк запрещена.» |
| `function_not_allowed` | «Запрос использует запрещённую функцию.» |
| `nul_character_not_allowed` | «SQL содержит недопустимый нулевой символ.» |
| `unpaired_surrogate_not_allowed` | «SQL содержит недопустимый символ Unicode.» |
| `unterminated_block_comment` | «Не закрыт блок комментария.» |
| `unterminated_escape_string` | «Не закрыта строка с экранированием.» |
| `unterminated_unicode_string` | «Не закрыта строка Unicode.» |
| `unterminated_quoted_identifier` | «Не закрыты кавычки имени.» |
| `unterminated_standard_string` | «Не закрыта строка SQL.» |
| `unterminated_dollar_quote` | «Не закрыта строка с dollar-кавычками.» |
| `parameter_left_boundary_required` | «Отделите параметр от предыдущего имени.» |
| `parameter_name_too_long` | «Имя параметра длиннее 128 символов.» |
| `parameter_metadata_missing` | «Добавьте определение параметра, используемого в SQL.» |
| `parameter_metadata_unused` | «Параметр задан, но не используется в SQL.» |
| `parameter_type_not_allowed` | «Тип параметра не поддерживается.» |
| `native_placeholder_reserved` | «Используйте именованные параметры :name вместо $1.» |
| `string_continuation_comment_not_supported` | «Комментарий между частями строкового литерала не поддерживается.» |
| `duplicate_output_alias` | «Имена колонок результата не должны повторяться.» |
| `output_alias_required` | «Задайте явное имя каждой колонки результата.» |
| `invalid_sort_contract` | «Сортировка ссылается на отсутствующую колонку.» |
| `invalid_link_source` | «Проверьте колонки, используемые в связях.» |
| `links.source_invalid` | «Колонка-триггер или колонка-источник параметра отсутствует, скрыта или содержит чувствительные данные.» |
| `links.unavailable` | «Цель не опубликована или недоступна этому автору.» |
| `links.contract_changed` | «Контракт параметров цели изменился. Обновите контракт связи.» |
| `links.mapping_invalid` | «Проверьте параметры цели: имя параметра неизвестно или обязательный параметр не связан с колонкой.» |
| `links.check_failed` | «Не удалось проверить контракты связей. Повторите проверку.» |
| `links.catalog_failed` | «Не удалось загрузить опубликованные цели. Повторите проверку.» |
| `links.checking` | «Проверка контрактов связей…» |
| `links.checked` | «Контракты связей проверены.» |
| `links.trigger_required` | «Выберите видимую колонку без чувствительных данных.» |
| `links.target_required` | «Выберите опубликованную цель.» |
| `links.required_mapping` | «Обязательный параметр без значения по умолчанию нужно связать с колонкой.» |
| `links.mapping_required` | «Свяжите хотя бы один параметр цели с колонкой.» |
| `links.label_invalid` | «Введите подпись связи длиной от 1 до 256 символов.» |
| `links.duplicate` | «Связь с этой колонкой, целью и подписью уже существует.» |
| `links.empty` | «Связей пока нет. Добавьте переход к опубликованному отчёту.» |
| `preview.key_columns_not_unique` | «В предпросмотре есть повторяющиеся значения ключевых колонок.» |
| `draft.conflict` | «Черновик изменён в другой сессии. Перезагрузите его перед сохранением.» |
| `seal.sort_contract_required` | «Задайте полный контракт сортировки и tie-breaker для всех ключевых колонок на вкладке „Колонки“.» |
| `seal.invalid_sort_contract` | «Исправьте колонки, направление и tie-breaker в контракте сортировки на вкладке „Колонки“.» |
| `seal.invalid_presentation` | «Исправьте вид отчёта, настройки графика или форматы на вкладке „Визуализация“.» |
| `seal.preview_required` | «Предпросмотр отсутствует или устарел. Выполните предпросмотр перед Seal.» |
| `seal.noncanonical_sql` | «Сохраните SQL в редакторе и повторите предпросмотр.» |
| `seal.invalid_parameter_contract` | «Исправьте определения параметров на вкладке „Дизайн“.» |
| `idempotency.conflict` | «Ключ действия уже использован с другими данными. Проверьте результат и подтвердите новое действие.» |
| `publication.incompatible_contract` | «Публикация отклонена: контракты связанных отчётов несовместимы. Проверьте перечисленные отчёты.» |
| `publication.incompatible_contract_hidden` | «Публикация отклонена: новый контракт несовместим со связями из отчётов, которые вам недоступны. Обратитесь к администратору.» |
| `resource.conflict` | «Состояние отчёта изменилось. Перезагрузите актуальные данные перед новым действием.» |
| `run.draft_conflict` | «Версия черновика изменилась во время предпросмотра. Перезагрузите черновик и повторите.» |
| `draft.empty_columns` | «Сначала выполните предпросмотр, чтобы захватить колонки.» |
| `history.empty` | «У отчёта пока нет ревизий.» |
| `history.select_hint` | «Выберите ревизию в списке, чтобы увидеть её содержимое и отличия от предыдущей.» |
| `history.no_previous` | «Предыдущей ревизии нет: показано полное содержимое ревизии.» |
| `history.revision_not_found` | «Ревизия не найдена в этом отчёте.» |
| `history.against_not_found` | «Ревизия для сравнения не найдена в этом отчёте. Выберите другую.» |
| `history.sql_unchanged` | «Текст SQL не отличается.» |
| `history.no_changes` | «Отличий нет.» |
| `history.list_failed` | «Не удалось загрузить список ревизий.» |
| `history.detail_failed` | «Не удалось загрузить ревизию.» |
| `history.diff_failed` | «Не удалось загрузить сравнение ревизий.» |
| `history.rollback_refused` | «Черновик не заменён: его изменили в другой сессии после открытия подтверждения. Повторите действие, чтобы прочитать его версию заново.» |
| `admin.empty` | «Записей с такими фильтрами нет.» |
| `extension.none_enabled` | «Доступных расширений нет.» |
| `extension.no_suggestion` | «Ответ получен без черновика для сохранения.» |
| `extension.unreachable` | «Сервис подсказок недоступен. Остальные разделы SQLplus работают.» |
| `extension.timeout` | «Сервис подсказок не ответил за 30 секунд.» |
| `extension.connection_context` | «Не удалось прочитать схему выбранного источника. Повторите позже.» |
| `extension.upstream_error` | «Сервис подсказок вернул ошибку. Повторите позже.» |
| `extension.invalid_response` | «Сервис подсказок вернул неподдерживаемый ответ.» |
| `report.drill_depth_limit` | «Достигнута максимальная глубина переходов: 5.» |
| `report.drill_state_limit` | «Цепочка переходов не помещается в адрес страницы. Вернитесь на уровень выше.» |

Для `503 connection` extension proxy frontend нормативно отображает
`details.reason`: `unreachable` → `extension.unreachable`, `timeout` →
`extension.timeout`, `connection_context` → `extension.connection_context`,
`upstream_status` → `extension.upstream_error`, `invalid_response` →
`extension.invalid_response`. Неизвестный reason остаётся `common.error`; raw
provider status/body не показываются.

### 2.3 Применимость обязательных состояний

`—` означает, что экран не выполняет такой класс операции; он не должен
имитировать это состояние. `schema drift` и `queue full` в Admin являются
строками журнала, а не ошибками загрузки admin page.

| Экран | loading | empty | truncated | timeout | denied | invalid parameter | schema drift | queue full | прочая error |
|---|---|---|---|---|---|---|---|---|---|
| Login | `common.loading` | — | — | — | — | `request.invalid` | — | — | `auth.invalid`, `auth.rate_limited`, `service.unavailable` |
| Catalog | `common.loading` | `catalog.empty` / `catalog.no_matches` | — | — | — | `request.invalid` | badge `catalog.schema_drift` | — | `common.error` |
| Report | `common.loading` | `run.empty` | `run.truncated` | `run.timeout` | `run.denied` | `run.invalid_parameter` | `run.schema_drift` | `run.queue_timeout` | соответствующий `run.*`, затем `common.error` |
| Author editor | `common.loading` | `draft.empty_columns` | `run.truncated` в Preview | `run.timeout` | `run.denied` | `run.invalid_parameter` | —: Preview захватывает новый fingerprint | `run.queue_timeout` | `draft.conflict`, `run.draft_conflict`, остальные `run.*`, `common.error` |
| Revision history | `common.loading` | `history.empty` | — | — | `run.denied` | `request.invalid` | — | — | `history.list_failed`, `history.detail_failed`, `history.diff_failed`, `history.revision_not_found`, `history.against_not_found`, `resource.conflict` с `history.rollback_refused`, `common.error` |
| Admin | `common.loading` | `admin.empty` | run-row `truncated` | connection test `run.timeout` | `route.forbidden` / `run.denied` | `request.invalid` | run-row `run.schema_drift` | run-row `run.queue_timeout` | `common.error` |
| «Спросить» | `common.loading` | `extension.none_enabled` / `extension.no_suggestion` | — | `extension.timeout` | `run.denied` | `request.invalid` | — | — | `extension.unreachable`, `extension.connection_context`, `extension.upstream_error`, `extension.invalid_response`, `common.error` |

## 3. Экран 1 — Login

Назначение: создать новую server session без раскрытия существования login.
Route: `/login`; search — только validated `redirect`. Роль до успеха —
anonymous.

Reset-mode того же экрана: `/login#reset_token=<token>` имеет приоритет над
active-session redirect. Loader переносит token только в memory и сразу
удаляет fragment через history.replaceState; token не попадает в cache/logs.
Форма «Новый пароль» и «Повторите пароль» проверяет совпадение и API password
policy, отправляет `POST /api/v1/auth/password/reset` с `{token, new_password}`.
При 204 очищает token, auth/CSRF/cache и показывает обычный login с сообщением
об успехе. При 400 показывает недействительную/истёкшую ссылку без раскрытия
пользователя; 503 допускает ручной повтор. Фокус — новый пароль, затем повтор,
submit; error — accessible alert. Refresh после удаления fragment требует
повторного открытия исходной ссылки. S5b проверяет success, expired/replayed
token и reset при уже active session; S2b проверяет server invalidation.

```text
┌────────────────────────────────────────────────────────────────────────────┐
│                                  SQLplus                                   │
│                         ┌──────────────────────┐                           │
│                         │ Вход                 │                           │
│                         │ Логин    [________]  │                           │
│                         │ Пароль   [________]  │                           │
│                         │ [ Войти ]            │                           │
│                         │ alert / trace_id     │                           │
│                         └──────────────────────┘                           │
└────────────────────────────────────────────────────────────────────────────┘
```

Narrow: card занимает ширину viewport с 16 px gutters; порядок полей и кнопки
не меняется.

Компоненты: shadcn `Card`, `Form`, `Input`, `Label`, `Button`, `Alert`,
`Skeleton`. Первый focus — login; `Tab` → password → submit; `Enter` submit.
После 400/401 focus идёт в alert, затем возвращается к login; текст для
unknown login, wrong password и действующей блокировки один (`auth.invalid`):
сервер отвечает на них одинаковым 401 (S12-AUTH-01), и экран не говорит,
заблокирован ли вход.

| METHOD PATH | Момент вызова |
|---|---|
| `GET /api/v1/auth/me` | Loader проверяет active session; при 200 вне reset-mode route заменяется на безопасный redirect |
| `POST /api/v1/auth/login` | Submit обычной формы; success сохраняет CSRF только в memory и делает `replace` на redirect/`/` |
| `POST /api/v1/auth/password/reset` | Submit reset-mode; 204 возвращает обычный login |

## 4. Экран 2 — Catalog

Назначение: показать только доступные отчёты, folder/status/search и открыть
один metadata-driven Report. Route `/`; URL-state точно соответствует filters
таблицы §1.1. Viewer никогда не получает draft/retired; author/admin видит их
только с `can_edit`.

```text
┌────────────────────────────────────────────────────────────────────────────┐
│ Catalog                                      [ + Новый отчёт ] author/admin│
├──────────────┬─────────────────────────────────────────────────────────────┤
│ Folders      │ [Поиск________________] [Status ▾]                          │
│ • Все        │ ┌──────────────────────┬──────────┬─────────┬─────────────┐ │
│ • Sales      │ │ Название             │ Folder   │ Status  │ Состояние   │ │
│ • Operations │ ├──────────────────────┼──────────┼─────────┼─────────────┤ │
│              │ │ Продажи по месяцам   │ Sales    │ publish │ ready       │ │
│              │ │ Заказы               │ Sales    │ draft   │ drift       │ │
│              │ └──────────────────────┴──────────┴─────────┴─────────────┘ │
│              │                                      [Показать ещё]        │
└──────────────┴─────────────────────────────────────────────────────────────┘
```

Narrow: folders становятся `Select`, filters переносятся в две строки,
catalog table прокручивается горизонтально. Компоненты: `Input`, `Select`,
`Button`, `Badge`, `Skeleton`, `Alert`, semantic table; Command использует те
же cards/cache.

Focus: search → folder → status → first result → pagination/action. `ArrowUp`
и `ArrowDown` двигают Command results; catalog rows остаются обычными links и
активируются `Enter`. При изменении filter cursor удаляется. Drift — видимый
badge `catalog.schema_drift`, не пустой список.

| METHOD PATH | Момент вызова |
|---|---|
| `GET /api/v1/reports` | Loader и каждое debounced изменение `folder/status/search`; cursor — только «Показать ещё» |
| `GET /api/v1/reports/{slug}` | Prefetch по focus/hover и затем loader Report; не используется для обхода list ACL |
| `GET /api/v1/connections` | Только после перехода в create flow, не для viewer catalog |

## 5. Экран 3 — Report

Назначение: один metadata-driven renderer `/r/$slug` для любого report:
параметры, Table/Chart, drill, breadcrumb, export и честные execution states.
Route/search определены §1.1; SQL и per-report компоненты отсутствуют.

```text
┌────────────────────────────────────────────────────────────────────────────┐
│ Catalog / Продажи / Заказы                    [Экспорт CSV] [Изменить *]   │
├────────────────────────────────────────────────────────────────────────────┤
│ Параметры: [from_date____] [to_date____]                 [ Выполнить ]     │
│ [Таблица] [График]                                                        │
│ ┌────────────────────────────────────────────────────────────────────────┐ │
│ │ AG Grid: server blocks, sticky header, sortable columns               │ │
│ │ month       category              sales_amount                        │ │
│ │ 2026-01     Beverages ↗           12 345,67                           │ │
│ └────────────────────────────────────────────────────────────────────────┘ │
│ status / completeness / trace_id                                          │
└────────────────────────────────────────────────────────────────────────────┘
* только can_edit
```

Narrow: parameter form становится одной колонкой, actions уходят в overflow,
tabs остаются сверху, AG Grid получает собственный horizontal scroll и высоту
не менее 50 vh. Chart идёт под form и не заменяет доступную grid table.

Компоненты: shadcn `Form`, typed inputs, `Button`, `Tabs`, `Breadcrumb`,
`DropdownMenu`, `Alert`, `Toast`; AG Grid Community **Infinite Row Model** с
unknown row count; ECharts только из `chart_config`. `cacheBlockSize=100` по
default API page. Новый sort отменяет старый fetch и запрашивает offset 0;
partial block без trailer отбрасывается. `complete_empty` показывает
`run.empty`. `truncated` принимает полученные rows и показывает
`run.truncated`, а финальность определяет по `truncation_reasons`:

- `row_cap` terminal и задаёт конечный `lastRow=offset+row_count`;
- один `cell_cap` без `page_size`, `row_cap` и `byte_cap` terminal, потому что
  source исчерпан; вместе с другой причиной он наследует её смысл;
- `page_size` или `byte_cap` без `row_cap` nonterminal при положительном
  progress. Adapter добирает диапазон текущего `getRows` несколькими POST по
  EXEC_PIPELINE §8 и передаёт полный grid block с unknown row count.

Short response по `byte_cap` не сдвигает grid indices и не пропускает строки.
Datasource завершается при `complete`, `complete_empty`, terminal
`truncated/row_cap`, terminal cell-only truncation либо error
trailer/transport failure.

R1-A07: закрытая schema — API «Budget, sort и presentation»:
`visualization=table|chart`, config ровно `{type,x,y,series,stacked}`,
`type=bar|line`; nullable series, strict boolean stacked; chart требует config.
Ссылки указывают только на visible scalar columns с sensitivity none;
y — numeric, x/series — category types из API. Format kinds:
plain/text/number/percent/date/datetime/boolean, unknown fields запрещены.

`ReportChart` собирает ECharts options явным отображением полей:
type → локальный bar/line renderer; x → category axis; y → value axis;
series → отдельные datasets по значению колонки, null → одна серия;
stacked → локальный постоянный stack key либо отсутствие stack.
Labels берутся из column label; names/values остаются text.
Используется canvas и `tooltip.renderMode=richText`, без HTML renderer,
`eval`, передачи callbacks, templates или spread config в options.
Из metadata не исполняются функции. Таблица остаётся доступной с клавиатуры.

График использует только строки текущего view и его cap; дополнительных
неограниченных запросов нет. NULL y даёт gap. Нечисловой/нефинитный y,
unsafe integer либо повторная пара (x, series) отключает график с объяснением,
а таблица остаётся доступной; клиент не суммирует дубликаты и не скрывает
ошибку преобразования. Bigint/numeric сохраняются строками в table/tooltip;
числовая ось использует finite Number, safe integer проверяется отдельно.
Любая неполнота view отражается рядом с графиком.

Focus: breadcrumb → fields в `position` order → Выполнить → export →
view tabs → grid. AG Grid использует стандартные arrows/Home/End/PageUp/PageDown.
`links[]` группируются по server-provided `trigger_column`, совпадающему с
именем текущей колонки. `Enter` на единственном link этой ячейки запускает
drill; при нескольких links этой ячейки открывает keyboard menu; `Escape`
закрывает его. После run focus остаётся на initiator,
а alert объявляется live. NULL trigger не является link.

Ячейка с link показывает своё значение кнопкой. Подсказка кнопки — label
единственной связи либо «Переходы»; при нескольких связях labels становятся
пунктами menu в порядке `links[]`. Menu не модальное: оно не блокирует
страницу, клик вне menu закрывает его и оставляет focus там, куда его поставил
указатель. Кнопка занимает высоту строки и не уже 24px. Кнопка не входит в
Tab order: с клавиатуры её заменяет `Enter` на ячейке.
Успешный drill переносит focus на `h1` target, отказ оставляет focus на
ячейке и показывает alert над grid; строки и URL source при отказе не
меняются. Пока drill выполняется, второй не запускается. Breadcrumb
появляется при непустом `path`: «Каталог», названия отчётов frames и текущий
отчёт; без `path` остаётся ссылка «Каталог».

| METHOD PATH | Момент вызова |
|---|---|
| `GET /api/v1/reports/{slug}` | Route loader получает card, capabilities и current `RevisionView`; revision null не запускает grid |
| `POST /api/v1/reports/{slug}/run` | Submit параметров и каждый требуемый Infinite block; body берётся только из URL-state |
| `POST /api/v1/reports/{slug}/drill` | Activation server-provided `links[]`; client отправляет только `source_revision_id`, `link_id`, row values и target paging/sort |
| `POST /api/v1/reports/{slug}/export` | Явное подтверждение Export; button видим только при `can_export && export_allowed` |
| `GET /api/v1/runs/{trace_id}` | После EOF потока до начала скачивания; `succeeded` с совпадающими trace/revision/byte_count разрешает файл |

S9b: «Экспорт CSV» открывает подтверждение с опцией «Добавить BOM для Excel».
Экспорт использует применённые параметры и сортировку из URL, без offset и
page_size. Неприменённые правки формы не участвуют. До terminal status видны
«Подготовка CSV…» / «Проверка результата…» и «Отменить экспорт».
После проверки UI сообщает «CSV готов» с количеством строк, отдельно
помечает усечение либо отсутствие данных. Браузер получает файл
`<slug>-r<revision_no>.csv` только после проверки потока и RunStatus.
Отказ, оборванный поток, несовпадение ревизии или размера не создают скачивание.
Отмена, уход или смена применённых параметров прерывают запрос и исключают
позднее сохранение. Escape закрывает подтверждение и возвращает фокус кнопке.
Пустой результат после экспорта: [светлая тема, 1440 px](img/s9b-export-1440.png)
и [тёмная тема, 390 px](img/s9b-export-390.png).

403 никогда не превращается в empty grid. 409 `schema_drift`, 503
`queue_timeout` и 504 `timeout` используют отдельные keys из §2.2. Любой
`trace_id` можно скопировать, но viewer не получает admin journal link.

## 6. Экран 4 — Author editor

Назначение: создать report и редактировать единственный mutable draft,
выполнить Preview, захватить columns, настроить presentation/links/ACL, затем
seal/publish. Routes `/authoring/new` и `/authoring/$slug`; вкладки `links` и
`acl` находятся здесь. Роль `author`/`admin`; каждый existing report требует
`can_edit`, publish и ACL дополнительно проверяют свои capabilities.

```text
┌────────────────────────────────────────────────────────────────────────────┐
│ Author / sales_by_month_category        [Сохранить] [Preview] [Seal ▾]    │
├───────────────────────────────┬────────────────────────────────────────────┤
│ [Design][Columns][Chart]      │ Preview                                    │
│ [Links][ACL]                  │ ┌────────────────────────────────────────┐ │
│ SQL (CodeMirror 6)            │ │ AG Grid Community / honest state       │ │
│ ┌───────────────────────────┐ │ └────────────────────────────────────────┘ │
│ │ SELECT ... :from_date     │ │ schema fingerprint / warnings             │
│ └───────────────────────────┘ │                                            │
│ Parameters / sort / budgets   │                                            │
└───────────────────────────────┴────────────────────────────────────────────┘
```

Narrow: editor и preview складываются вертикально; resizable split исчезает,
tabs прокручиваются горизонтально. CodeMirror имеет минимум 12 строк, preview
grid — собственный scroll. Компоненты: CodeMirror 6 PostgreSQL mode;
`Tabs`, `Form`, `Input`, `Select`, `Checkbox`, `Table`, `Dialog`, `AlertDialog`,
`Button`, `Alert`; AG Grid Community для Preview; ECharts preview для chart.

`Ctrl+S` делает PUT draft, `Ctrl+Enter` — Preview после successful save;
`Ctrl+K` остаётся global palette. Tab order начинается с title/actions, затем
active tab. CodeMirror доступен как textbox с label. Validation focus идёт к
первому field или SQL parser position. Seal, publish, retire и replacement ACL
требуют confirm dialog; focus после успеха возвращается action и объявляет
новую version/revision.

| METHOD PATH | Момент вызова |
|---|---|
| `GET /api/v1/connections` | New-report loader и connection selector; только safe active `can_use` choices |
| `POST /api/v1/reports` | Submit `/authoring/new`; success заменяет route на `/authoring/$slug` |
| `GET /api/v1/reports/{slug}/draft` | Editor loader/reload после conflict |
| `PUT /api/v1/reports/{slug}/draft` | Явное Save/Ctrl+S; full replacement с current `version` |
| `POST /api/v1/reports/{slug}/preview` | Явное Preview/Ctrl+Enter после save; показывает NDJSON result; только успешный trailer подтверждает захват columns/fingerprint, после него GET draft получает новую version |
| `POST /api/v1/reports/{slug}/seal` | Подтверждённый Seal после valid preview/sort/links; новый `Idempotency-Key` на semantic action |
| `POST /api/v1/reports/{slug}/publish` | Подтверждённый Publish только при `can_publish`; replay использует тот же key/body |
| `POST /api/v1/reports/{slug}/retire` | Подтверждённый Retire current publication при `can_publish` |
| `GET /api/v1/reports?status=published&search=...` | Debounced target picker при первом открытии/поиске во вкладке Links |
| `GET /api/v1/reports/{slug}` | После выбора target получает current param contract; target/mapping всё равно проверяет backend |
| `GET /api/v1/reports/{slug}/acl` | Lazy load вкладки ACL при `can_manage_acl` |
| `GET /api/v1/reports/{slug}/acl/principals` | Debounced active-user picker внутри ACL tab |
| `PUT /api/v1/reports/{slug}/acl` | Подтверждённая полная замена ACL; 409 не меняет локальную source of truth |

S7b2: `/authoring/$slug?tab=acl` без `can_manage_acl` показывает текст
`run.denied`, без формы и без GET ACL/справочника. При первом открытии с правом
вкладка лениво читает ACL; данные и несохранённые правки остаются при смене
вкладки внутри редактора. Неактивная вкладка ACL ничего не добавляет на страницу;
её состояние сохраняется до выхода из редактора.
ACL не входит в Save черновика и имеет отдельное
«Сохранить ACL», доступное только при изменениях. Таблица показывает роли
«Все администраторы», «Все авторы», «Все зрители» либо имя и login пользователя,
шесть прав с русскими заголовками и доступным именем каждой ячейки, удаление.
На узком экране таблица прокручивается внутри собственной области.
Несохранённые правки ACL также включают beforeunload и подтверждение
«Есть несохранённые изменения. Покинуть редактор?». Отмена сохраняет форму;
чистые draft и ACL не требуют подтверждения. Принудительный переход на
forbidden/not-found не требует подтверждения. Dirty draft, Save и Seal
по-прежнему относятся только к черновику.

Имена user_id разрешаются через справочник с limit=100, максимум 10 страниц,
до нахождения всех ids. После успешного поиска отсутствующий пользователь
показывается как «Пользователь #<id> (неактивен или недоступен)» и может быть
удалён. При отказе справочника имя отмечено как незагруженное, показан
`acl.directory_failed` с повтором; отказ GET ACL — `acl.load_failed` с
«Перечитать». Пустой после trim поиск не отправляет запрос и не показывает
список; подсказка `acl.search_hint` связана с полем через aria-describedby.
Непустой поиск debounced (300 мс), limit=20, с cursor и «Показать ещё» по 20;
уже добавленные пользователи и роли не предлагаются повторно.
Если все пользователи загруженных страниц уже в таблице, но есть cursor,
показаны `acl.page_in_table` и «Показать ещё». «Нет пользователей для добавления.»
появляется только при отсутствии cursor и доступных пользователей.
Отказ страницы поиска также имеет сообщение и повтор, не пустое состояние.
Список поиска не имеет внутренней вертикальной прокрутки. После добавления
роли или пользователя фокус получает «Просмотр» новой строки; после удаления —
«Удалить» следующей строки, иначе предыдущей, иначе select «Добавить роль».

AlertDialog перечисляет количество и имена добавленных, удалённых и изменённых
principals (до 10 имён на группу, затем «и ещё N», точное количество в скобках)
и предупреждает о полной замене списка; summary не имеет внутренней прокрутки.
Escape отменяет без PUT;
фокус удерживается внутри, после закрытия возвращается к «Сохранить ACL».
Подтверждение отправляет один PUT с CSRF. Успешный ответ становится новым
исходным ACL, `aria-live` объявляет «ACL сохранён.», GET report обновляет
capabilities, в том числе доступность Publish/Retire. Ошибка этой проверки
имеет отдельный повтор. Статус успеха очищается при первой новой правке
(checkbox, добавление или удаление), подтверждении следующего сохранения,
начале перечитывания ACL и уходе с вкладки; возвращение его не объявляет заново.
При снятом только `can_manage_acl` форма становится denied,
а «ACL сохранён.» остаётся рядом. 403 denied при GET report переводит на `/403`,
как и ответ 200 без `can_edit`, даже если остаются `can_view` и `can_manage_acl`;
ACL очищается, подтверждение выхода не требуется. 404 — на not-found;
другие ошибки предлагают «Повторить проверку прав», сохраняя новый исходный ACL.
Чтения report для ACL и публикации имеют общего владельца состояния:
номер запроса выдаётся при старте, ответ старше уже применённого игнорируется.
Локальный denied также считается новым состоянием; публикация применяет report
до чтения history.
403 denied любого ACL-запроса очищает entries, имена и picker из памяти.
Каждый PUT ACL передаёт `expected_entries` из GET или последнего успешного PUT,
того же исходного списка, по которому считается summary. Перед подтверждением
дополнительный GET ACL не выполняется. 409 с `message_key=acl.changed` показывает
`acl.changed` из §2.2, сохраняя исходный ACL и edits до «Перечитать».
Это также отказ при повторном сохранении после потерянного ответа.
Остальные 409 PUT ACL показывают `acl.last_manager` из §2.2:
должен остаться активный author/admin, совпадающий с управляющей записью
по user_id или роли; viewer и неактивные users не считаются. Отказ
сохраняет исходный ACL и локальные правки; «Перечитать» заменяет их серверным
состоянием только после успешного GET. 400 показывает `request.invalid`,
404 — обычный экран not-found редактора. «Перечитать» доступно только после
отказа сохранения 409/400 либо в блоке ошибки загрузки. Подсказка
`acl.no_manager_hint` появляется только если ни одна запись не отмечена
can_manage_acl, ничего не блокирует и не заменяет серверную проверку.

S7b1: `/authoring/$slug?tab=links` показывает ordered links с trigger label/name,
target title/slug, mapping «параметр ← колонка», label и Add/Edit/Remove.
Без capture — `draft.empty_columns`; при пустом списке — `links.empty`.
Форма предлагает для trigger/mapping только visible columns с sensitivity none.
Target picker получает первую страницу при первом открытии вкладки, поиск
debounced (300 мс), «Показать ещё» использует cursor. Выбор цели читает GET report
и её текущие parameters/hash; mode всегда navigate. Нужен непустой mapping;
required parameter без default требует source. Label — 1..256 characters после
trim; duplicate (trigger, target id, label) отклоняется. Ошибки формы связаны
с полями через aria-describedby и фокусируют первое неверное.

Существующие target ids разрешаются через published catalog: limit 100, до
10 страниц, до нахождения всех ids. Ненайденная цель показывается с id и
`links.unavailable`. При загрузке draft с links и каждом открытии вкладки
проверяются current published target/hash, имена и обязательность parameters,
а source eligibility пересчитывается при каждом изменении Columns/Preview.
Неуспешный сетевой check показывается отдельно от unavailable, с повтором.
Отказ первой страницы каталога показывает `links.catalog_failed` и повтор даже
без связей; picker не объявляет каталог пустым, пока он не загружен.
Ошибка — текст в строке таблицы; tab label содержит «есть ошибки».
«Обновить контракт» повторно читает цель, оставляет mapping для сохранившихся
parameters и открывает форму с новым hash для заполнения недостающих.

Links входят в общий Save/Ctrl+S и optimistic conflict flow. PUT не содержит
link_id; is_link_trigger вычисляется ровно по текущим links, без ручного выбора.
При ошибке Save/Seal не отправляют запись, переходят на Links, фокусируют первую
ошибочную строку и объявляют причину через aria-live. Перед Save и открытием/
подтверждением Seal выполняется актуальный check. PUT 400 для links показывает
invalid_link_source; серверный 400 без field при наличии links также предлагает
проверить источники (API не раскрывает причину body validation).
Seal resource.conflict читает draft и проверяет цели снова: несовместимая link
открывает Links; иначе применяется прежний draft conflict dialog. Отказы
sort/preview/presentation/SQL/permissions сохраняют свои сообщения и focus.
На narrow viewport таблица links имеет собственную горизонтальную прокрутку.
Drill и kind=drill относятся к S8.

После SQL/parameter/column-shape change UI очищает captured preview state,
пока сервер не вернёт новый draft/preview. Preview `truncated` — честное
ограничение preview, не доказательство полного результата. PUT `409 conflict`
показывает `draft.conflict`, а Preview JSON `409 draft_conflict` либо error
trailer `draft_conflict` при HTTP 200 — точный
`run.draft_conflict`; оба блокируют повторную запись до reload/ручного merge.
Editor всегда показывает предупреждение SI-01: author с `can_use` —
privileged data principal.

## 7. Экран 5 — Revision history

Назначение: отдельный audit-oriented список immutable revisions, publication
events, SQL/metadata diff и безопасный rollback в новый draft. Route
`/authoring/$slug/history`; роль `author`/`admin` + `can_edit`.

```text
┌────────────────────────────────────────────────────────────────────────────┐
│ Author / report / History                                  [К редактору]   │
├──────────────────────────┬─────────────────────────────────────────────────┤
│ r7  published  12 Sep    │ Diff r6 → r7                                   │
│ r6  retired    11 Sep    │ ┌─────────────────────────────────────────────┐ │
│ r5              9 Sep    │ │ - old SQL                                  │ │
│ [Показать ещё]           │ │ + new SQL                                  │ │
│                          │ └─────────────────────────────────────────────┘ │
│                          │ parameters / columns / links / settings         │
│                          │                           [Создать draft из r6] │
└──────────────────────────┴─────────────────────────────────────────────────┘
```

Narrow (уже 1024px): revision list становится верхним selector «Ревизия»,
diff — ниже; unified diff имеет horizontal scroll без изменения whitespace.
Компоненты: `Breadcrumb`, `List`/semantic table, `Select`, CodeMirror 6
read-only diff, `Tabs`, `AlertDialog`, `Button`, `Badge`, `Skeleton`, `Alert`.
В editor header на этот экран ведёт ссылка «История»; несохранённые правки
editor спрашивают подтверждение выхода и здесь.

List: страницы по 20, newest first. «Показать ещё» записывает `cursor` в URL и
добавляет страницу к уже показанным; после загрузки focus идёт к первой новой
строке. Ссылка с `cursor` показывает страницу этого cursor и кнопку «С начала
списка», если предыдущих страниц нет в session cache. Badge «Опубликована» —
у current published revision; «Снята с публикации» — у revision, чьё последнее
publication event — retire; остальные строки без badge.

Detail: дата и автор seal, исходная draft version, note, publication events,
selector «Сравнить с» и tabs «SQL», «Параметры», «Колонки», «Связи»,
«Настройки». SQL tab показывает unified diff и полный SQL revision; каждая
metadata tab — таблицу отличий (операция, путь, было, стало) и полное
содержимое revision. Default against — previous revision и в URL не
записывается: ссылка, называющая её явно, читается как default и приводится к
той же форме через replace. У первой revision сравнения нет:
`history.no_previous` и полное содержимое, без error. `revision_id` вне отчёта
— `history.revision_not_found`, такой `against_revision_id` —
`history.against_not_found`; list при этом остаётся. Ids в URL — десятичные
строки до максимума bigint, без округления; неверный search даёт
`route.invalid_search` без вызовов report API.

Focus: revision list → against selector → diff tabs → rollback. Arrow keys,
Home и End перемещают focus по rows; Enter или Space выбирает row и обновляет
typed URL. Rollback: кнопка «Создать черновик из r<n>» сначала читает draft,
затем AlertDialog называет его version и сообщает, что publication не
изменится. Подтверждение отправляет эту version: draft, сохранённый другой
сессией после открытия dialog, не заменяется — `resource.conflict` и
`history.rollback_refused`, следующая попытка читает version заново. Двойная
активация отправляет один POST; Escape и «Отмена» не отправляют ничего и
возвращают focus к кнопке. 403 на rollback при доступном draft (history
требует только `can_edit`, rollback — ещё и `can_use` источника) показывает
`run.denied` и оставляет history; потеря самого отчёта ведёт на Forbidden
page. После success route заменяется на editor, а focus идёт к status line
«Черновик создан из r<n> · Версия N».

| METHOD PATH | Момент вызова |
|---|---|
| `GET /api/v1/reports/{slug}/history` | Loader (первая страница) и «Показать ещё» по cursor, `limit=20` |
| `GET /api/v1/reports/{slug}` | Loader после history: title и `published_revision_id` для badge |
| `GET /api/v1/reports/{slug}/revisions/{revision_id}` | Выбор revision для полного read-only detail |
| `GET /api/v1/reports/{slug}/revisions/{revision_id}/diff` | После выбора revision/against; default against — previous, без query |
| `GET /api/v1/reports/{slug}/draft` | При открытии подтверждения rollback: current optimistic version |
| `POST /api/v1/reports/{slug}/rollback` | Явное подтверждение; создаёт новый draft workspace, не publish |

Empty history — `history.empty`; 403 — отдельная Forbidden page, не пустой
list. Неуспешный запрос — не пустой ответ. Сбой первой страницы в loader даёт
общую route error с «Повторить»; сбой следующей страницы, detail или diff —
своё сообщение (`history.list_failed`, `history.detail_failed`,
`history.diff_failed`) и «Повторить», уже показанные части экрана остаются.
Diff всегда escaped text; ни одна revision не имеет write endpoint.

## 8. Экран 6 — Admin

Назначение: один admin shell с четырьмя route-tabs: Users, Connections, Runs,
Extensions. Retention purge — action на Runs. Route guard проверяет role до
загрузки данных; hidden menu не считается защитой.

```text
┌────────────────────────────────────────────────────────────────────────────┐
│ Admin  [Users] [Connections] [Runs] [Extensions]                          │
├────────────────────────────────────────────────────────────────────────────┤
│ Filters: [search/status/error/...]                         [ + Создать ]   │
│ ┌────────────────────────────────────────────────────────────────────────┐ │
│ │ dense admin table / selected detail drawer                            │ │
│ │ safe fields only; secret/auth shows «configured», never value         │ │
│ └────────────────────────────────────────────────────────────────────────┘ │
│ [Показать ещё]                                      status / trace_id      │
└────────────────────────────────────────────────────────────────────────────┘
```

Narrow: route-tabs становятся scrollable tablist, filters открываются в Sheet,
detail — full-width Sheet. Admin tables сохраняют columns и horizontal scroll.
Компоненты: `Tabs`, `DataTable`/semantic table, `Form`, `Dialog`, `AlertDialog`,
`Sheet`, `Badge`, `Input`, `Select`, `Switch`, `Button`, `Skeleton`, `Alert`,
`Toast`. Secret/password/token inputs очищаются сразу после response и никогда
не попадают в cache, URL или toast.

Focus: route tab → filters → primary action → table → row actions → pagination.
CRUD dialog получает initial focus на первом field; generated reset URL — на
одноразовой read-only control с copy button и предупреждением. `Delete`
никогда не является shortcut; disable/delete/purge требуют explicit dialog.

### 8.1 Users calls

Реализовано в S10 users: `/admin/users`, страницы по 20 записей, фильтры
`role/is_active/search` с явным применением и `cursor` в URL. Следующая
страница и «В начало списка» заменяют текущую выборку; изменение фильтров
сбрасывает cursor. Пустой список и ошибка с повтором показаны отдельно.
Таблица содержит имя/логин, роль, активность, дату смены пароля, неудачные
входы и блокировку; hash, пароль и reset token в ней отсутствуют.
Создание и редактирование открываются в Dialog. Смена роли/деактивация
требует AlertDialog и завершает сессии; изменение своего доступа возвращает
на `/login`. Reset URL показан только до закрытия диалога, получает фокус
и выделение для копирования. На 390 px фильтры находятся в Sheet,
таблица сохраняет горизонтальную прокрутку. Остальные вкладки Admin
из §8, кроме подключений (§8.2) и журнала (§8.3), — последующие части S10.

Проверенные снимки Users: [светлая тема, 1440 px](img/s10-users-1440.png)
и [тёмная тема, 390 px](img/s10-users-390.png).

| METHOD PATH | Момент вызова |
|---|---|
| `GET /api/v1/admin/users` | После role guard при открытии, применении фильтров и смене cursor |
| `POST /api/v1/admin/users` | Подтверждённое создание с write-only temporary password |
| `PATCH /api/v1/admin/users/{user_id}` | Save display name/role/activity; deactivation/role change подтверждается |
| `POST /api/v1/admin/users/{user_id}/reset-link` | Явный one-time reset action; URL показывается только в этом response |

### 8.2 Connections calls

Реализовано в S10 connections: `/admin/connections`, страницы по 20,
поиск по названию и фильтр активности; фильтры, cursor и `connection_id`
сохраняются в URL. Карточка открывается в Sheet и восстанавливается после
reload. Форма создаёт подключение, меняет metadata, SSL, concurrency и восемь
лимитов. Секрет вводится только для создания/замены и очищается после ответа.
Смена активности или секрета требует подтверждения. Новый хост или порт
сохраняется только вместе с секретом (S12-TARGET-06): без «Заменить секрет»
форма открывает поле секрета и показывает `connection.secret_required` до
запроса. Поле `env` принимает только `SQLPLUS_TARGET_PASSWORD_[A-Z0-9_]+` до
128 символов, подсказка под полем называет правило. Проверка соединения
и аудит прав выполняются явно, ошибки и предупреждения о записи видны.
ACL ролей и отдельных пользователей сохраняется полной заменой с подтверждением.
Сохраняется серверная семантика S2c: у ACL нет optimistic locking.
На узком экране таблица прокручивается в своей области, карточка — вертикально.

Проверенные снимки: список [1440 px](img/s10-connections-list-1440.png)
и [390 px](img/s10-connections-list-390.png), карточка
[1440 px](img/s10-connections-1440.png) и [390 px](img/s10-connections-390.png).
Сценарии — `web/tests/admin-connections.spec.ts` и
`web/tests/admin-connections-endpoint.spec.ts` (S12-TARGET-06); результаты и
границы — [s10-connections.md](../s10-connections.md).

| METHOD PATH | Момент вызова |
|---|---|
| `GET /api/v1/admin/connections` | Route loader, filter change и cursor |
| `GET /api/v1/admin/connections/{connection_id}` | Открытие detail drawer |
| `POST /api/v1/admin/connections` | Подтверждённое create; connection test + grant audit выполняет backend до commit |
| `PATCH /api/v1/admin/connections/{connection_id}` | Save metadata/activity или paired credential rotation |
| `POST /api/v1/admin/connections/{connection_id}/test` | Явное «Проверить»; timeout не скрывается как `ok=false` |
| `POST /api/v1/admin/connections/{connection_id}/grant-audit` | Явное обновление audit; write capability — warning, не client reject |
| `GET /api/v1/admin/connections/{connection_id}/acl` | Открытие ACL section detail drawer |
| `PUT /api/v1/admin/connections/{connection_id}/acl` | Подтверждённая full replacement |

### 8.3 Runs и retention calls

Реализовано в S10 runs UI: `/admin/runs`, страницы по 50 с cursor в URL.
Фильтры состояния, класса ошибки, полноты результата, trace ID и интервала
начала хранятся в URL в формате API (UTC). Форма показывает местное время,
граница «до» не входит в период. Неверный trace или время отклоняются
до запроса, неверная ссылка открывает страницу ошибки. Отбор по пользователю,
отчёту и подключению задаётся из карточки запуска и снимается кнопкой
фильтра. Строка показывает вид, начало и длительность, пользователя, отчёт,
подключение, результат и объём. Timeout, queue_timeout, schema_drift
и truncated несут ключи §2.3. Карточка открывается в Sheet и показывает
факты запуска без параметров и SQL. На 390 px фильтры находятся в Sheet,
таблица прокручивается в своей области.

Кнопка «Очистить старые записи» открывает диалог: завершённые запуски или
истёкшие сессии, размер пакета 1..10000, затем явный расчёт без удаления.
Результат показывает число строк в пакете, срок хранения и cutoff UTC.
Фильтры журнала не ограничивают очистку; это указано до расчёта и в отдельном
подтверждении. Изменение параметров сбрасывает расчёт. Во время запроса
элементы управления и закрытие заблокированы. После удаления журнал
обновляется; следующий пакет требует нового расчёта и подтверждения.
Ошибка не повторяет удаление автоматически и требует нового расчёта.

Очистка: снимки [1440 px](img/s10-retention-1440.png) и
[390 px](img/s10-retention-390.png); проверки и границы —
[s10-retention-ui.md](../s10-retention-ui.md).

Проверенные снимки: список [1440 px](img/s10-runs-list-1440.png)
и [390 px](img/s10-runs-list-390.png), карточка
[1440 px](img/s10-runs-1440.png) и [390 px](img/s10-runs-390.png).
Сценарии — `web/tests/admin-runs.spec.ts`; результаты и границы —
[s10-runs-ui.md](../s10-runs-ui.md).

| METHOD PATH | Момент вызова |
|---|---|
| `GET /api/v1/admin/runs` | Route loader и каждое validated filter/cursor change; строки показывают timeout, drift, queue, cancelled, aborted |
| `GET /api/v1/runs/{trace_id}` | Открытие detail выбранного trace; тот же endpoint доступен owner вне Admin |
| `POST /api/v1/admin/retention/purge` | Сначала explicit dry-run, затем отдельное подтверждение real batch; `has_more` требует нового user action |

### 8.4 Extensions calls

Реализован `/admin/extensions`: таблица с фильтром enabled, страницы по 20,
карточка в диалоге с отдельным GET, создание и PATCH изменённых полей.
Токен заменяется через пустое password-поле; очистка токена и удаление
disabled расширения требуют отдельных подтверждений. Новый origin адреса при
сохранённом токене форма до запроса не отправляет: переключает действие на
«Заменить» и показывает `extension.auth_required`. После записи
обновляются список и shell discovery. Проверки и снимки:
[s10-extensions-ui.md](../s10-extensions-ui.md).

| METHOD PATH | Момент вызова |
|---|---|
| `GET /api/v1/admin/extensions` | Route loader, enabled filter и cursor; не используется shell discovery |
| `GET /api/v1/admin/extensions/{extension_id}` | Открытие карточки в диалоге |
| `POST /api/v1/admin/extensions` | Подтверждённое create; bearer token write-only |
| `PATCH /api/v1/admin/extensions/{extension_id}` | Save name/base URL/enabled/auth; `auth=null` только после clear confirmation; другой origin при сохранённом токене — только с новым токеном или очисткой |
| `DELETE /api/v1/admin/extensions/{extension_id}` | Явное delete только disabled row; 409 оставляет row без изменений |

Каждая empty table использует `admin.empty`. Author/viewer direct route получает
403 result page и ни одного admin data request после role guard. Admin response
показывает только `secret_configured`/`auth_configured`, никогда envelope или
environment variable name.

## 9. Экран 7 — «Спросить»

S10 реализует discovery в shell и core-состояние `/ask`: пустой реестр →
application 404; viewer → 403; enabled → сообщение о недоступности вопросов
до подключения X1. Ниже описан полный целевой интерфейс X1, ещё не реализованный.
Проверки текущего состояния: [s10-discovery-ui.md](../s10-discovery-ui.md).

Назначение: отправить вопрос enabled NL extension, показать недоверенный ответ
и предложенный draft, а затем по отдельному подтверждению сохранить draft.
Route `/ask`; роль `author`/`admin`. Loader без enabled `kind=nl` намеренно
рендерит application 404 и navigation item отсутствует.

```text
┌────────────────────────────────────────────────────────────────────────────┐
│ Спросить       [Extension ▾] [Connection ▾] [Новый | Context: report v7] │
├────────────────────────────────────────────────────────────────────────────┤
│ Вопрос                                                                    │
│ ┌────────────────────────────────────────────────────────────────────────┐ │
│ │ Покажи продажи по месяцам и категориям                                │ │
│ └────────────────────────────────────────────────────────────────────────┘ │
│                                                          [ Спросить ]     │
│ Объяснение / warnings                                                      │
│ ┌────────────── Предложенный черновик (не результат SQL) ────────────────┐ │
│ │ title · SQL text · parameter specification table                       │ │
│ └────────────────────────────────────────────────────────────────────────┘ │
│                                           [Сохранить как черновик]         │
└────────────────────────────────────────────────────────────────────────────┘
```

Narrow: selector, context и action идут вертикально; SQL block и parameter
review table прокручиваются внутри viewport. Компоненты: `Textarea`, `Select`,
`Button`, `Alert`, `Badge`, `Table`, CodeMirror 6 read-only SQL, `Dialog`,
`Skeleton`. Ответ и SQL всегда escaped; provider markup не становится DOM.

Focus: connection selector → question; `Ctrl+Enter` отправляет вопрос, Enter в
textarea остаётся newline. После ответа focus идёт к answer heading, затем
warnings, review table и Save. Save dialog требует slug для нового draft с уже
выбранной connection либо подтверждает replacement текущего draft. Conflict
возвращает focus в alert и не повторяет request автоматически.

| METHOD PATH | Момент вызова |
|---|---|
| `GET /api/v1/extensions?kind=nl&limit=100` | Route loader и shell discovery; один enabled item выбирается автоматически, несколько дают selector |
| `GET /api/v1/connections` | Route loader: safe connection selector до ask и destination нового draft |
| `GET /api/v1/reports/{slug}/draft` | Только contextual mode; до ask проверяет доступ и exact current version |
| `POST /api/ext/{kind}/v1/ask` | Явное «Спросить»/Ctrl+Enter; `kind=nl`, body содержит selected name/connection, question и optional slug/version |
| `POST /api/v1/reports` | Save нового suggested draft: создаёт пустой report/draft на той же selected connection |
| `PUT /api/v1/reports/{slug}/draft` | Save suggestion: full replacement с returned/current version; затем route открывает Author editor |

Показанная «таблица» — review `suggested_draft` и его `ParameterSpec[]`, не
строки target database. Ask response не содержит rows и не запускает SQL.
«Сохранить как черновик» также не запускает Preview: для нового report клиент
делает POST create на выбранной до ask connection, затем PUT draft; для
context — PUT с exact version. SQL,
parameters и presentation reset объединяются с server draft contract. Реальные
columns/rows появляются только после отдельного Preview в Author editor.

Disabled direct API call остаётся `503 extension_unavailable` с
`details.reason=disabled`; browser `/ask` при том же состоянии — application
404. Enabled-but-down оставляет экран доступным, показывает
`extension.unreachable`/`extension.timeout`/`extension.connection_context`/
`extension.upstream_error`/`extension.invalid_response`, не прячет Catalog и
не влияет на `/health/ready`.

## 10. 403 и 404 result pages

- Forbidden page: path `/403` через internal router state, `h1` и
  `route.forbidden`, buttons «В каталог» и «Назад». Она не называет hidden
  resource и не повторяет запрос. API `403 csrf` внутри mutation остаётся
  inline session/action error; API `403 denied` у route loader ведёт сюда.
- Not Found page: catch-all path и `route.not_found`, buttons «В каталог» и
  «Назад». Malformed `$slug`/ID, настоящий API 404 и disabled `/ask` используют
  один вид; причина disabled не раскрывается через browser route. На
  неизвестный slug отчёта API отвечает viewer `403 denied`, как на закрытый
  report (`docs/specs/catalog.md`), поэтому viewer видит Forbidden page.
- Обе pages сохраняют global theme и skip-link, ставят focus на `h1`, не
  вызывают resource API после terminal loader result и не считаются отдельными
  product screens.

## 11. Трассируемость acceptance к экранам

Таблица содержит ровно восемь acceptance items и девять interface criteria.
Measurement protocols, reference reports и ADR kill-criteria сюда намеренно не
входят.

| ID | Экран(ы) | Наблюдаемое покрытие |
|---|---|---|
| UX-1 | Author editor, Catalog, Report | Создание/preview/seal/publish через editor; новый slug появляется и рендерится общими catalog/report без frontend edit |
| UX-2 | Catalog, Report | Viewer list/palette скрывает draft/retired; direct URL/run показывает 403, published открывается |
| UX-3 | Author editor, Report | Links задаются в editor; Report отправляет только immutable `link_id`, подмена/чужая target даёт 403 |
| UX-4 | Report | `params/sort/offset/path` полностью восстанавливают Back, breadcrumb и shared URL, depth ≤5 |
| UX-5 | Report | Infinite Row Model получает bounded blocks, не сериализует весь 100k result и честно показывает truncation |
| UX-6 | Report, Admin | Export той же published revision, затем terminal run status/completeness; journal доступен admin |
| UX-7 | Report | Empty, timeout, invalid parameter и denied — четыре разные components/keys |
| UX-8 | Login, Report, Author editor, Admin, «Спросить» | Session/CSRF/role/resource/connection guards остаются backend checks; hidden controls — только дополнение |
| UI-1 | Report, Author editor | AG Grid Community Infinite Row Model в view и bounded Preview, reset/abort/truncated semantics |
| UI-2 | Report | Typed URL-state открывает семантически тот же экран в новой вкладке |
| UI-3 | Все семь экранов | light/dark/system через shadcn tokens; explicit themes доступны на каждом route |
| UI-4 | Catalog, Report, global shell | `Ctrl+K` открывает ACL-filtered report search и keyboard navigation |
| UI-5 | Все семь экранов | Осмысленный focus order; form/grid/navigation доступны без мыши; drill по Enter |
| UI-6 | Report, Admin | Семь честных result states на Report; Admin journal сохраняет их error/completeness classes |
| UI-7 | Report | Первый bounded block измеряется отдельно как client/server p95 по acceptance protocol |
| UI-8 | Все семь экранов | Semantic landmarks/forms, visible focus, accessible grid/chart, WCAG 2.2 A/AA verification |
| UI-9 | Catalog, Report, Author editor | Один `/r/$slug` строится из revision metadata; новый report не создаёт route/component/deploy |

Статус: принято оркестратором по делегированию владельца (делегирование от 2026-09-10)
