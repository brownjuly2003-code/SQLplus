# Перепроверка архитектуры — codex gpt-5.6-sol (effort xhigh), 2026-09-10

Запрос: `archive/REVIEW_sol_prompt.md`. Ответ ниже без правок. Решения по поправкам — в `archive/ARCHITECTURE_v1.md` §0.

---

## Вердикт

Строить SQLplus следует на **SQLPage 0.46.1 + schema `assist`**, но только после сравнительного gate-spike; Metabase оставить возможностью отменить разработку, а не основой архитектуры.  
Причина выбора SQLPage — не лицензия, а соответствие требуемому продукту: Git-версионируемый SQL-first data application с явным графом `report_link`, URL-state и PostgreSQL как control plane.  
Metabase лучше готов как BI, но его drill-down, публикация и связи отчётов остаются объектами в собственной app-db и GUI, а не управляемой SQL-моделью проекта.  
AGPL и отдельная app-db сами по себе — слабые причины отклонения Metabase; бесплатных collection/data permissions может хватить для `author/viewer`.  
Если Metabase spike действительно закрывает полный сценарий, воспроизводимость и права, дальнейшую разработку SQLPage надо остановить. SQLplus тогда остаётся репозиторием deployment, SQL-объектов, acceptance-тестов и runbooks.  
Custom React для пяти пользователей и SQL/Python-владельца сейчас неоправдан.  
Для SQLPage v1 выбрать **тонкую `.sql`-страницу на отчёт**, а не универсальный PL/pgSQL-диспетчер с `SETOF jsonb`.

## Поправки к решению

1. **Отклонять Metabase нужно по несовпадению модели, а не по AGPL или app-db** — `(high)`.  
   Для внутреннего неизменённого deployment AGPL обычно не является техническим препятствием; юридические условия всё равно проверяются отдельно. Существенный недостаток — GUI/app-db как источник истины для карточек, переходов и публикации.

2. **S0 должен проверять и Metabase, и критические предположения о SQLPage** — `(high)`.  
   Сейчас проект выбирает SQLPage, не проверив transaction scope, identity propagation, `dynamic`, bounded export и реальную server pagination. Это более опасные неизвестные, чем возможности Metabase.

3. **Закрепить `v0.46.1` и digest образа, а не плавающий `v0.46.x`** — `(high)`.  
   По снимку GitHub на 2026‑09‑10 актуальный release — `v0.46.1` от 2026‑09‑03.

4. **Для v1 использовать страницу на отчёт** — `(high)`.  
   Это всё ещё SQL-only authoring: автор добавляет функцию, metadata migration и короткую SQLPage-страницу. Зато сохраняются типы, форматирование, статический SQL и предсказуемая пагинация.

5. **Добавить `report_revision` и `report_column`** — `(high)`.  
   Одного поля `revision` недостаточно для воспроизводимости. Generic/data-driven rendering требует метаданных колонок: label, format, visibility, sort key, link trigger, sensitivity. `report` должен ссылаться на immutable published revision.

6. **Не строить собственное управление паролями по умолчанию** — `(high)`.  
   При наличии IdP предпочтителен OIDC. Иначе использовать штатный password-auth SQLPage и его hashing API. Auth и прямой запрет route/export должны появиться до первой исполняемой страницы.

7. **Не принимать `SET LOCAL app.user_id` как установленный контракт** — `(high)`.  
   До теста одной транзакции на запрос RLS нельзя включать в архитектурные гарантии. Тест должен доказать сохранение GUC между statement’ами, отсутствие утечки через pool и очистку после ошибки.

8. **Устранить противоречие “read-only transaction + запись audit”** — `(high)`.  
   Строго read-only запуск не может вставить audit даже через `SECURITY DEFINER`. Нужен либо runtime с узким `EXECUTE` на audit-функцию и не read-only transaction, либо отдельный канал/соединение для аудита. SQLPage с одной БД не даёт второй pool автоматически.

9. **Не считать URL-state полностью бесплатным** — `(high)`.  
   Browser Back работает только если filters, page, sort и drill path действительно находятся в URL. Breadcrumb надо строить. PII и секретные параметры нельзя класть в URL из-за history, proxy и access logs.

10. **Не писать собственный migration runner без необходимости** — `(medium)`.  
    Лучше взять зрелый plain-SQL migrator, например `dbmate`, с advisory-lock/CI-проверкой. Его version table заменит самодельный `schema_version`.

11. **PostgreSQL 17 в Compose не должен быть произвольным выбором** — `(high)`.  
    Версия dev/CI должна совпадать с реальной target database либо входить в явно поддерживаемую матрицу. На дату снимка текущая документация PostgreSQL уже относится к 18.

## Факты SQLPage

Outbound-сеть из текущей среды недоступна. Версия подтверждается датированным GitHub API snapshot в `archive/astra.md`; детали, которые нельзя надёжно вывести из README/доступного материала, намеренно помечены «по памяти, проверить».

