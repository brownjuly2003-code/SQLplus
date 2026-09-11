# Альтернативное мнение — grok-4.6 (профиль Grokw, effort xhigh), 2026-09-10

Запрос: `archive/REVIEW_grok_prompt.md`. Контекст запроса: ответы владельца (`answers.txt`), NL_SQL_new как соседний проект. Уточнение владельца после запуска: NL_SQL_new — дополнение к SQLplus, не ядро и не замена; выводы grok, построенные на «SQLplus = оболочка над nl_sql_proof», к решению не применяются, остальное — см. ARCHITECTURE v2.

---

## Вердикт

**(B)** — Python-backend (FastAPI) с control plane каталога, исполнением только через governed-порт `nl_sql_proof`, современный React/TS UI.

A ломается требованием слияния **структурно, не «потом неудобно»**. SQLPage — второй execution authority: он ходит в PostgreSQL сам, минуя `IdentityContext`, `policy_preflight`, `GovernedQueryRequest`, `ExecutionBudget` (row **и** byte), read-only транзакцию и `EvidenceEnvelope`. Слияние тогда = выкинуть `sqlpage/r/*.sql` (ядро S5–S8) и заново делать тот же UX на Python+React. `sqlpage.fetch` к Python в текущем решении ещё и запрещён (SSRF). Отдельный UI у NL-вопросов и у отчётов — это не слияние, а два продукта.

Требование «интерфейс на острие» бьёт A второй раз: SQLPage — SQL→HTML компоненты, не продуктовый 2026-интерфейс. §2/§10 ARCHITECTURE откладывают React в v2 «для пяти пользователей»; это торговля, которую владелец явно отменил.

C (Metabase) хуже A: GUI/app-db как истина, нет Git-модели `report_link`, нет governed-исполнителя, JVM+Docker тяжелы для iMac 8 ГБ, UI чужой. D (Evidence/Appsmith/HTMX/Reflex) либо меняет модель автора, либо всё равно не стыкуется с `QueryExecutor`.

B не отменяет SQL-authoring: автор по-прежнему даёт функцию/`VQR` + метаданные в Git; generic UI рендерит ревизию. Это **больше** SQL-only, чем страница-на-отчёт в SQLPage.

## Шов с NL_SQL_new

NL_SQL_new — ядро (библиотека), SQLplus — продуктовая оболочка (auth, каталог, REST, UI). Не копировать executor. Не пускать FastAPI/React в `nl_sql_proof`. Не пускать `assist` обратно в ядро как второй policy engine.

**Переиспользовать как есть (порт, не «весь QueryService»):**
- `QueryExecutor.execute_governed` + `PostgresqlExecutor` + `GovernedQueryRequest` / `ExecutionBudget` / `QueryExecutionResult|Failure` / `Completeness`
- `BoundParameter`, `OutputColumn`, `DataType`
- типы `IdentityContext`, `PolicyBudgetCeiling`
- форма `EvidenceEnvelope` + `verify_evidence`
- инварианты INV-01 (identity не из вопроса), INV-04 (только bind), INV-10/14 (truncation/empty как честные состояния)
- Northwind identity/policy/contract как первый tenant (`subject.northwind-analyst`, `policy.northwind-analytics`, `target.northwind-readonly`)

**Не переиспользовать as-is:**
- `execute_governed_query` / `query_provenance` — требуют `ResolvedIntent` kind `METRIC_QUERY` и `QueryRunState.PREFLIGHT_ALLOWED`
- `policy_preflight` — авторизует intent+route (`VERIFIED`/`SEMANTIC`), не slug отчёта
- `compose_local_sqlite` / CLI / MCP
- compiler closed grammar как единственный способ получить SQL отчёта

**SQLplus добавляет:**
- password-auth adapter: cookie/session → **только** `IdentityContext` (subject/tenant/role_ids/purpose); роли `author`/`viewer` — claim’ы адаптера, не поле, которое видит executor
- каталог: `report` / immutable `report_revision` / `publication_event` / `report_parameter|column|link|acl` — это UX и публикация, не движок выполнения
- adapter ревизии → `Select` (требование текущего PG-исполнителя: `type(statement) is Select`) + typed params/output из метаданных
- drill-граф: UI строит URL, **backend** сверяет `report_link`; произвольный target → deny
- REST-конверт страницы: columns/rows/cursor/truncated/trace_id/error_class — по сути уже существующий `QueryExecutionResult`, не jsonb-диспетчер, который sol справедливо отверг
- export как второй governed request с отдельным budget, не «тот же HTML без LIMIT»

**Граница модулей.** SQLplus вызывает порт исполнения **после** своей проверки «можно ли этот published revision этому identity». Ядро не знает про drill и визуализацию. Target data и metadata credentials не пересекаются (это уже §12 NL_SQL_new).

**Противоречия `assist` ↔ NL_SQL_new:**

