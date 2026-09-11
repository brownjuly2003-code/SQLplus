# Веб-интерфейс аналитических отчетов для PostgreSQL

## Краткий вывод

**Рекомендация:** не начинать с собственной BI-платформы и не делать автоматическое создание отдельной базы `Assist` обязательной частью первой версии.

Для команды из пяти аналитиков сначала следует проверить **Metabase OSS** как готовый интерфейс: два SQL-автора создают сохраненные параметризованные SQL-вопросы, а три остальных сотрудника работают с дашбордами, фильтрами и явно настроенными переходами в детальные вопросы.

Это не обещание, что Metabase полностью реализует исходную модель «отчет — граф связанных суботчетов».
У него есть важное ограничение: result-based drill-through доступен и для native SQL, но автоматическое переписывание запроса при детализации — только для вопросов Query Builder; для SQL-отчетов переход в другой параметризованный SQL-вопрос настраивается как custom destination ([официальная документация](https://www.metabase.com/docs/latest/questions/visualizations/drill-through), [click behavior](https://www.metabase.com/docs/latest/dashboards/interactive)).

Если такой переход и стандартная компоновка дашборда достаточны, собственная разработка экономически не обоснована.

Если нужен именно управляемый метаданными интерфейс с несколькими синхронными панелями, произвольной цепочкой детализации, сохранением контекста и специальными действиями над строкой, второй кандидат для PoC — **SQLPage**.
Он ближе всего к подходу «интерфейс задается SQL»: URL `.sql` выполняется с параметрами запроса, а строки превращаются в компоненты; в репозитории есть примеры интерактивной фильтрации и master-detail ([README, строки архитектуры и примеров](https://github.com/sqlpage/SQLPage#how-does-it-work)).

**Appsmith** стоит проверять третьим, только если бизнесу нужен визуальный low-code конструктор приложений.
Он умеет безопасные prepared statements по умолчанию, событие выбора строки и server-side pagination, но пользовательский отчет придется собирать как приложение, а не просто зарегистрировать как SQL ([PostgreSQL](https://docs.appsmith.com/connect-data/reference/querying-postgres), [Table](https://docs.appsmith.com/reference/widgets/table)).

Собственный frontend оправдан только после PoC, который документированно провалил обязательные сценарии.
Тогда практичный базовый набор — **React + TypeScript + Vite, AG Grid Community, shadcn/ui, Apache ECharts**; детали выбора приведены ниже.

## Что именно требуется системе

Исходная идея содержит два разных продукта, которые важно не смешивать:

1. BI-каталог: SQL-авторы публикуют отчеты, остальные пользователи запускают их с параметрами.
2. Data application: клик по строке или точке открывает конкретный дочерний запрос, передает контекст и может менять несколько панелей.

Для этой команды минимальные приемочные требования таковы:

- SQL-автор сохраняет SQL и типизированные параметры без изменения frontend-кода.
- Пользователь без SQL видит только опубликованные отчеты и понятные фильтры.
- Строка или точка основного отчета передает выбранные значения в заранее определенный дочерний отчет.
- Назад возвращает прежние фильтры, страницу таблицы и контекст детализации.
- Права проверяются базой и backend, а не только скрытием элементов в браузере.
- Большой результат не загружается целиком: есть лимит, серверная пагинация или потоковый экспорт.
- SQL, метаданные и связи имеют версии, автора, статус draft/published и журнал изменения.

Это критерии оценки, а не утверждение, что каждый рассмотренный продукт реализует их без настройки.

## Сравнение готовых решений

| Решение | Параметризованный SQL | Детализация SQL-отчета | Self-host и лицензия | Оценка для 2 SQL + 3 non-SQL |
|---|---|---|---|---|
| **Metabase** | Native SQL variables, field filters, URL/dashboard parameters ([docs](https://www.metabase.com/docs/latest/questions/native-editor/sql-parameters)) | Результатная детализация работает; переписывание native SQL — нет. Явный переход в вопрос/дашборд с передачей значений — да | Core AGPL; каталог `enterprise` и enterprise binary — коммерческая лицензия ([LICENSE](https://github.com/metabase/metabase/blob/master/LICENSE.txt)) | **Первый PoC: лучший баланс готовности и обслуживания** |
| **SQLPage** | Параметры HTTP-запроса передаются как параметры SQL statement | Ссылки/URL-параметры и master-detail строятся прямо в SQL | MIT, один Rust executable ([repo](https://github.com/sqlpage/SQLPage), [license](https://github.com/sqlpage/SQLPage/blob/main/LICENSE.txt)) | **Второй PoC: лучший SQL-first fit**, но каталог, публикацию и роли придется спроектировать |
| **Appsmith** | PostgreSQL queries с prepared statements по умолчанию | `onRowSelected` может запустить дочерний query; выбранная строка доступна через binding | Репозиторий Apache-2.0; коммерческие предложения и их границы нужно сверить перед закупкой ([repo](https://github.com/appsmithorg/appsmith), [pricing](https://www.appsmith.com/pricing)) | **Третий PoC**, если важнее произвольный workflow, чем чистый BI |
| **Apache Superset** | SQL Lab, virtual datasets, Jinja templating ([docs](https://superset.apache.org/docs/configuration/sql-templating)) | Cross-filter и drill-to-detail ориентированы на charts/datasets; переход в отдельный сохраненный parameterized SQL-report не является простой моделью report-link | Apache-2.0, upstream без отдельного enterprise-кода ([repo](https://github.com/apache/superset)) | Функционален, но операционно тяжелее нужного масштаба |
| **Lightdash** | SQL Runner существует, но основной контракт — metrics/context layer и analytics-as-code | Drill-down хорошо сочетается с semantic layer; исходный граф произвольных SQL-процедур не является главным сценарием | Core MIT, `backend/src/ee` лицензируется отдельно ([LICENSE](https://github.com/lightdash/lightdash/blob/main/LICENSE)) | Выбирать, если компания уже стандартизована на dbt/semantic layer |
| **Evidence** | SQL и страницы хранятся как код; input-компоненты могут управлять запросами | Можно реализовать ссылками и состоянием страницы, но не через GUI-каталог связанных отчетов | MIT; generated site можно self-host ([repo](https://github.com/evidence-dev/evidence)) | Отличен для curated analytics-as-code, слабее для редактирования внутри приложения |
| **ToolJet** | PostgreSQL datasource и bindings в low-code builder | События таблицы позволяют вручную связать строку с запросом/страницей; точный сценарий надо подтвердить PoC | AGPL-3.0 core; коммерческие планы имеют отдельные условия ([repo](https://github.com/ToolJet/ToolJet), [pricing](https://www.tooljet.com/pricing)) | Похож на Appsmith, но нет причины брать оба в первый раунд |
| **Budibase** | PostgreSQL datasource, custom queries и bindings | Master-detail собирается как low-code app, не возникает из SQL-каталога автоматически | В целом GPLv3, client/components MPL-2.0, paid packages BSL ([LICENSE](https://github.com/Budibase/budibase/blob/master/LICENSE)) | Сильнее в CRUD/internal tools, чем в SQL-аналитике |
| **Redash** | `{{parameter}}`, widgets и dashboard mappings ([docs](https://redash.io/help/user-guide/querying/query-parameters/)) | Переход можно собрать ссылкой/параметрами, но богатого графа детализации нет | BSD-2-Clause ([repo](https://github.com/getredash/redash)) | Прост и релевантен, но Metabase дает более цельный путь для non-SQL пользователей |

### Почему shortlist состоит из трех продуктов

**Metabase — факт.** Native SQL поддерживает basic variables и field filters.
На карточке SQL-вопроса click behavior допускает custom destination или обновление dashboard filter.
Custom destination может вести в другой SQL-вопрос с фильтрами и передавать значения текущей строки/дашборда ([официальный markdown документации](https://github.com/metabase/metabase/blob/master/docs/dashboards/interactive.md)).

**Metabase — оценка.** Для пяти человек это наиболее дешевый способ проверить, действительно ли нужна своя модель метаданных.
Недостаток проявится не в SQL, а в UX: дочерний отчет обычно открывается как destination, а не как произвольная управляемая панель рядом с родителем.

**Metabase — граница бесплатной редакции.** Обычные data/collection permissions назначаются группам, но application permissions доступны только на Pro/Enterprise; row and column security также прямо помечена как функция только Pro/Enterprise ([permissions overview](https://www.metabase.com/docs/latest/permissions/introduction), [row and column security](https://www.metabase.com/docs/latest/permissions/row-and-column-security)).
Если разделение `author/viewer` укладывается в базовые data/collection permissions, OSS достаточно; если требуется фильтрация разных строк одной таблицы для разных людей средствами самого Metabase, это платная возможность. PostgreSQL RLS не является автоматической заменой: при общем database login база не различает пользователей интерфейса. Для RLS нужен проверенный механизм передачи доверенного пользовательского контекста или разделения ролей/соединений; доступность такого механизма в выбранной редакции тоже проверяется в PoC.

**SQLPage — факт.** Сервер находит `.sql`-файл, выполняет его, передавая request data как SQL statement parameters, и потоково отображает строки компонентами ([README](https://github.com/sqlpage/SQLPage/blob/main/README.md)).
Официальные примеры включают URL-фильтрацию и master-detail.

**SQLPage — оценка.** Это самый короткий путь к точному SQL-first UX без написания обычного backend/frontend.
Но он не дает готового процесса «SQL-автор редактирует, reviewer публикует, зритель только запускает»; такой control plane все равно придется добавить или заменить Git workflow.

**Appsmith — факт.** Для PostgreSQL prepared statements включены по умолчанию; Table поддерживает `onRowSelected`, `selectedRow` и server-side pagination.
Документация предупреждает, что response query ограничен 5 MB, поэтому пагинацию нужно проектировать явно ([Table reference](https://docs.appsmith.com/reference/widgets/table)).

**Appsmith — оценка.** Он быстрее собственного frontend для нестандартных панелей, но каждый новый отчет рискует стать набором widget bindings.
Это хуже масштабируется как SQL-каталог, зато лучше подходит для форм, write-back и operational workflow.

### Почему остальные не входят в первый PoC

- **Superset** оправдан при большой BI-инсталляции, множестве dashboards и сложной RBAC-модели. Для пяти пользователей его deployment и администрирование непропорциональны задаче; explicit row-to-saved-SQL transition все равно надо моделировать.
- **Lightdash** становится сильным кандидатом при наличии dbt-проекта и согласованного semantic layer. Добавлять dbt только ради этой задачи — смена архитектуры, а не выбор интерфейса.
- **Evidence** предполагает, что отчеты выпускаются как код через repository/CI. Это удачная модель для двух SQL-разработчиков, но не замена интерактивному каталогу, если им нужно редактирование в браузере.
- **ToolJet** и **Budibase** способны собрать нужный экран, но относятся к general-purpose low-code. Они не дают явного преимущества над Appsmith в ключевом PoC.
- **Redash** снова активен по release/commit-фактам ниже, поэтому исключать его как «мертвый» неверно. Тем не менее его параметры и dashboards ближе к классическому query viewer, а не к связанным многооконным отчетам.

## Факты об активности GitHub

Снимок получен через GitHub REST API **2026-09-10 21:16:45 UTC**.
В колонке release указан результат endpoint `releases/latest`: latest published non-draft/non-prerelease release, а не `updated_at` репозитория.
Commit — первый commit текущей default branch на момент запроса; это свидетельство недавнего изменения кода, но не гарантия качества, совместимости или поддержки.
Все девять репозиториев имели `archived=false`.

| Репозиторий | Latest release (UTC) | Последний commit default branch (UTC) | Лицензия репозитория/ядра |
|---|---|---|---|
| [metabase/metabase](https://github.com/metabase/metabase) | [v0.63.17](https://github.com/metabase/metabase/releases/tag/v0.63.17), 2026-09-10 | [1690028](https://github.com/metabase/metabase/commit/1690028d0f820e29c8cdb6e9e767012a7342ea1c), 2026-09-10 | AGPL + commercial enterprise |
| [apache/superset](https://github.com/apache/superset) | [6.1.0](https://github.com/apache/superset/releases/tag/6.1.0), 2026-05-13 | [39944ff](https://github.com/apache/superset/commit/39944ffd4703ebd3377ef7561228708f819d9e1d), 2026-09-10 | Apache-2.0 |
| [lightdash/lightdash](https://github.com/lightdash/lightdash) | [2.192.0](https://github.com/lightdash/lightdash/releases/tag/2.192.0), 2026-09-10 | [536dca8](https://github.com/lightdash/lightdash/commit/536dca82278049ef773e4bc2a77fffd21a93baba), 2026-09-10 | MIT core + separately licensed EE |
| [evidence-dev/evidence](https://github.com/evidence-dev/evidence) | [@evidence-dev/evidence@40.1.8](https://github.com/evidence-dev/evidence/releases/tag/%40evidence-dev/evidence%4040.1.8), 2026-02-06 | [f672b3f](https://github.com/evidence-dev/evidence/commit/f672b3f0d4af46911b1d19c569c02856c4545980), 2026-09-09 | MIT |
| [sqlpage/SQLPage](https://github.com/sqlpage/SQLPage) | [v0.46.1](https://github.com/sqlpage/SQLPage/releases/tag/v0.46.1), 2026-09-03 | [c25dbb2](https://github.com/sqlpage/SQLPage/commit/c25dbb28a60908967e2c391b5609d171b7808e54), 2026-09-10 | MIT |
| [appsmithorg/appsmith](https://github.com/appsmithorg/appsmith) | [v2.4](https://github.com/appsmithorg/appsmith/releases/tag/v2.4), 2026-09-09 | [5353ae0](https://github.com/appsmithorg/appsmith/commit/5353ae0858ded4507ac711d4924ef2aca77740e5), 2026-09-10 | Apache-2.0 repo |
| [ToolJet/ToolJet](https://github.com/ToolJet/ToolJet) | [v3.20.226-lts](https://github.com/ToolJet/ToolJet/releases/tag/v3.20.226-lts), 2026-09-10 | [3f5350c](https://github.com/ToolJet/ToolJet/commit/3f5350c5e0dafb76b25c743dca42d37c48bd6d3d), 2026-09-10 | AGPL-3.0 core |
| [Budibase/budibase](https://github.com/Budibase/budibase) | [v3.44.1](https://github.com/Budibase/budibase/releases/tag/v3.44.1), 2026-09-07 | [cbd2c39](https://github.com/Budibase/budibase/commit/cbd2c39c2cda112af9da67fb1e3fbb36a56cd906), 2026-09-10 | GPLv3 overall; MPL/BSL portions |
| [getredash/redash](https://github.com/getredash/redash) | [v26.3.0](https://github.com/getredash/redash/releases/tag/v26.3.0), 2026-03-02 | [8f6b15d](https://github.com/getredash/redash/commit/8f6b15d30da433ae881dd6376a38df17bb6c2663), 2026-09-03 | BSD-2-Clause |

Release cadence не является критерием выбора сама по себе.
Важнее воспроизводимый deployment, понятный upgrade path, соответствие drill-through и реальная стоимость нужной редакции.

## Архитектура PostgreSQL и место `Assist`

### Отдельная database или schema

**Факт:** PostgreSQL изолирует databases внутри cluster; обычное соединение работает в одной database.
Schemas находятся внутри database ([иерархия PostgreSQL](https://www.postgresql.org/docs/current/manage-ag-overview.html)).
Для обращения к другой PostgreSQL database нужны отдельное соединение, `postgres_fdw` или `dblink` ([postgres_fdw](https://www.postgresql.org/docs/current/postgres-fdw.html), [dblink](https://www.postgresql.org/docs/current/dblink.html)).

Следовательно, отдельная `Assist` database не является ошибкой, если это **app database только для метаданных**, а backend держит два пула: один к control plane, другой к источнику данных.
Backend читает описание отчета из `assist`, затем выполняет отчет непосредственно в target database.
Cross-database JOIN в этом варианте не нужен.

Отдельная database неудобна, если функции отчетов должны напрямую читать локальные business tables.
Тогда предпочтительнее schema `assist` в той же database: квалифицированные имена, единая транзакция и отсутствие FDW credentials.

Практическое правило:

- один PostgreSQL database и локальные функции отчетов — schema `assist`;
- каталог нескольких databases/серверов — отдельная app database `assist` плюс backend connection registry;
- `postgres_fdw` — только когда действительно нужен SQL JOIN между databases, а не как базовый механизм интерфейса.

Имя лучше хранить как некавыченный lowercase `assist`.
`"Assist"` становится регистрозависимым идентификатором и создает ненужные кавычки во всех запросах.

### Автоматическое provision

**Факт:** `CREATE DATABASE` требует superuser или `CREATEDB` и не выполняется внутри transaction block ([PostgreSQL CREATE DATABASE](https://www.postgresql.org/docs/current/sql-createdatabase.html)).
Выдавать web-приложению `CREATEDB` ради удобного startup опасно и затрудняет rollback.

Рекомендуемый процесс:

1. Оператор один раз создает database/schema и login secret.
2. Отдельный migration role применяет версионированные migrations и больше не используется runtime.
3. Runtime role не имеет DDL, `CREATEDB`, ownership или права создавать функции.
4. Миграция берет advisory lock, проверяет `schema_version` и остается идемпотентной.
5. Приложение на startup только проверяет совместимую версию схемы и прекращает запуск при несовпадении.

### Functions, procedures и SQL reports

**Факт:** procedure вызывается через `CALL`; output parameters могут вернуть одну result row.
Function с `RETURNS TABLE` вызывается в `SELECT` и участвует в обычной реляционной композиции ([CALL](https://www.postgresql.org/docs/current/sql-call.html), [CREATE FUNCTION](https://www.postgresql.org/docs/current/sql-createfunction.html)).

Для read-only табличного отчета следует использовать одно из следующего:

- параметризованный `SELECT`;
- view для стабильного набора полей;
- `SELECT * FROM reporting.some_report($1, $2)` с `RETURNS TABLE`/`SETOF`.

`CALL` оставить для командных операций и транзакционных workflow.
BI-инструменты естественно работают с relation result set, поэтому procedure-only API ухудшает совместимость без пользы.

### Модель метаданных

Не стоит создавать отдельные сущности «отчет» и «суботчет» с жесткой иерархией.
Один и тот же отчет может быть корневым в одном сценарии и детальным в другом.

Минимальная модель — граф:

- `report`: id, slug, title, target connection, query reference/text, visualization, owner, revision, status;
- `report_parameter`: name, database type, UI type, required/default, allowed values source;
- `report_link`: source report, trigger column/series, target report, mapping source-field → target-parameter, presentation mode;
- `report_acl`: report/group/view-or-author;
- `report_run_audit`: actor, report revision, parameters hash, started/finished, row count, error class;
- execution policy: timeout, maximum rows, export permission.

SQL лучше хранить в Git и ссылаться из published revision.
Если SQL обязательно хранится в `assist`, нужны immutable revisions, draft/review/publish и audit; перезапись одного текстового поля лишает систему воспроизводимости.

### Граница безопасности

Нельзя надежно «санитизировать» произвольный SQL автора.
Если connection role видит таблицу, опубликованный SQL потенциально может прочитать ее целиком.
Поэтому реальная граница — database privileges/RLS, а не frontend validation.

Нужны четыре роли/контекста:

- owner `NOLOGIN`, владеющий schema/functions;
- migration login, используемый только deployment pipeline;
- report runtime login с `CONNECT`, `USAGE` и только необходимыми `SELECT`/`EXECUTE`;
- author permission в приложении, не равный широкому PostgreSQL login.

Значения фильтров передаются bind parameters, никогда строковой интерполяцией.
Динамические identifiers выбираются из allowlist; bind parameter не заменяет имя таблицы или `ORDER BY` column.

Каждый запуск использует read-only transaction, `statement_timeout`, `lock_timeout`, лимит строк и отдельный pool budget.
Секреты остаются на backend, передаются через secret store/environment injection, соединение проверяет TLS certificate.

`SECURITY DEFINER` допустим только как узкий проверенный API: schema-qualified objects, безопасный `search_path`, owner без лишних прав и отозванный `EXECUTE` у `PUBLIC`.
PostgreSQL прямо предупреждает, что writable schema в `search_path` позволяет подменять объекты ([schema security](https://www.postgresql.org/docs/current/ddl-schemas.html), [function security](https://www.postgresql.org/docs/current/perm-functions.html)).
Предпочтение — `SECURITY INVOKER` плюс явные grants.

## Если все же разрабатывать свой интерфейс

### Рекомендуемый frontend

**React + TypeScript + Vite** — не потому, что это «самое новое», а потому что задача состоит из сложного табличного state, форм параметров, URL navigation и переиспользуемых панелей.
React и Vite лицензированы MIT, TypeScript — Apache-2.0 ([React](https://github.com/react/react/blob/main/LICENSE), [Vite](https://github.com/vitejs/vite/blob/main/LICENSE), [TypeScript](https://github.com/microsoft/TypeScript/blob/main/LICENSE.txt)); конкретные версии следует зафиксировать после PoC, а не выбирать по одному release date.

**AG Grid Community** — предпочтительный grid для первой версии.
Пакеты `ag-grid-community` и `ag-grid-react` MIT, `ag-grid-enterprise` коммерческий ([license file](https://github.com/ag-grid/ag-grid/blob/latest/LICENSE.txt)).
Community уже сокращает объем разработки сортировки, фильтров, column state, selection и pagination.

Enterprise покупать только после подтвержденной необходимости в его функциях, например server-side row model, pivot/grouping, Excel export или integrated charts.
Это не означает, что любые удаленные данные требуют Enterprise: Community имеет Infinite Row Model, а remote pagination/sort/filter можно реализовать через собственный datasource/backend contract ([Infinite Row Model](https://www.ag-grid.com/react-data-grid/infinite-scrolling/)).
Большие данные в любом случае ограничивает backend: grid не должен получать миллион строк ради client-side pagination.

**TanStack Table** — MIT headless-альтернатива ([repo](https://github.com/TanStack/table)).
Она лучше при полностью уникальном визуальном поведении и дает state/API для resize/pinning, но команда сама проектирует их UI/rendering, accessibility, экспорт и интеграцию с TanStack Virtual или другим механизмом виртуализации.
Для пяти аналитиков эта дополнительная работа не окупается, пока AG Grid Community не доказал обратное.

**shadcn/ui** подходит для shell, dialogs, parameter forms и navigation ([repo](https://github.com/shadcn-ui/ui), MIT).
Это исходный код компонентов в приложении, поэтому команда отвечает за обновления и accessibility regression tests.

Для charts выбрать **Apache ECharts** (Apache-2.0) как основной движок ([repo](https://github.com/apache/echarts)).
Он покрывает больше типов и большие наборы лучше, чем сборка множества отдельных React chart components.
Если нужны только line/bar/pie и важна идиоматичная React-композиция, **Recharts** (MIT) проще ([repo](https://github.com/recharts/recharts)).

### Обязательный UX-контракт

- URL хранит report id, typed filters и drill path, чтобы ссылку можно было открыть повторно.
- Клик формирует `drillContext`, но backend сверяет mapping с published `report_link` и не принимает произвольный target SQL.
- Breadcrumb/back восстанавливает родительский result state, включая filters, sort и page cursor.
- Параметры валидируются по типу и allowlist на backend, затем связываются с placeholders драйвера.
- Таблица использует server pagination: предпочтительно keyset cursor; offset допустим для малых стабильных наборов.
- Backend возвращает `columns`, `rows`, `nextCursor`, `truncated`, execution id и безопасную ошибку.
- Export запускает тот же published revision и те же ACL; он не является обходом row limit.
- Запрос можно отменить, а timeout отображается отдельно от пустого результата.

Backend framework сейчас выбирать рано.
Главные контракты — connection pooling, PostgreSQL parameter binding, streaming/cancellation, auth integration и migrations; язык следует выбирать по опыту команды после PoC.

## План PoC и критерий решения

PoC должен использовать один и тот же набор из трех отчетов во всех кандидатах:

1. Продажи по дню с датами и регионом.
2. Клик по дню открывает заказы, передавая дату и регион.
3. Клик по заказу открывает строки заказа; Back восстанавливает предыдущие фильтры.

Добавить два типа пользователя: `author` и `viewer`.
Viewer не видит редактор SQL и не может изменить target query через URL/API.

Проверки Metabase:

- basic variable и field filter на native SQL;
- custom destination из строки в сохраненный SQL-вопрос;
- корректное mapping двух значений и поведение `NULL`;
- права author/viewer в Community edition;
- сохранение фильтров и back navigation;
- поведение на 100 тыс. строк без выдачи полного набора клиенту;
- upgrade и backup application database.

Проверки SQLPage:

- bind parameters, а не конкатенация URL;
- master-detail и breadcrumb;
- авторизация на каждый `.sql` route;
- способ draft/review/publish без выдачи SQL-автору runtime secrets;
- server paging/cancellation и ограниченный export.

Appsmith проверять только если первые два решения не дают требуемой компоновки:

- selected row → prepared child query;
- reusable report template вместо ручной сборки каждого экрана;
- server-side pagination и лимит response;
- роли, audit и нужная редакция/стоимость.

**Критерий Go для Metabase:** все три уровня детализации и права работают без frontend-кода, plugin или fork; ручная настройка карточки и custom destination для нового report-link допускается.

**Критерий Go для SQLPage:** недостающий control plane ограничивается небольшим каталогом и publish workflow, а не превращается в собственную BI-платформу.

**Критерий Go для своей разработки:** оба готовых пути провалили обязательный UX-контракт, и бизнес письменно подтвердил ценность multi-pane metadata-driven behavior выше стоимости постоянного сопровождения.

До этого момента писать собственную систему — преждевременно.

## Источники и ограничения проверки

| Источник | Что подтверждает | Получено (UTC) | Ограничение |
|---|---|---|---|
| [PostgreSQL 18 documentation](https://www.postgresql.org/docs/current/) | Databases/schemas, `CREATE DATABASE`, `CALL`, functions, FDW, security | 2026-09-10 | `current` меняется; при реализации закрепить docs на фактическую major version |
| [Metabase documentation](https://www.metabase.com/docs/latest/) и [source licenses](https://github.com/metabase/metabase/blob/master/LICENSE.txt) | SQL parameters, drill-through, click destination, license split | 2026-09-10 | Проверена документация, но не развернутый экземпляр и не edition-specific PoC |
| [SQLPage repository](https://github.com/sqlpage/SQLPage) | Runtime model, parameters, examples, license, activity | 2026-09-10 | Auth/publish и нагрузка требуют практической проверки |
| [Appsmith documentation](https://docs.appsmith.com/) и [repository](https://github.com/appsmithorg/appsmith) | Prepared statements, row event, pagination, repo license | 2026-09-10 | Коммерческая feature matrix может меняться; нужна письменная сверка edition |
| GitHub REST API repository/commit/release endpoints | Tags, published dates, default-branch commits, archived flag | 2026-09-10 21:16:45 | Snapshot активности, не security/quality audit |
| Official repositories/licenses остальных кандидатов, ссылки в таблицах | Positioning и лицензирование core | 2026-09-10 | Не проводился deployment benchmark или полный procurement review |

Цены намеренно не зафиксированы: они меняются по региону, типу deployment и дате договора.
Перед production-решением нужны license/procurement review выбранной редакции, тест upgrade/restore, threat model и измерение на реальном тяжелом запросе.

Итоговая рекомендация остается конкретной: **Metabase OSS first, SQLPage second, Appsmith only for low-code workflow; custom React UI — только по доказанному gap**.