| Факт | Статус | Источник / уточнение |
|---|---|---|
| Актуальная версия на 2026‑09‑10 — `v0.46.1` | **Подтверждено** | [GitHub release v0.46.1](https://github.com/sqlpage/SQLPage/releases/tag/v0.46.1), опубликован 2026‑09‑03; датированный snapshot в `archive/astra.md` |
| `$param` передаётся как bind parameter | **Подтверждено** | `README.md`, раздел *How does it work?*: request data передаётся параметрами SQL statement, а не конкатенацией |
| `:param` равнозначен `$param` | **Опровергнуто как общий контракт** | Документированный SQLPage-синтаксис — `$param`. `:param` нельзя считать переносимым SQLPage API без отдельного теста конкретного драйвера |
| Компонент `authentication` умеет проверять password hash | **Подтверждено** | Официальная документация компонента `authentication` и функция hashing SQLPage. Не хранить plaintext и не выбирать алгоритм самостоятельно |
| HTTP Basic и OIDC поддерживаются | **Подтверждено с оговоркой** | Документация `authentication`/configuration. “SSO” здесь означает OIDC; это не утверждение о SAML/LDAP |
| `sqlpage.user_info` существует | **Подтверждено** | Официальный reference SQLPage functions. Доступные поля зависят от auth mode/claims |
| Все statement’ы `.sql`-страницы гарантированно работают в одной PostgreSQL transaction; `SET LOCAL` сохраняется между ними | **Не уверен — проверить обязательно** | Публичное описание execution/streaming недостаточно для принятия RLS-гарантии. Нужен black-box тест `set_config(..., true)` → `current_setting(...)`, включая concurrent pool и error path |
| `sqlpage.run_sql` | **Подтверждено** | SQLPage functions reference: выполнение/включение другого SQL-файла. Путь должен выбираться из allowlist, а не строиться прямо из URL |
| Компонент `dynamic` | **Подтверждено** | Официальная документация компонента `dynamic`: рендерит component data из JSON. Он не является SQL sandbox или security boundary |
| `sqlpage.variables` | **Подтверждено** | SQLPage functions reference: доступ к набору SQLPage/request variables; точную форму результата закрепить contract-тестом |
| `sqlpage.fetch` | **Подтверждено** | SQLPage functions reference: исходящий HTTP fetch. Если не нужен — ограничить egress; иначе появляется SSRF-риск |
| Один SQLPage process/config работает с одной основной БД | **Подтверждено для штатной конфигурации** | `configuration.md`: один `database_url` и один основной pool. `fetch` не превращает это в multi-database runtime; для нескольких БД нужны отдельные instances или backend |
| Размер pool и connection timeout настраиваются | **Подтверждено** | `configuration.md`, параметры database pool/connection timeout. Конкретные имена закрепить по `v0.46.1`, не по `main` |
| Есть SQLPage-настройка, гарантирующая per-report `statement_timeout` | **Не подтверждено** | Надёжный baseline — PostgreSQL `ALTER ROLE ... IN DATABASE ... SET statement_timeout`, плюс `lock_timeout`. Request-specific `SET LOCAL` допустим только после transaction-теста |
| Результаты потоково передаются сервером | **Подтверждено, но недостаточно** | `README.md` описывает streaming результата в UI. Это уменьшает time-to-first-row, но не доказывает bounded browser memory или безопасный миллион строк |
| Компонент `csv` существует и гарантирует bounded-memory export | **Частично подтверждено** | Компонент `csv` есть; гарантию настоящего server-streaming и cancellation для `v0.46.1` надо измерить. Export обязан иметь отдельный timeout/max rows |
| `table` умеет ссылки/markdown в ячейках | **Подтверждено** | Официальная документация компонента `table`. Данные всё равно должны безопасно экранироваться |
| `table` имеет автоматическую server-side pagination | **Опровергнуто** | Пагинацию сервера надо строить SQL-запросом (`LIMIT`, cursor/offset) и URL-state. Клиентская pagination/sort таблицы не ограничивает запрос к PostgreSQL |
| Есть компонент `chart` | **Подтверждено** | Официальная документация `chart` |
| Движок chart — ApexCharts | **По памяти, проверить** | Исторически SQLPage chart использовал ApexCharts; перед фиксацией архитектуры проверить frontend dependency именно tag `v0.46.1` |
| `form` поддерживает typed HTML-like inputs, `required`, начальное значение | **Подтверждено** | Документация `form`: text/number/date/select/checkbox/textarea и другие типы; default обычно задаётся значением поля (`value`), а не произвольным `default` |
| Изменение `.sql` видно без rebuild/restart | **Подтверждено** | Execution model README: SQL-файл читается runtime. Изменение server config, custom assets или executable может потребовать restart |
| Есть Docker image и standalone executable | **Подтверждено** | README/Release assets/Dockerfile; SQLPage — Rust executable |
| Конкретный малый размер и достаточная производительность гарантированы | **Не подтверждено** | Размер зависит от platform/image/tag, а официальное позиционирование не заменяет benchmark. Проверять cold start, 5 concurrent users, тяжёлый запрос и export |

## Дизайн generic-страницы

Для v1 рекомендую **тонкую SQLPage-страницу на каждый отчёт**:

- каталог, ACL, publication status и граф переходов остаются metadata-driven;
- route хранится в published revision и выбирается только из allowlist;
- страница вызывает конкретную typed function с bind-параметрами;
- она явно задаёт колонки, формат, разрешённую сортировку, pagination и ссылки;
- общий shell/auth guard можно вынести в проверяемый shared SQL-фрагмент.

Это не frontend-разработка: автор по-прежнему работает только с SQL, metadata migration и Git. Три эталонных отчёта покажут фактический объём дублирования.

`RETURNS SETOF jsonb` + `dynamic` сейчас преждевременны из-за следующих проблем:

- `jsonb` сохраняет JSON scalar, но теряет PostgreSQL type/OID, domain/enum, precision/scale и надёжный порядок колонок;
- формат дат, timezone, money, NULL, sensitivity и links потребует `report_column`;
- произвольный `ORDER BY` нельзя bind’ить: identifiers/expressions должны выбираться по allowlist;
- универсальный keyset cursor невозможен без report-specific sort contract;
- `EXECUTE` должен получать function identity только из published revision и использовать schema-qualified/quoted identifiers;
- `SECURITY DEFINER` требует фиксированного `search_path`, минимального owner и `REVOKE EXECUTE ... FROM PUBLIC`;
- `dynamic` рендерит JSON, но не проверяет ACL и не делает SQL безопасным;
- преобразование строк в JSON и component envelope может уничтожить преимущество streaming;
- ошибка metadata/schema проявится только runtime.

Возвращаться к generic dispatcher стоит после нескольких одинаковых отчётов и измеренного дублирования. Тогда лучше стандартизировать один handler contract — например, immutable revision и фиксированный JSON-envelope `columns/rows/page/truncated`, — а не динамически вызывать функции с произвольными сигнатурами.

## Исправленные слайсы и граф

1. **S0 — Acceptance contract.** Зафиксировать обязательный drill-flow, identity/RLS, публикацию, URL-state, 100k dataset, export и kill criteria.  
   Проверка: каждый критерий имеет однозначный observable pass/fail.

2. **S1 — Comparative gate + ADR.** На одном dataset проверить Metabase OSS и SQLPage; для SQLPage отдельно проверить bind, transaction/GUC, auth identity, direct-route ACL, pagination, `dynamic` и CSV.  
   Проверка: ADR содержит evidence matrix и одно решение. Time-box: 1–2 дня.

3. **S2 — Reproducible foundation.** Закрепить SQLPage image digest, совместимую версию PostgreSQL, зрелый migrator, demo data, owner/migrator/runtime roles и schema `assist`.  
   Проверка: чистая БД разворачивается повторно без ручного DDL.

4. **S3 — Identity and authorization vertical slice.** OIDC либо штатный password auth; каталог, report route и export используют одну проверку ACL. Провести GUC/RLS concurrency-тест либо явно исключить RLS из v1.  
   Проверка: отрицательные тесты запрещают прямые URL и подмену identity.

5. **S4 — Report/revision contract.** Создать `report`, immutable `report_revision`, `report_parameter`, `report_column`, `report_link`, `report_acl`, execution policy и audit contract.  
   Проверка: draft нельзя запустить viewer’у; published revision воспроизводима из Git.

6. **S5 — Первый end-to-end отчёт.** Каталог → форма → typed function → bounded table (`max_rows + 1`) → `truncated` → audit. Использовать страницу на отчёт.  
   Проверка: success, invalid parameter, denied access, empty result и timeout различимы.

7. **S6 — Drill graph.** Добавить ещё два отчёта, mapping полей, NULL semantics, deep links, page/sort state и breadcrumb.  
   Проверка: трёхуровневый сценарий и Browser Back восстанавливают URL-state.

8. **S7 — Execution and scale.** Server pagination, allowlisted sort, role-level timeouts, pool budget, cancellation behaviour и тест 100k строк.  
   Проверка: полный dataset не передаётся браузеру, timeout не выглядит как пустой результат.

9. **S8 — Chart and export.** Добавить chart и bounded CSV с той же identity, published revision и ACL, но отдельной export policy.  
   Проверка: прямой export URL не обходит ACL/лимиты.

10. **S9 — Release hardening.** Clean-DB CI, smoke/E2E, authoring guide, backup/restore, upgrade rehearsal, secret/TLS/threat checklist.  
    Проверка: восстановленный экземпляр проходит тот же acceptance flow.

Граф:

```text
S0 → S1
S1(SQLPage GO) → S2
S2 → S3
S2 → S4
S3 → S5
S4 → S5
S5 → S6
S5 → S7
S6 → S8
S7 → S8
S6 → S9
S7 → S9
S8 → S9
```

Если в S1 принят Metabase: `S1 → M1`, где `M1` — воспроизводимый deployment, PostgreSQL report objects, permissions, backup/restore app-db и acceptance tests; ветка `S2–S9` не запускается.

## Риски

1. **RLS опирается на недоказанную transaction semantics.**  
   Митигация: concurrent black-box gate; при провале — отказ от per-user RLS в v1 или отдельный backend.

2. **Обход ACL через прямой report/export route.**  
   Митигация: единый DB guard, минимальный runtime role, negative route tests и отсутствие произвольного target в URL.

3. **Большой запрос исчерпывает pool/память, несмотря на “streaming”.**  
   Митигация: `statement_timeout` на роли, `LIMIT + 1`, server paging, capped export и нагрузочный тест.

4. **Metadata и реальные колонки расходятся.**  
   Митигация: immutable revisions, `report_column`, CI-smoke каждого published report и explicit publish step.

5. **SQLPage постепенно превращается в самодельную BI-платформу.**  
   Митигация: v1 с тонкими страницами, фиксированный scope; custom generic runtime/React только после документированного повторяющегося gap.

## Альтернативы

**Нет.** На сентябрь 2026 среди рассмотренных self-host MIT/Apache-проектов нет решения, которое одновременно было бы существенно лучше SQLPage именно для live PostgreSQL, SQL-only authoring, metadata-driven каталога и произвольного drill graph. Более зрелые BI-продукты лучше как BI, а analytics-as-code, semantic-layer и low-code решения меняют требуемую модель либо требуют больше инфраструктуры и несут не меньший объём адаптации.


---

# Проход 2 — сверка переписанных документов (2026-09-10)

Запрос: проверить применение поправок, противоречия ARCHITECTURE↔plan, граф/DoD, неподтверждённые факты. Все 15 дефектов исправлены — см. `archive/ARCHITECTURE_v1.md` §0 и журнал `plan.md`.

## Дефекты

1. [high] `archive/ARCHITECTURE_v1.md` §0, §7, §9; `plan.md` S1 — поправка про неподтверждённый `:param` искажена в утверждение «`$` для GET, `:` для POST»; ревью подтверждает только `$param` — до результата S1 использовать `$param`, а `:param` оставить исключительно проверяемой гипотезой.

2. [high] `docs/ARCHITECTURE.md` §4; `plan.md` S4 — ревизии объявлены immutable, но публикация меняет прежнюю ревизию на `retired`; кроме того, императивный `publish.py` изменяет состояние БД вне миграций, поэтому опубликованное состояние не воспроизводится одним `git_ref` — выводить retired из текущего указателя либо ввести append-only publication event и версионировать публикацию в Git.

3. [medium] `docs/ARCHITECTURE.md` §4–5; `plan.md` S4, S7 — `report_column.sortable` не задаёт стабильный sort contract: отсутствуют default order, NULL ordering и уникальный tie-breaker, поэтому `OFFSET`-страницы могут быть недетерминированными — добавить report-specific sort key и обязательный стабильный tie-breaker.

4. [high] `docs/ARCHITECTURE.md` §4, §7; `plan.md` S2–S3 — `app_user` заявлен только для варианта без OIDC, хотя OIDC-маппинг, `owner_id`, `created_by`, ACL и guard зависят от него; дополнительно выдан `EXECUTE` на нигде не определённую `assist.login()` — сделать таблицу principal общей для обоих auth-режимов и определить login-функцию либо убрать её из контракта.

5. [high] `docs/ARCHITECTURE.md` §7, §10; `plan.md` S1, S3 — архитектура относит per-user RLS только к v2, а план разрешает включить его в v1 после успешного S1 — выбрать один контракт: условный RLS в v1 либо безусловное исключение из v1.

6. [high] `docs/ARCHITECTURE.md` §4, §7–8; `plan.md` S6 — требование хранить все фильтры и полный parent URL в URL противоречит запрету PII в URL; `sensitivity` есть только у колонок, но не у параметров — добавить классификацию `report_parameter` и server-side/opaque state для чувствительных значений, исключив их из `from` и breadcrumb.

7. [medium] `archive/ARCHITECTURE_v1.md` §0, §3; `plan.md` S2 — дефолт PostgreSQL 18 снова является произвольным выбором при неизвестной целевой версии, а плавающий `postgres:18` не даёт воспроизводимого foundation — требовать явную target-версию либо матрицу и закреплять patch/image digest.

8. [high] `plan.md` граф, S3–S4 — S3 должен тестировать реальный `r/<slug>.sql` и draft, которых ещё нет, а S4 проверяет viewer-доступ, хотя не зависит от S3; объявленные параллельные ветки самостоятельно не закрываются — перенести интеграционные проверки в S5 либо добавить тестовый route и развести DB-level DoD без циклической зависимости.

9. [medium] `plan.md` S2 — DoD «`make reset && make migrate` дважды → второй раз no-op» логически невозможен: повторный reset снова удалит состояние — выполнить `reset`, первый `migrate`, затем второй `migrate` без reset; повторное чистое развёртывание проверять отдельно.

10. [high] `plan.md` S5; `docs/ARCHITECTURE.md` §9 — предполагается, что SQLPage преобразует ошибку cast в HTTP 400, различит `query_canceled` и после ошибочного statement запишет `error_class`; эти возможности не включены в gate, а при прерывании страницы audit может не выполниться — добавить black-box gate для error mapping и failed-run audit либо изменить механизм валидации/аудита.

11. [medium] `docs/reviews/REVIEW_sol.md` §«Факты SQLPage»/§«Исправленные слайсы»; `plan.md` S1, S7 — требуемая проверка cancellation потеряна; S7 также фиксирует TTFB и память без порогов pass/fail — добавить client-disconnect/CSV cancellation test и численные бюджеты памяти, TTFB и восстановления пула.

12. [high] `docs/ARCHITECTURE.md` §4, §8; `plan.md` S2, S8 — S8 использует отдельные `export_max_rows` и export timeout, которых нет ни в модели `report_revision`, ни в миграции S2 — добавить поля/таблицу export policy до S8 либо определить проверяемую глобальную политику.

13. [medium] `docs/ARCHITECTURE.md` §4; `plan.md` S2 — план требует DB-триггер для allowlist `route`, включая существование файла в `sqlpage/r/`; PostgreSQL в отдельном контейнере штатно не видит файловую систему SQLPage — триггером проверять только формат/DB-allowlist, а существование файла проверять в CI и при деплое.

14. [medium] `docs/ARCHITECTURE.md` §4–6; `plan.md` S5 — `allowed_values_sql` хранит исполняемый SQL в metadata, но механизм его безопасного выполнения отсутствует и противоречит статическим страницам без generic `EXECUTE` — заменить его allowlisted view/function identity либо явно кодировать запрос вариантов в странице отчёта.

15. [medium] `plan.md` M1 — альтернативная ветка Metabase не имеет DoD, поэтому после `Metabase GO` её нельзя наблюдаемо закрыть — определить pass/fail для чистого deployment, permissions, backup/restore и полного `ACCEPTANCE.md`.

# Проход 3 — ревью v2 (2026-09-10, gpt-5.6-sol xhigh; промпт `archive/REVIEW_sol_prompt3.md`)

## Вердикт

`S1` начинать нельзя: execution contract, immutable revision aggregate, ACL подключений и state machine аудита ещё не замкнуты.  
`S0` допустим только после разделения: сейчас он смешивает acceptance, исследовательские пробы, установку среды и создание репозиторного кода.  
Главные блокеры — недоказуемый универсальный sort contract, мягкий `byte_cap`, непроверенная HTTP-cancellation и несовместимость draft-редактирования с immutable revisions.  
NL_SQL_new формально опционален, но граф делает его обязательным для релиза — это противоречит решению владельца.  
R1 поставлен после создания OpenAPI, миграции и пробного кода, хотя объявлен gate до первой строки product code.  
Нужна редакция архитектуры и плана v3; затем можно запускать сокращённый S0 и contract-first S1.

## Дефекты

1. **[high] `docs/ARCHITECTURE.md` §3, §6; `plan.md` S4/S7 —** `report_revision` запрещено обновлять сразу после `INSERT`, но после preview автор должен менять находящиеся в ней `key_columns`, `default_sort`, `visualization`, `chart_config`; дочерние `report_parameter`, `report_column` и `report_link` при этом вообще не защищены от правок после публикации. — Ввести изменяемый draft/workspace и атомарную операцию seal, создающую полностью immutable aggregate; запретить изменения и удаления всех дочерних строк sealed-ревизии.

2. **[high] `docs/ARCHITECTURE.md` §3, §6–7 —** `report_acl` содержит только `can_view`/`can_export`, хотя заявлены делегированные права редактирования и публикации. Нет ACL подключений: любой `author` потенциально может выбрать любое подключение и исследовать все данные его роли. — Добавить явные `can_edit`, `can_publish`, `can_manage_acl` и `connection_acl`; разделить права preview, publish и использование подключения.

3. **[high] `docs/ARCHITECTURE.md` §3, §5 —** `report_link` ссылается на `target_report_id`, а mapping зависит от параметров конкретной target-ревизии. Републикация target может молча сломать или изменить уже опубликованный drill источника. — Ссылаться на `target_revision_id` либо ввести версионированный совместимый parameter contract и блокировать несовместимую публикацию.

4. **[high] `docs/ARCHITECTURE.md` §0.8, §3, §11 —** утверждение «тенант появится без смены модели» неверно: `connection_id` не является `tenant_id`; его нет у `app_user`, `session`, `extension`, tenant membership и глобальных уникальностей. Один пользователь также может работать с несколькими подключениями. — Либо убрать обещание, либо сейчас определить `tenant`, membership и tenant-scoped ключи/ACL, не реализуя саму мульти-тенантность.

5. **[high] `docs/ARCHITECTURE.md` §3–4; `plan.md` S3/S11 —** у `run` нет состояния жизненного цикла: reaper пишет `aborted`, которого нет в `completeness`; ошибки и отмена не представлены однозначно; `kind=ext` используется планом, но отсутствует в модели. Возможна гонка reaper с нормальным завершением. — Разделить `status` (`queued/running/succeeded/failed/cancelled/aborted`) и `completeness`, хранить `deadline_at`, делать условное terminal-update и определить fail-closed поведение при недоступности `assist`.

6. **[high] `docs/ARCHITECTURE.md` §4, §12; `plan.md` S1/S3 —** `pglast` не разбирает нестандартные `:name` как PostgreSQL SQL. Не описано лексически безопасное преобразование, различающее placeholder, `::cast`, строки, комментарии и dollar-quoted text. Проверка только верхнего `SelectStmt` также может пропустить data-modifying CTE. — До парсинга определить tokenizer-based bind rewrite; рекурсивно валидировать AST. В S1 добавить placeholders, casts, dollar quoting и DML в CTE.

7. **[high] `docs/ARCHITECTURE.md` §3–4 —** внешняя `ORDER BY`-обёртка не универсальна для произвольного SELECT: возможны дублирующиеся/безымянные output columns; `key_columns` нельзя доказать уникальными для всех параметров; NULL ordering не задан. Между OFFSET-запросами меняется snapshot, поэтому заявленная детерминированность не гарантируется. — Требовать уникальные явные aliases и формальный total-order contract с direction/NULL semantics; проверять его при публикации и честно документировать ограничения OFFSET на изменяемых данных.

8. **[high] `docs/ARCHITECTURE.md` §4, §7; `plan.md` S3/S9 —** `byte_cap` считается только после получения значения и поэтому не ограничивает память на одну огромную `text`/`bytea`-ячейку. JSON-ответ также может материализовать всю страницу; «серверный курсор» сам по себе этого не исправляет. — Определить байты как сериализованные UTF-8 bytes, выполнять инкрементальную сериализацию малыми batch и назвать cap мягким для одной ячейки; добавить per-cell предел либо изоляцию worker/process.

9. **[high] `docs/ARCHITECTURE.md` §4, §12; `plan.md` S1/S3 —** проба S1 на уровне psycopg не доказывает отмену при разрыве HTTP-клиента: синхронно занятый handler может не заметить disconnect. Реальная проверка отложена до реализации S3. — В S1 сделать минимальный ASGI-over-socket spike с настоящим disconnect, отдельным cancellation watcher и проверкой очистки/возврата соединения в pool.

10. **[high] `docs/ARCHITECTURE.md` §7; `plan.md` S2 —** утверждение, что `READ ONLY` блокирует запись «даже через волатильные функции», слишком сильное: это не sandbox всех side effects, а target role по умолчанию может иметь `EXECUTE` на пользовательские функции. `SHOW transaction_read_only` и провал `CREATE TEMP TABLE` не доказывают безопасные привилегии и могут отклонить допустимую SELECT-role. — Считать автора эквивалентом всех `SELECT` и `EXECUTE` возможностей роли, минимизировать grants включая функции/TEMP и всегда открывать `BEGIN READ ONLY`; заменить ложный capability-test аудитом grants и реальными negative cases.

11. **[high] `docs/ARCHITECTURE.md` §7 —** фраза «автор видит то же, что роль подключения» недостаточна: автор может конструировать произвольные joins, inference-запросы, тяжёлые вычисления и вызывать доступные функции. Разделение только по подключениям также слишком грубое. — Явно принять автора как привилегированного data principal, выделять отдельные роли/подключения по зонам данных и отделить право preview от publish.

12. **[medium] `docs/ARCHITECTURE.md` §3, §7; `plan.md` S2 —** модель сессий не поддерживает заявленные lockout/revocation: нет failed-attempt state, `locked_until`, idle expiry, `revoked_at`, ротации после login или инвалидирования при смене пароля/роли. Механика CSRF-токена также не определена. — Зафиксировать session/auth state machine и наблюдаемые тесты fixation, logout-all, deactivate-user, password-change и CSRF binding.

13. **[high] `docs/ARCHITECTURE.md` §3, §7 —** `secret_ref` одновременно означает ciphertext и ссылку на secret store, но discriminator, AEAD metadata и key version отсутствуют. §3 запрещает возвращать секрет, а §7 разрешает отдавать `secret_ref`; ротация и восстановление backup без ключа не определены. — Разделить provider/reference и encrypted payload, использовать versioned AEAD envelope, сделать поле полностью write-only и проверить backup/restore вместе с key recovery.

14. **[high] `docs/ARCHITECTURE.md` §3, §7; `plan.md` S9 —** sensitivity применяется только к CSV: viewer продолжает видеть raw `pii`/`secret` в гриде. Не определены masking rules, роли, тип результата и момент измерения `byte_cap`. — Ввести единую column disclosure policy для view/drill/export; маскировать до сериализации и проверять одинаковыми negative tests.

15. **[high] `plan.md` S0/S1, R1 —** R1 объявлен freeze «до первой строки кода продукта», но до него уже создаются `api/openapi.yaml`, `api/migrations/0001`, SQL-скрипты и executable probes. Ревью в конце S1 уже не является design gate. — Разделить S1 на документы контрактов → R1/утверждение → независимые spikes → второй короткий evidence gate → только затем migration/OpenAPI implementation.

16. **[high] `plan.md` граф, S5/S8/S10/S11 —** S5 использует каталог, но не зависит от S4; S8 встраивает редактор связей, но не зависит от S7; `/admin/extensions` и extension CRUD дублируются в S10 и S11, причём S11 не зависит от S10. — Исправить рёбра и назначить одному слайсу ownership каждого endpoint/UI.

17. **[high] `docs/ARCHITECTURE.md` §0.9, §9; `plan.md` граф/S11–S14 —** опциональный NL_SQL_new превращён в обязательный release gate: `S11 → S12 → S14`. Это молча сужает решение владельца «не ядро и не зависимость». — Вынести S11 в независимый optional track; ядру оставить только заранее утверждённые extension schema/route и тест отсутствующего сервиса.

18. **[medium] `plan.md` S1/S2/S12 —** threat model появляется после реализации auth, CSRF, secret storage, executor и export. Значит критические security-контракты будут выбраны до анализа угроз. — Перенести минимальный threat model и security invariants в S1; S12 оставить финальным adversarial audit, а negative tests добавлять в каждом слайсе.

19. **[medium] `plan.md` размеры и правило «один слайс = один коммит» —** S1, S2, S4, S6, S7 и S14 объединяют несколько самостоятельных подсистем; оценки M/L и суммарные 30–40 дней оптимистичны, а огромные коммиты ухудшат review/revert. — Разбить их на contract/schema/runtime/UI/verification increments; после spikes пересчитать диапазон, ориентировочно не менее 45–70 рабочих дней для одного владельца.

20. **[medium] `plan.md` S9/S13/S14 —** часть DoD не воспроизводима: UI не обязательно узнает итоговую truncation обычной streaming-загрузки; рост памяти «≤100 МБ» не имеет baseline/protocol; performance thresholds не фиксируют hardware, warm-up и percentile; «установка ≤30 минут» не задаёт prerequisites. — Определить status endpoint/metadata для export и единый benchmark/install protocol с исходным состоянием, метриками и допустимой вариативностью.

## Несогласие с ADR-001

- Матрица смешивает «есть сейчас» с «можем написать»: Custom получает `5` за ещё не реализованные C1–C6, тогда как готовые продукты оцениваются по фактическому состоянию. Нужны две оси: strategic fit и доказанная capability/стоимость реализации.

- C1 частично входит в C2 и учитывается дважды. При этом отсутствуют отдельные критерии security, operability и recovery. C6 для опционального NL имеет завышенный вес `3`; C3 как обязательное авторство, напротив, логичнее сделать весом `5`.

- До spikes оценки Custom следует снизить: C2 `5→2`, C5 `5→2`, C6 `5→3`, C7 `3→1–2`, C8 `2→1`. План сам оценивает первую версию в 30–40 рабочих дней, а не просто «недели».

- K1 — не технический knockout, а принятое продуктовое ограничение владельца. Возможность модификации/брендинга Metabase и последствия AGPL требуют отдельной юридической проверки; формулировка «не может быть нашим продуктом» чрезмерна.

- Стек противоречив: `ARCHITECTURE` фиксирует Python 3.13, ADR оставляет выбор 3.13/3.14. Для Python 3.14, TypeScript 7 и Vite 8 нужно проверить stable-статус, wheels и совместимость всего toolchain; отсутствие warning недостаточно. Апгрейд Node 24→26 в S14 создаёт ненужную смену baseline перед RC.

- AG Grid Community Infinite Row Model подходит для block datasource, но это не Enterprise Server-Side Row Model. До freeze нужно проверить unknown row count, reset при sort, stale-request cancellation, cache и truncated semantics, а не ждать S6.

- «psycopg LGPL допустим из-за динамической линковки» — юридически недостаточный вывод, проверить условия распространения выбранного extra/package. Аналогично Northwind под Ms-PL остаётся распространяемым test asset, если попадает в репозиторий или CI artifact: нужны pin, license notice и проверка происхождения данных.

## Упущено

- Schema drift целевых БД: fingerprint зависимостей отчёта, периодическая проверка и поведение при удалении/смене типа колонок.
- Конкурентное авторство: optimistic locking, publish race, параллельные drafts и идемпотентность POST/publish.
- Backpressure и fairness: очередь перед pool, общий deadline, лимиты на пользователя/подключение и защита одной цели от starvation.
- Retention/privacy для `run`, session, IP, user-agent и логов; purge, legal hold и доступ к аудиту.
- Bootstrap/recovery: создание первого admin, забытый пароль, компрометация ключа и аварийное отключение всех сессий.
- CSV injection, encoding/BOM, locale, timezone и точное представление `numeric`, timestamps, arrays и `bytea`.
- Graceful shutdown/deploy draining: что происходит с активными запросами, курсорами и экспортами при рестарте.
- SLO и incident operations: readiness, alerts, dashboards, runbooks и проверяемые RPO/RTO.


## Разбор прохода 3 и решения (v3, 2026-09-10)

Все 20 дефектов приняты; отклонённых нет. Где sol предлагал альтернативы, выбранный вариант указан.

| № | Решение | Где |
|---|---|---|
| 1 | Изменяемый `report_draft` + дети, атомарный `seal` → immutable aggregate (`report_revision` + `revision_*`), триггеры на всех дочерних | ARCHITECTURE §3.2; plan S2a, S4a, S4b |
| 2 | `report_acl`: `can_view`, `can_view_pii`, `can_export`, `can_edit`, `can_publish`, `can_manage_acl`; `connection_acl.can_use`; preview ≠ publish | §3.1; plan S2c, S4b |
| 3 | Выбран вариант «версионированный контракт»: `param_contract_hash` у ревизии, `target_param_contract_hash` у связи, блокировка несовместимой публикации цели | §3.2, §5; plan S4b, S8 |
| 4 | Выбран вариант «убрать обещание»: тенант в v2 — изменение модели, перечислено что именно | §0.8, §11 |
| 5 | `run.status` (`running/succeeded/failed/cancelled/aborted`) отдельно от `completeness`; `deadline_at`; условный terminal-update; `kind=ext`; fail-closed при недоступном `assist`. `queued` не введён: очередь живёт в процессе до создания `run` | §3.3; plan S3b |
| 6 | Токенизатор `:name` до парсинга; рекурсивная AST-валидация; корпус ≥ 40 кейсов в S1b → тесты S3a | §4.1, §12; plan S1b, S3a |
| 7 | Уникальные явные алиасы (проверка по описанию курсора), `sort_contract` с direction/nulls и обязательным tie-breaker, эвристика уникальности на preview как предупреждение, ограничение OFFSET задокументировано | §4.3 |
| 8 | `byte_cap` по сериализованным UTF-8 байтам инкрементально, `cell_cap` 64 KB с маркером, потоковая сериализация; изоляция worker не выбрана (проба памяти в S1b и тест в S3b) | §4.2 шаг 5; plan S1b, S3b |
| 9 | ASGI-over-socket spike с реальным разрывом, отдельный cancellation watcher, проверка возврата соединения | §12; plan S1b |
| 10 | Утверждение о `READ ONLY` смягчено; минимальные grants включая `REVOKE EXECUTE`/`TEMP`; capability-тест заменён grant audit с предупреждением | §7; plan S0b, S2c |
| 11 | Автор — privileged data principal; подключение = зона данных; `connection_acl` | §7 |
| 12 | Session state machine: lockout, idle/absolute expiry, `revoked_at`, ротация, инвалидация при смене пароля/роли, CSRF привязан к сессии; тесты перечислены | §3.1, §7; plan S2b |
| 13 | `secret_provider` + `secret_payload` (versioned AEAD envelope), write-only, `secrets rotate`, репетиция восстановления ключа | §3.1, §7; plan S2c, S14a |
| 14 | Единая disclosure policy для view/drill/export/preview, маскирование в обёртке SELECT до сериализации, `byte_cap` после маскирования | §7, §4.2 |
| 15 | S1 разделён: S1a контракты (только документы) → R1 → S1b пробы в `spikes/` → S1c evidence gate (R1b) → S2a первый код | plan фаза 0 |
| 16 | Рёбра: S5b ← S4a; S8 ← S7b (редактор связей); владелец `/admin/extensions` и CRUD `extension` — S10 | plan граф |
| 17 | NL — трек X1 вне графа релиза; в ядре только схема, маршрут, скрытая вкладка и тест отсутствующего сервиса (S10) | §9; plan X1, S10 |
| 18 | `docs/SECURITY.md` v0 с threat model и инвариантами — в S1a; негативные тесты в каждом слайсе; S12 — финальный adversarial audit | §7; plan S1a, S12 |
| 19 | 16 слайсов → 27 + X1; оценка 45–70 дней с пересчётом после S1c | plan |
| 20 | `GET /runs/{trace_id}` для итоговой completeness экспорта; протоколы измерений и установки (железо, warm-up, p95, baseline, prerequisites) в `ACCEPTANCE.md` | §10; plan S0a, S9, S13, S14a |

Несогласие с ADR-001 — принято целиком: две оси (Custom по оси B = 89 против Metabase 120, честно), C3 → 5, C6 → 2, K1/K2 как ограничения владельца, Python зафиксирован 3.13, Node 24 без апгрейда, AG Grid Infinite Row Model и TS 7/Vite 8 — пробы S1b, LGPL и Ms-PL — юридические пометки и Northwind вне репо. Не принято одно: отдельные критерии security/operability в матрице — они не различают кандидатов и проверяются планом (обоснование в ADR).

Упущения (8) — все добавлены: schema drift (`schema_fingerprint`, `error_class=schema_drift`), конкурентное авторство (`version`, `idempotency_key`), backpressure (очередь, `queue_timeout_ms`, лимиты на пользователя, fairness-тест S13), retention (`retention_policy`, purge), bootstrap/recovery (CLI), CSV-правила (§10), graceful shutdown (§10, S14a), SLO/runbooks/RPO-RTO (§10, S14b).