| Тема | `assist` / ARCHITECTURE | NL_SQL_new |
|---|---|---|
| Identity | `app_user.role` ∈ {author, viewer}, пароль/OIDC в той же таблице | `IdentityContext(subject_id, tenant_id, role_ids, purpose_id)`; identity inject’ится конфигом, не логином приложения |
| Policy | `report_acl` can_view/can_export | `PolicySnapshot`: eligible tenant/role/purpose, `visible_element_ids`, `allowed_routes` только VERIFIED/SEMANTIC, `budget_ceiling` |
| Запрос | HTTP `$param` на `.sql`-странице | `GovernedQueryRequest(statement: Executable, parameters, output_schema, budget)` |
| Транзакция | не read-only, audit через `SECURITY DEFINER` в том же ходе | `dbapi.read_only = True`; audit/evidence вне target-транзакции |
| Бюджет | `max_rows`, `timeout_ms` | row **+ byte** + timeout; completeness states `complete` / `complete_empty` / `truncated` |
| Итог | HTML-компонент + строка `report_run_audit` | `EvidenceEnvelope` (trust/route/provenance/checks/digest) |
| Метаданные | схема `assist` **в целевой БД** | отдельный metadata store; target credentials не читают control plane и наоборот |
| Авторство | `reporting.<slug>(...)` | SemanticContract + VQR; сырой SQL — exploratory с consent (ADR-0004) |
| Provenance | `git_ref` на ревизии | `contract_hash` / `schema_hash` / `policy_hash` / `compiler_version` |
| Trust | нет | certified / grounded / exploratory / none |

Практический шов авторства: опубликованный отчёт SQLplus ≈ **VQR** (reviewed parameterized statement + shape + lifecycle), не semantic-compile и не exploratory. Каталог/drill/chart — надстройка над VQR, не вторая модель SQL. Пока VQR-authoring не готов, допустим узкий adapter `reporting.fn → Select`; это временный мост, его надо сразу назвать в ADR, иначе функции навсегда останутся обходом compiler/VQR.

`PostgresqlExecutor` сейчас прототип: `NullPool` и `create_engine` на каждый вызов, Windows live-тесты skipped, Mac 16.15 — единственный live gate. B опирается на порт, не на сегодняшнее качество пула — пул/cancellation/streaming export нужно доводить **в ядре**, не форкать в SQLplus.

## Упущено

1. **[high]** Слияние с NL_SQL_new отсутствует как ограничение архитектуры. SQLPage-as-runtime создаёт параллельный trust path; plan.md S2–S9 производят артефакты, которые при слиянии выбрасываются.
2. **[high]** Явное требование современного UI противоречит §2/§10 («React только после gap»). Gap уже зафиксирован владельцем, до S0.
3. **[high]** S1 (Metabase vs SQLPage) — неверный gate. Нужный spike: native PG 16 + Northwind + один отчёт через `execute_governed` + FastAPI envelope + одна таблица в UI. Kill-switch Metabase для **продукта, который должен слиться с governed-ядром**, не существует.
4. **[high]** «`assist` в той же БД» — следствие односоединённого SQLPage, а не продуктовое решение. И исходная идея (отдельная Assist), и NL_SQL_new §12, и сам продукт «подключился к чужой PG» требуют **отдельного** control-plane store. Schema-in-target — лишь single-tenant профиль, не архитектура.
5. **[high]** Не решено, чем является отчёт: `reporting.*` функция, VQR, или compiled `ResolvedIntent`. Три разные модели SQL. Без ADR любой B раздвоится через месяц.
6. **[high]** Foundation на `docker/compose` при запрете Docker на рабочей машине. S2 в текущем виде неисполняем там, где владелец пишет код.
7. **[high]** Демо-схема `demo.*` вместо Northwind, который уже trust pack ядра. Разъедутся имена, типы, grain и контракт (`"Order Details"` и sqlite-ориентированный `northwind_contract()` **не** изоморфны PG-Northwind — проверить и выбрать одну физическую схему).
8. **[medium]** В `assist` нет `byte_cap`, `CompletenessState`, sealed envelope, `trace_id` до первого эффекта. `report_run_audit` конкурирует с evidence, а не индексирует его.
9. **[medium]** Identity `author/viewer` не мапится на tenant/purpose/role_ids; password-режим у владельца уже выбран, OIDC-ветка в v1 — лишняя развилка.
10. **[medium]** Нет REST-конверта. У NL_SQL_new целевой `/v1/query` + `/v1/evidence/{trace_id}` ещё не реализованы (Task 18). SQLplus должен **задать** этот envelope, а не придумать третий JSON.
11. **[medium]** Двухфазный audit в target-транзакции несовместим с read-only executor. Либо evidence/audit пишутся в metadata store, либо инвариант ядра ломается.
12. **[medium]** Product-амбиция (владелец видел ценность такого инструмента) не отражена: нет registry подключений, нет отделения секретов target от runtime UI. «Один SQLPage = одна БД» снова SQLPage-ограничение.
13. **[low]** «Generic handler в v2» уже существует: `QueryExecutionResult`. Страница-на-отчёт решает проблему jsonb, которой в ядре нет.

Не повторяю находки sol про GUC/RLS, `$param`, immutable revision, sort contract, export fields, DoD графа.

## Фронтенд

Стек, который SQL/Python-человек с ИИ реально удержит:

- **Vite + React + TypeScript strict** — не Next.js (RSC/App Router — отдельная профессия и другой деплой).
- **shadcn/ui + Tailwind** — шелл, формы параметров, диалоги, нав. Компоненты лежат в репо, ИИ их хорошо пишет.
- **AG Grid Community, один wrapper `ReportGrid`** — плотная таблица «как продукт» без собственного CSS grid. Community Infinite/datasource + серверный page contract. Enterprise не брать (pivot/Excel — только по письменному gap).
- **Apache ECharts, один `ReportChart`** — конфиг с ревизии, не improvised JSX-графики.
- **TanStack Query + TanStack Router** — серверный стейт и URL (фильтры, sort, page, drill path).
- **Контракт с бэка:** FastAPI OpenAPI → `openapi-typescript`. Фронт не знает SQL, ACL, budget, mapping drill.
- **Одна metadata-driven страница отчёта.** Новый отчёт = миграция, не новый React-route.

Сопровождение: визуальный scope заморозить (каталог, форма, грид, график, breadcrumb, CSV-кнопка). ИИ правит wrapper’ы и типы, не «каждый отчёт как экран». Playwright — только эталонный drill Northwind, не охота за пикселями.

Избегать: Next.js/RSC, Redux, GraphQL, CSS-in-JS, свой design system, TanStack Table в v1 (headless = вы сами рисуете a11y/виртуализацию), AG Grid Enterprise, Streamlit/Dash/NiceGUI/Reflex/HTMX как «продуктовый» UI, SQLPage в роли BFF, копирование блоков shadcn без общего layout, бизнес-логики в клиенте.

«На острие» здесь = type-safe SPA, серверная таблица, URL-state, честный truncated/timeout. Не = модные CSS-эффекты и бесконечный UI-kit.

## Среда

**Ежедневная: нативный PostgreSQL 16 как служба Windows.** Docker на рабочей машине запрещён и не нужен. Официальный installer (postgresql.org/EDB), `localhost` only, сервис, отдельные роли migrator/runtime как в §7 — идея ролей верная, оркестратор нет. Python 3.13 + `uv` уже есть в NL_SQL_new; UI — Node LTS с официального installer, не через Docker. WSL-Postgres не брать: в ядре WSL/Docker на Windows уже отвергнуты, это второй тяжёлый слой.

**iMac 8 ГБ Intel / macOS 13: Postgres.app с PG 16, не Docker, не Homebrew.** На этой машине уже живой gate NL_SQL_new `16.15` / 10 passed. 8 ГБ хватает на Postgres.app + Python; Docker Desktop + JVM Metabase + SQLPage там будут в swap. iMac — parity/изоляция, не место пилотировать UI.

Одна major-версия: **16**, patch по возможности как на Mac (`16.15` — проверить, что Windows-сборки совпадают; если нет — матрица 16.x, не «любой current»). Одна загрузка Northwind, одни миграции control plane. GUI к PG: psql / то, что идёт с installer; не ставить compose «чтобы было как в plan.md».

SQLPage standalone binary без Docker технически существует — не использовать, это возврат к A.

## Риски top-5

1. **Двойной движок до первого экрана.** Если начать S1/S2 как в plan.md, к моменту слияния вы получите красивый SQLPage-прототип и ноль общего evidence/identity с ядром. Митигация: первый исполняемый слайс — отчёт через `PostgresqlExecutor`, не через `.sql`-страницу.
2. **Недозрелое ядро как runtime.** `nl_sql_proof` pre-alpha: нет REST, нет prod-пула, evidence digest включает `duration_ms` (нестабилен между прогонами), PG на Windows не в локальном гейте. Митигация: SQLplus зависит от **порта**; пул, cancellation, streaming CSV, стабильность digest — ADR в ядре, не обход в SQLplus.
3. **Фронтенд съест владельца.** Без заморозки «одна грид-обёртка + одна форма» B превращается в дизайн-проект. Митигация: metadata-driven UI, OpenAPI-типы, Playwright на одном drill, запрет новых зависимостей без gap.
4. **Авторство-развилка.** Функции `reporting.*` дадут быстрый каталог и навсегда обойдут VQR/compiler; чистый VQR задержит первый экран. Митигация: сразу ADR «published report = VQR-эквивалент»; adapter на `Select` — явно временный.
5. **Смешение target и control plane.** `assist` в Northwind удобно на одном инстансе и ломает продукт + INV про раздельные credentials. Митигация: две базы в одном кластере PG 16 (metadata + northwind) с первого миграционного слайса; schema-in-target не делать каноном.