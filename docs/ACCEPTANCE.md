# SQLplus v1 — контракт приёмки

Статус: принято оркестратором по делегированию владельца; evidence gate S1c
дал GO на S2a 2026-09-12.

Документ фиксирует наблюдаемые pass/fail условия приёмки SQLplus v1. Это не спецификация API и не описание экранов: тела запросов, коды HTTP и макеты появятся в `docs/API.md` и `docs/SCREENS.md` (S1a). Здесь — что должно быть истинно, как это воспроизвести, какой порог считать pass, на каком железе и объёме данных измерять, и какой слайс `plan.md` это доказывает.

Идентификаторы, имена ролей, slug, SQL, пути и поля — на английском. Проза — по-русски.

Основание: `plan.md` v3 (S0a и DoD слайсов S3b, S6a, S6b, S7a, S8, S9, S13, S14a, S15), `docs/ARCHITECTURE.md` v3 §4–§8, §10, `docs/ADR-001-platform.md` §«Две оси», исходный 8-пунктный UX-контракт `archive/ARCHITECTURE_v1.md` §8, требование sol (проход 3, дефект 20) о протоколах измерений и установки.

---

## 1. Как пользоваться документом

- Пункт принят, если выполнены **все** шаги процедуры и наблюдаемые результаты совпадают с порогом. Частичный успех на релиз-кандидате (S15) не засчитывается: `plan.md` S15 требует «acceptance на iMac 100 % pass».
- Промежуточный слайс закрывает только те обязательства, которые указаны для него в §12; остальные к этому моменту могут быть ещё не доказуемы.
- Обязательства слайса используют только возможности этого слайса и его зависимостей в графе `plan.md`. Возможность более позднего слайса в процедуру более раннего не входит. Разрез «пункт → слайс → что именно доказывает / чего не требует» — §12.
- Где `plan.md` или `ARCHITECTURE.md` называют число — оно обязательно и снабжено ссылкой на источник. Где числа нет (p95 первой страницы, дефолтные бюджеты view/export до S1a) — стоит **предложение S0a** с обоснованием; S1a имеет право заменить дефолтные бюджеты в `EXEC_PIPELINE.md`, но не имеет права ослабить пороги, которые уже зафиксировал `plan.md`.
- Критерии платформы ADR (`C1`–`C9` в `docs/ADR-001-platform.md`) в этом документе всегда пишутся как `ADR-C1`…`ADR-C9`. Их нельзя путать с критериями интерфейса `UI-1`…`UI-9`.

---

## 2. Идентификаторы и соответствие `plan.md`

Восемь пунктов UX-контракта сохранены в исходной нумерации (`archive/ARCHITECTURE_v1.md` §8; `plan.md` пишет «п.1» … «п.8»). Слова адаптированы к терминам v3: `report_link` → `revision_link`, публикация через интерфейс автора, а не правкой SQL-страниц.

Девять критериев «современного интерфейса» — строки таблицы `ARCHITECTURE.md` §8 **в порядке таблицы**, номера 1…9. Именно на эти номера ссылаются DoD S6a («критерии 1, 2, 5») и S6b («критерии 3, 6, 8»). Сверка цитат — §13.

| id | Номер в `plan.md` | Краткая формула |
|---|---|---|
| UX-1 | п.1 | Автор публикует отчёт без правки общих страниц |
| UX-2 | п.2 | Viewer видит только опубликованные |
| UX-3 | п.3 | Drill только по `revision_link`; произвольный target → 403 |
| UX-4 | п.4 | Back и breadcrumb восстанавливаются из URL |
| UX-5 | п.5 | 100k строк не уезжают в браузер |
| UX-6 | п.6 | CSV — та же ревизия, своя политика |
| UX-7 | п.7 | Таймаут / пусто / ошибка параметра / отказ различимы |
| UX-8 | п.8 | Права проверяются на сервере |
| UI-1 | критерий 1 | Плотная таблица с серверной подгрузкой |
| UI-2 | критерий 2 | Состояние в URL |
| UI-3 | критерий 3 | Темы light/dark/system |
| UI-4 | критерий 4 | Командная палитра `Ctrl+K` |
| UI-5 | критерий 5 | Клавиатурная навигация |
| UI-6 | критерий 6 | Честные состояния |
| UI-7 | критерий 7 | Отклик первой страницы по протоколу бенчмарка |
| UI-8 | критерий 8 | Доступность AA |
| UI-9 | критерий 9 | Один metadata-driven экран отчёта |

Протоколы измерения, на которые ссылаются пункты: `M-FIRST`, `M-MEM-VIEW`, `M-MEM-EXPORT`, `M-CANCEL`, `M-POOL`, `M-SHUTDOWN`, `M-INSTALL` (§7, §8).

---

## 3. Эталонные данные и сценарий

### 3.1 Три базы

Один кластер PostgreSQL 16, три целевые базы (S0b создаёт `assist` и `northwind`; S0c добавляет размноженные). Данные Northwind в репозиторий не входят (`ARCHITECTURE.md` §0.6, ADR-001 §«Стек»).

| База | Назначение | Целевой `COUNT(*)` из `order_details` |
|---|---|---|
| `northwind` | канон, авторство, функциональный drill | как в закреплённом дампе S0c |
| `northwind_100k` | пагинация, первая страница, память view | **101 285** |
| `northwind_1m` | экспорт, нагрузка S13 | **1 002 075** |

Откуда 101 285 и 1 002 075. В `northwind.sql` ветки `master` репозитория `pthom/northwind_psql` (проверено 2026-09-11) ровно 2155 операторов `INSERT INTO order_details`, 830 — в `orders`, 77 — в `products`, 8 — в `categories`. 2155 × 47 = 101 285; 2155 × 465 = 1 002 075. DoD S0c: «объёмы совпадают с заявленными». Если закреплённый коммит даст другой базовый COUNT, S0c пересчитывает множители так, чтобы получить **те же** 101 285 и 1 002 075, и записывает фактический множитель в журнал этого документа. Погрешность целевого COUNT — 0 строк.

Исходные типы канона (тот же дамп, 2026-09-11): `orders.order_id smallint`, `order_details.(order_id, product_id) smallint`, `unit_price real`, `quantity smallint`, `discount real`, `order_date date`, `categories.category_id smallint`, `products.discontinued integer` (не `boolean`). После ×N значение `order_id` не влезает в `smallint` (830 × 465 = 385 950). S0c обязан расширить ключ до `integer` (или шире) **до** размножения и сохранить FK `order_details.order_id → orders.order_id`. Эталонные отчёты ниже объявляют `:order_id` как `integer`.

Подключения приёмки (создаёт admin в S2c/S10; `secret_payload` write-only, `ARCHITECTURE.md` §3.1):

| `connection.name` | `dbname` | роль на цели | `can_use` у кого |
|---|---|---|---|
| `conn_nw` | `northwind` | `northwind_ro` | `acc_admin`, `acc_author` |
| `conn_nw_100k` | `northwind_100k` | `northwind_ro` | `acc_admin`, `acc_author` |
| `conn_nw_1m` | `northwind_1m` | `northwind_ro` | `acc_admin`, `acc_author` |

Роль `northwind_ro`: `CONNECT`, `USAGE`, `SELECT`; `REVOKE TEMP`; `REVOKE EXECUTE` на пользовательские функции (`plan.md` S0b, `ARCHITECTURE.md` §7). Grant audit для неё показывает только `SELECT` (`plan.md` S2c).

### 3.2 Эталонный drill-сценарий

Формулировка `plan.md` S0a: «Продажи по месяцам и категориям → заказы за месяц по категории → строки заказа → Back → Back».

Роль: `acc_viewer`. База для функционального прогона: `northwind` (отчёты `REF-1`…`REF-3` на `conn_nw`). База для масштаба: те же определения на `conn_nw_100k` / `conn_nw_1m` (slug с суффиксом, §4.5).

1. Открыть `REF-1` из каталога (или палитрой). Заполнить/оставить даты по умолчанию, дождаться первой страницы грида.
2. Клик по ячейке-триггеру `category_id` (или `category_name` — одна связь) на строке выбранного месяца и категории → переход на `REF-2` с параметрами `month`, `category_id` из строки.
3. Клик по ячейке-триггеру `order_id` → переход на `REF-3` с параметром `order_id`.
4. Browser Back → экран `REF-2` с теми же параметрами, сортировкой и `offset`.
5. Browser Back → экран `REF-1` с теми же параметрами, сортировкой и `offset`.
6. Breadcrumb на шаге 3 показывает три уровня и ведёт на те же состояния, что Back.

Глубина `path` ≤ 5 (`ARCHITECTURE.md` §5); в сценарии используются 3 уровня.

Выполнение сценария — S8. Предусловие: связи `revision_link` созданы в S7b. S6a, S6b и S7a этот сценарий не гоняют.

### 3.3 Что не является эталоном

Типы `uuid` и `array`, ячейка `repeat('x', 50e6)`, formula-injection `=1+1`, тяжёлый join без индекса — это не колонки трёх отчётов. Их процедуры живут в S3b / S9 / S13 и ссылаются на этот документ только за протоколом измерения (память, p95, отмена).

---

## 4. Три эталонных отчёта

Определения достаточно полны, чтобы S4b собрал те же отчёты API-тестом (носители S6a/S6b, §4.5) и чтобы автор в S7a создал канон через UI без правки `web/` и без деплоя (`plan.md` S7a: «`ACCEPTANCE.md` п.1 через UI»). Блоки `revision_link` и колонки с `is_link_trigger=да` ниже — целевое состояние **после S7b** (`plan.md` S7b: редактор связей). S7a создаёт три отчёта **без** связей. Drill по ним — S8. Точный JSON `chart_config` и ASCII-макет экрана — `docs/SCREENS.md` (S1a); ниже — обязательные поля, без которых seal запрещён.

Общие правила всех трёх:

- Один statement, корень `SELECT` (допустим `WITH … SELECT`). Плейсхолдеры только `:name` (`ARCHITECTURE.md` §4.1).
- Явные уникальные алиасы всех выходных колонок (`ARCHITECTURE.md` §4.3).
- `sort_contract` с direction, `nulls` и `tie_breaker`; tie-breaker — ровно все колонки `key_columns`, каждая из них `sortable` (`ARCHITECTURE.md` §4.3; `docs/AUTHORING.md` §9; seal без этого — понятная ошибка, `plan.md` S7a).
- `sensitivity` параметров в v1 только `none` (`ARCHITECTURE.md` §3.2).
- `visualization` = `table`. У `REF-1` дополнительно заполняется `chart_config` (столбики), чтобы S6b мог включить график без нового отчёта.
- `export_allowed` = true. `budget` и `export_budget` — по §7.7; для экземпляра на `northwind_1m` у `REF-3` `export_budget.row_cap = 200000` (`plan.md` S9).
- Папка каталога: `Northwind`.

### 4.1 REF-1 — `sales_by_month_category`

- **title:** Продажи по месяцам и категориям
- **slug:** `sales_by_month_category`
- **connection:** `conn_nw` (API S4b к S6a; UI S7a)
- **Назначение:** корень drill; агрегат по месяцу и категории. Не носитель UX-5 (строк мало).

Параметры (`revision_parameter`):

| `name` | `pg_type` | `ui_type` | `required` | `default_value` |
|---|---|---|---|---|
| `from_date` | `date` | date | да | `1996-07-01` |
| `to_date` | `date` | date | да | `1998-06-01` |

Канон Northwind покрывает заказы примерно с 1996-07-04 по 1998-05-06. После сдвига дат в S0c автор (или журнал S0c) подставляет `min(order_date)` и `max(order_date)+1 day` размноженной базы в экземпляры `_100k` / `_1m`. На каноне дефолты из таблицы обязательны, чтобы открытие из каталога не требовало ручного ввода.

`key_columns`: `month`, `category_id`.

`sort_contract` (порядок, seal обязателен):

1. `{column: month, direction: asc, nulls: last, tie_breaker: true}`
2. `{column: category_id, direction: asc, nulls: last, tie_breaker: true}`

Обе колонки входят в `key_columns`, поэтому обе — tie-breaker: seal требует
отметку на каждой ключевой колонке, не только на последней.

Эскиз SQL (имена таблиц и колонок — как в `pthom/northwind_psql`):

```sql
SELECT
  date_trunc('month', o.order_date)::date AS month,
  c.category_id AS category_id,
  c.category_name AS category_name,
  SUM(od.quantity)::integer AS units,
  SUM(od.unit_price * od.quantity * (1 - od.discount))::numeric(14,2) AS sales_amount,
  COUNT(DISTINCT o.order_id)::integer AS order_count
FROM orders AS o
JOIN order_details AS od ON od.order_id = o.order_id
JOIN products AS p ON p.product_id = od.product_id
JOIN categories AS c ON c.category_id = p.category_id
WHERE o.order_date >= :from_date
  AND o.order_date < :to_date
GROUP BY 1, 2, 3
```

Колонки после preview (автор правит label/format/visible/sortable/sensitivity; имена и типы захватываются из курсора):

| `name` | `pg_type` (ожидание) | `label` | `sortable` | `is_link_trigger` | `sensitivity` |
|---|---|---|---|---|---|
| `month` | `date` | Месяц | да | нет | `none` |
| `category_id` | `smallint` | Код категории | да | **да** | `none` |
| `category_name` | `varchar` | Категория | да | нет | `none` |
| `units` | `integer` | Штук | да | нет | `none` |
| `sales_amount` | `numeric` | Сумма продаж | да | нет | `none` |
| `order_count` | `integer` | Заказов | да | нет | `none` |

`revision_link` (одна связь):

| поле | значение |
|---|---|
| `trigger_column` | `category_id` |
| `target` | `REF-2` (`orders_by_month_category` на той же базе) |
| `label` | Заказы за месяц по категории |
| `mode` | `navigate` |
| `mapping` | `{"month": "month", "category_id": "category_id"}` — ключ = имя параметра цели, значение = колонка источника (`API.md`, `LinkSpec`) |
| `target_param_contract_hash` | hash контракта параметров опубликованной цели на момент seal источника (`ARCHITECTURE.md` §3.2, §5) |

`chart_config` для S6b (API-фикстура) и S7a (форма автора), ровно по закрытой схеме API Presentation:

```json
{"type": "bar", "x": "month", "y": "sales_amount", "series": "category_name", "stacked": false}
```

REF-1 и его масштабная копия сохраняют этот config при `visualization=table`;
REF-2/REF-3 и их копии имеют `chart_config=null`. В API-фикстуре REF-1
`month.format={"kind":"date"}`, `sales_amount.format={"kind":"number","decimals":2}`;
остальные formats допускают null. Никаких дополнительных ECharts keys.

### 4.2 REF-2 — `orders_by_month_category`

- **title:** Заказы за месяц по категории
- **slug:** `orders_by_month_category`
- **Назначение:** второй уровень drill; носитель колонки `pii` для UX-6 / S8 / S9.

Параметры:

| `name` | `pg_type` | `ui_type` | `required` | `default_value` |
|---|---|---|---|---|
| `month` | `date` | date | да | `1997-07-01` |
| `category_id` | `smallint` | number | да | `1` |

Дефолты нужны, чтобы отчёт открывался из каталога. После S0c в журнал заносится фактическая пара `(month, category_id)` с наибольшим числом заказов на `northwind_100k` (для осмысленного грида). На функциональном прогоне drill подставляет значения из строки `REF-1` и дефолты не используются.

`key_columns`: `order_id`.

`sort_contract`:

1. `{column: order_date, direction: asc, nulls: last, tie_breaker: false}`
2. `{column: order_id, direction: asc, nulls: last, tie_breaker: true}`

Эскиз SQL:

```sql
SELECT
  o.order_id AS order_id,
  o.order_date AS order_date,
  o.customer_id AS customer_id,
  o.ship_name AS ship_name,
  o.ship_country AS ship_country,
  o.freight AS freight,
  SUM(od.unit_price * od.quantity * (1 - od.discount))::numeric(14,2) AS order_sales
FROM orders AS o
JOIN order_details AS od ON od.order_id = o.order_id
JOIN products AS p ON p.product_id = od.product_id
WHERE date_trunc('month', o.order_date)::date = :month
  AND p.category_id = :category_id
GROUP BY
  o.order_id, o.order_date, o.customer_id, o.ship_name, o.ship_country, o.freight
```

Колонки:

| `name` | `label` | `sortable` | `is_link_trigger` | `sensitivity` |
|---|---|---|---|---|
| `order_id` | Заказ | да | **да** | `none` |
| `order_date` | Дата | да | нет | `none` |
| `customer_id` | Клиент | да | нет | `none` |
| `ship_name` | Грузополучатель | нет | **нет** (запрещено: `pii`) | **`pii`** |
| `ship_country` | Страна | да | нет | `none` |
| `freight` | Фрахт | да | нет | `none` |
| `order_sales` | Сумма | да | нет | `none` |

`revision_link`: `trigger_column = order_id` → `REF-3`, `mapping = {"order_id": "order_id"}`, `mode = navigate`, `label` = «Строки заказа».

Колонка `ship_name` с `sensitivity=pii` не предлагается как триггер (`plan.md` S8; `ARCHITECTURE.md` §7). Viewer без `can_view_pii` видит её замаскированной и в гриде, и в CSV (единая disclosure policy, `ARCHITECTURE.md` §7).

### 4.3 REF-3 — `order_lines`

- **title:** Строки заказа
- **slug:** `order_lines`
- **Назначение:** третий уровень drill **и** носитель UX-5 / UI-1 / UI-7 / UX-6 на масштабных базах. Параметр `order_id` **необязательный**: drill его заполняет; пустое значение = все строки `order_details` (на `northwind_100k` это 101 285 строк).

Параметры:

| `name` | `pg_type` | `ui_type` | `required` | `default_value` |
|---|---|---|---|---|
| `order_id` | `integer` | number | нет | NULL |

`key_columns`: `order_id`, `product_id` (композитный ключ `order_details`).

`sort_contract` (порядок совпадает с PK `order_details (order_id, product_id)` канона; после S0c тип ключа расширен до `integer`, состав тот же):

1. `{column: order_id, direction: asc, nulls: last, tie_breaker: true}`
2. `{column: product_id, direction: asc, nulls: last, tie_breaker: true}`

Это **index-aligned** дефолт. Обёртка `ARCHITECTURE.md` §4.2 накладывает `ORDER BY <sort_contract> LIMIT :cap+1 OFFSET :off` снаружи `bind_sql`; совпадение с PK — предусловие независимости масштаба `M-FIRST` (§7.6). Для замера первой страницы дефолтный порядок эталона на неключевую колонку менять нельзя. Сверка 2026-09-11: менять §4.3 не пришлось — контракт уже был `(order_id, product_id)` ASC.

Эскиз SQL:

```sql
SELECT
  od.order_id AS order_id,
  od.product_id AS product_id,
  p.product_name AS product_name,
  c.category_name AS category_name,
  od.unit_price AS unit_price,
  od.quantity AS quantity,
  od.discount AS discount,
  (od.unit_price * od.quantity * (1 - od.discount))::numeric(14,2) AS line_amount
FROM order_details AS od
JOIN products AS p ON p.product_id = od.product_id
JOIN categories AS c ON c.category_id = p.category_id
WHERE od.order_id = COALESCE(:order_id, od.order_id)
```

Колонки: все `sensitivity=none`, `is_link_trigger=false` (лист графа). `sortable=true` для `order_id`, `product_id`, `product_name`, `quantity`, `line_amount`; остальные по усмотрению автора. `order_id` и `product_id` — ключевые и tie-breaker, без `sortable` seal их не примет.

Связей нет.

### 4.4 Инварианты seal и кто создаёт связи

Инварианты seal (API S4b и UI S7a; связей не требуют):

- Preview хотя бы раз успешен; колонки захвачены; дубликаты алиасов отсутствуют (иначе `sql_rejected` с именем колонки, `plan.md` S4a).
- `sort_contract` заполнен; tie-breaker отмечены ровно все `key_columns`, и каждая из них `sortable`. Seal без этого — ошибка с понятным текстом (`plan.md` S7a; `docs/AUTHORING.md` §9).
- Эвристика уникальности `key_columns` на preview-выборке может предупредить; это не блокер (`ARCHITECTURE.md` §4.3).

S7a (UI автора) **не** создаёт `draft_link` / `revision_link` и не открывает редактор связей (его ещё нет: `plan.md` S7b). До S7b у эталонов `is_link_trigger=false`, связей нет. Seal и publish трёх отчётов от связей не зависят. Колонки с `is_link_trigger=да` и блоки `revision_link` в §4.1–§4.2 — целевое состояние после S7b.

S7b (редактор связей, `plan.md` S7b):

1. Цели уже sealed и published (нужен `param_contract_hash`): порядок `REF-3`, затем `REF-2`.
2. На draft источника автор создаёт связь по таблицам §4.1–§4.2 (`trigger_column`, `target`, `mapping`, `label`, `mode`). Несовместимая цель показывается как ошибка **до** seal (`plan.md` S7b).
3. Seal источника копирует `draft_link` → `revision_link` (`ARCHITECTURE.md` §3.2); `is_link_trigger` на триггере становится да. Затем publish источника. Итог: `REF-1` → `REF-2` → `REF-3`.
4. Публикация цели с новым `param_contract_hash` при живом опубликованном источнике → 409 с перечнем источников. API умеет это с S4b; сценарий на эталонах — S8 (`plan.md` S8).

Drill по этим связям — S8, не S7a и не S7b. API `draft_link` как ребёнок draft существует с S4a (`ARCHITECTURE.md` §3.2); это не замена UI-доказательства S7b и не требование S6a/S6b/S7a.

### 4.5 Экземпляры на ×100k и ×1M и кто их создаёт

Порядок плана: S4b → S6a → S6b → S7a → S7b → S8 (`plan.md` рёбра и серийный порядок). Интерфейс автора (S7a) во время S6a/S6b ещё не существует. Редактор связей (S7b) во время S7a ещё не существует. Носители S6a/S6b поэтому **не** создаются через UI S7a и **не** несут связей.

| слайс | как появляются эталоны | этот слайс явно не делает |
|---|---|---|
| S6a, S6b | `acc_author` (или pytest от его имени) создаёт канон `REF-1`…`REF-3` и масштабные копии ниже **через API S4b**: draft → preview → колонки / `sort_contract` / `chart_config` у `REF-1` → seal → publish → `report_acl` по §5.2. Тела запросов — `docs/API.md` (S1a). **Без** `draft_link` / `revision_link`. Экран `/authoring` не требуется. | UI автора; связи; drill; CSV |
| S7a | Автор создаёт три канонических отчёта на `conn_nw` **через UI без связей** (`plan.md` S7a: «`ACCEPTANCE.md` п.1 через UI»). Доказательство UX-1 / UI-9, не подготовка носителей S6a/S6b. | редактор связей; drill; CSV |
| S7b | Автор в редакторе связей создаёт `REF-1`→`REF-2` и `REF-2`→`REF-3` по §4.1–§4.2, seal/publish источников. | drill-переход (S8); порог UX-1 |
| S8 и далее | Drill (S8) и экспорт (S9) идут по published-ревизиям с SQL §4. Копии `_100k` / `_1m` S7a не пересоздаёт: S9/S13 используют API-копии. Связи на каноне — из S7b. | — |

Конфликт slug. API-фикстуры S6a занимают канонические slug на `conn_nw`.
Retire сохраняет report и unique slug, поэтому не освобождает имя для create.
В S7a автор создаёт эквиваленты с суффиксом `_ui` (тот же SQL, параметры,
`sort_contract`, **без связей**); это записывается в журнал S7a. После S7a
каноном UX-1 и последующего drill становятся `_ui`; связи S7b указывают
именно на эти три отчёта. Масштабные API-копии сохраняются.

| slug | connection | чем отличается | кто создаёт к первому замеру |
|---|---|---|---|
| `sales_by_month_category` | `conn_nw` | канон до S7a | API S4b к S6a |
| `orders_by_month_category` | `conn_nw` | канон | то же |
| `order_lines` | `conn_nw` | канон | то же |
| `sales_by_month_category_ui`, `orders_by_month_category_ui`, `order_lines_ui` | `conn_nw` | канон с S7a, эквивалент REF-1…REF-3 | Только UI S7a; связи между ними — UI S7b |
| `sales_by_month_category_100k` | `conn_nw_100k` | даты по min/max S0c; **без** связей (масштабный drill не эталон) | API S4b к S6a |
| `orders_by_month_category_100k` | `conn_nw_100k` | то же | API S4b к S6a |
| `order_lines_100k` | `conn_nw_100k` | то же SQL; носитель UX-5, UI-1, `M-FIRST` ×100k | API S4b к S6a |
| `order_lines_1m` | `conn_nw_1m` | `export_budget.row_cap = 200000`; носитель UX-6 / S9 / S13 / `M-POOL` и `M-FIRST` ×1M (§7.6) | API S4b не позже первого замера, который на него ссылается (S9 для экспорта; S13 для независимости масштаба и `M-POOL`) |

SQL-текст копий совпадает с каноном (до подстановки дат в дефолтах `REF-1`). Смешивать базы в одном drill-графе нельзя: `REF-1_100k` ссылается на `REF-2_100k`, не на канон.

В процедурах ниже «`REF-3` на ×100k» = slug `order_lines_100k`; «`REF-3` на ×1M» = slug `order_lines_1m`.

---

## 5. Роли и матрица прав приёмки

Три роли продукта: `admin` / `author` / `viewer` (`ARCHITECTURE.md` §0.7, §3.1). `role=admin` открывает `/admin/*` и журнал `run`; он **не** подменяет `report_acl` и `connection_acl` на запуске отчёта (иначе UX-8 нельзя доказать). Автор — привилегированный data principal на подключениях с `can_use` (`ARCHITECTURE.md` §7).

### 5.1 Учётные записи прогона

Пароли — только в секрет-хранилище прогона, в этот документ не входят. Логины фиксированы, чтобы Playwright и pytest ссылались на одни имена.

| login | `app_user.role` | зачем |
|---|---|---|
| `acc_admin` | `admin` | пользователи, подключения, grant audit, журнал, ACL |
| `acc_author` | `author` | создание/seal/publish эталонов, preview, экспорт с маскированием pii |
| `acc_viewer` | `viewer` | каталог, drill, URL; **без** `can_export` и **без** `can_view_pii` |
| `acc_exporter` | `viewer` | успешный CSV (есть `can_export`, нет `can_view_pii`) |
| `acc_pii` | `viewer` | контроль disclosure: `can_view` + `can_view_pii` + `can_export` |
| `acc_editor` | `author` | `can_edit` без `can_publish` — 403 на publish (`plan.md` S4b) |

`acc_editor` не обязан существовать до S4b; `acc_exporter` и `acc_pii` — с первого прогона экспорта (S9); остальные — с первого UI-прогона каталога или экрана отчёта (S5b/S6a).

### 5.2 Матрица `report_acl` на эталонах (канон и копии)

Просмотр и запуск опубликованного отчёта = `can_view`. Preview = `can_edit` + `connection_acl.can_use`. Знак «+» = true, «−» = false.

| principal | `can_view` | `can_view_pii` | `can_export` | `can_edit` | `can_publish` | `can_manage_acl` |
|---|---|---|---|---|---|---|
| `acc_admin` | + | + | + | + | + | + |
| `acc_author` | + | − | + | + | + | + |
| `acc_viewer` | + | − | − | − | − | − |
| `acc_exporter` | + | − | + | − | − | − |
| `acc_pii` | + | + | + | − | − | − |
| `acc_editor` | + | − | − | + | − | − |
| роль `viewer` как субъект | не используется: права именные, чтобы негативные тесты не зависели от дефолта роли | | | | | |

Инварианты, которые матрица должна демонстрировать (`ARCHITECTURE.md` §3.1): `can_edit` не даёт `can_publish`; viewer без публикации не видит draft; `can_export` отдельно от `can_view`.

### 5.3 Матрица `connection_acl.can_use`

| principal | `conn_nw` | `conn_nw_100k` | `conn_nw_1m` |
|---|---|---|---|
| `acc_admin` | + | + | + |
| `acc_author` | + | + | + |
| `acc_editor` | + | − | − |
| `acc_viewer` / `acc_exporter` / `acc_pii` | − | − | − |

Viewer запускает **published** без `can_use` (guard §4.2: `can_view` + published-ревизия). Preview и смена подключения — только с `can_use`. S2c проверяет зависимость connection ACL; HTTP save/preview с отказом 403 и положительным контролем проверяется в S4a.

### 5.4 Админка

| действие | `acc_admin` | любой `author` / `viewer` |
|---|---|---|
| `/admin/users`, `/admin/connections`, `/admin/runs`, `/admin/extensions` | 200 | 403, пункт меню скрыт (`plan.md` S10) |
| создание viewer и подключения, первый запуск виден в журнале | pass S10 | — |
| вкладка «Спросить» | скрыта при `extension.enabled=false`; при `enabled` без сервиса маршрут `/api/ext/...` → 503, остальной продукт работает (`plan.md` S10, `ARCHITECTURE.md` §9) | то же |

### 5.5 Шаблон негативной проверки ACL

Порядок guard (`ARCHITECTURE.md` §4.2 шаг 1): сессия (не revoked, не idle-expired) → **CSRF** → пользователь → `report_acl` → published-ревизия. CSRF проверяется **раньше** ACL. Ответ 403 без валидного CSRF **не** доказывает отсутствие или наличие `can_export` / `can_view` / `can_publish` / `can_use` и не доказывает отказ drill-target.

Для каждой негативной проверки права (POST UX-2, UX-3, UX-6 без `can_export`, UX-8, UI-6 «нет прав»):

1. **Контроль (+).** Та же операция, principal **с** проверяемым правом, валидная сессия, **валидный CSRF-токен этой сессии**, то же тело и заголовки → успех (2xx или поток данных). Без этого контроля негатив не засчитывается.
2. **Негатив (−).** Изменить **только** проверяемое право (другой login из §5.1 без флага, либо снять флаг у того же principal и получить новую сессию). Сессия валидна, CSRF валиден (токен этой сессии), тело то же. Ожидание: HTTP 403, `error_class=denied`, строк / файла цели нет.
3. **CSRF отдельно** (`plan.md` S2b). Та же операция при сессии **с** правом, без CSRF-токена или с токеном чужой сессии → 403. Этот 403 в шаг 2 не идёт.

GET без CSRF (безопасный метод) — шаг 3 не применяется; шаги 1–2 остаются. Cookie сессии сама по себе не заменяет шаг 1 и валидный CSRF на изменяющем запросе.

---

## 6. Железо

Записывается отдельно по машинам. Пороги p95 первой страницы — разные; пороги памяти, отмены, пула, shutdown и установки — одинаковые (их задал `plan.md`, они не зависят от CPU).

### 6.1 Windows (рабочая машина разработки)

Снимок 2026-09-11, эта машина:

| поле | значение |
|---|---|
| производитель / модель | HUAWEI / FLMH-XX |
| CPU | Intel Core Ultra 5 125H, 14 ядер / 18 потоков, MaxClockSpeed 3600 МГц |
| RAM | 16 666 390 528 байт ≈ 15,52 GiB (класс 16 GB) |
| диск | SSD NVMe, 512 110 190 592 байт (класс 512 GB) |
| ОС | Windows 11 Home Single Language, 10.0.26200 (DisplayVersion 25H2), 64-bit |
| Python на момент снимка | 3.13.7 |
| Node на момент снимка | 22.20.0 — **не** baseline продукта |
| PostgreSQL на момент снимка | `psql` не в PATH; служба EDB 16.15 ставится в S0b |

Продуктовый baseline (ADR-001 §«Стек», `plan.md` S0a/S14b): Python 3.13, Node **24** LTS, PostgreSQL 16.15. Снимок toolchain не ослабляет prerequisites §8: часы установки не стартуют, пока Node не 24 и PostgreSQL 16 не принимает соединения.

### 6.2 iMac (чистые прогоны и RC)

Уточнено по SSH-замерам S0b от 2026-09-11, сохранённым в `env/README.md` (раздел «Железо iMac»): `sysctl -n machdep.cpu.brand_string`, `sysctl -n hw.memsize` и версия macOS. Это уточнение железа, не пересмотр порогов.

| поле | значение |
|---|---|
| ОС | macOS 13.7.8 |
| архит. | x86_64 |
| CPU | Intel(R) Core(TM) i5-7500 CPU @ 3.40GHz |
| RAM | 8 589 934 592 байт = 8 GiB |
| PostgreSQL | Postgres.app 16.15 (ADR-001: macOS 10.15+ поддерживается) |
| Docker / Homebrew PG | не используются (`ARCHITECTURE.md` §0.5) |

RC (`plan.md` S15) гоняется **на iMac**. Если p95 на iMac не проходит свой порог §7.6 — пункт UI-7 fail, даже если Windows pass.

---

## 7. Протокол измерений

Общее (`plan.md` S0a; sol, проход 3, дефект 20): железо §6, объём ×100k и/или ×1M, 3 прогона warm-up, p95 из 20 повторов, вариативность ±15 %, baseline RSS процесса api до нагрузки.

### 7.1 Что измеряем как «процесс api»

Один OS-процесс, который слушает HTTP API (uvicorn / `sqlplus-api`). При нескольких воркерах — тот воркер, который обслуживает измеряемый запрос; для v1 приёмка требует **один** воркер, иначе RSS неоднозначен. Браузер, Playwright, `postgres.exe` / Postgres.app в baseline **не** входят.

### 7.2 RSS: как мерить (`M-MEM-VIEW`, `M-MEM-EXPORT`)

Один способ на обеих ОС: `psutil.Process(pid).memory_info().rss` (байты). На Windows это Working Set, на macOS — resident. Другие счётчики (`PrivateBytes`, `tasklist`, Activity Monitor) не смешиваются с этим протоколом.

Baseline:

1. Api запущен, `GET /health/ready` → 200, активных `run` со `status=running` нет.
2. Пять выборок RSS с интервалом 1 с; `baseline` = медиана пяти.
3. Нагрузка (ячейка 50e6 или экспорт — по пункту).
4. Во время нагрузки RSS сэмплируется не реже 2 раз в секунду; `peak` = максимум.
5. После терминального `run.status` ещё три выборки (хвост освобождения не обязан вернуться к baseline в этом же пункте).

Пороги (байты, не мегабайты с десятичной приставкой):

| id | нагрузка | порог | источник |
|---|---|---|---|
| `M-MEM-VIEW` | ячейка `repeat('x', 50e6)` при view/preview, срабатывает `cell_cap` | `peak ≤ baseline + 150 × 1024 × 1024` | `plan.md` S3b («baseline + 150 МБ»); полезная нагрузка 50e6 — `ARCHITECTURE.md` §12 |
| `M-MEM-EXPORT` | CSV `REF-3` на ×1M с `export_budget.row_cap=200000` | `peak ≤ baseline + 100 × 1024 × 1024` | `plan.md` S9 («baseline + 100 МБ») |

150 МБ и 100 МБ переводятся в MiB (× 1024²), потому что RSS считается страницами. Полезный размер ячейки остаётся 50 × 10^6 байт, как в §12.

Pass, если неравенство верно **и** ответ не содержит сырых 50e6 символов (ячейка обрезана до `cell_cap` с маркером `…[truncated]`, `ARCHITECTURE.md` §4.2).

S1b4 сохранил порог: server-side wire bound до psycopg дал RSS delta
0.9258 MiB на Windows и 1.1445 MiB на iMac, тогда как raw adaptation дала
143.7812/143.8984 MiB. Поэтому pass дополнительно требует отдельный descriptor
и type-specific SQL bound variable-width values до driver; post-adaptation
обрезка сама по себе `M-MEM-VIEW` не доказывает.

### 7.3 Отмена (`M-CANCEL`)

Источник порога 5 с: `plan.md` S3b, согласованный с этим протоколом в S1aR.
S1b3 подтвердил ASGI-over-socket path на обеих машинах: p95 от disconnect до
очистки 27.3578 ms на Windows и 11.8627 ms на iMac. Проверяются прекращение
statement, отсутствие транзакции и повторное использование того же пула. В
PostgreSQL `pg_stat_activity.query` хранит последний command; у named cursor
active command может быть `FETCH FORWARD ... FROM "<cursor>"`, а после
`cancel` + `ROLLBACK` pooled backend может остаться с `query='ROLLBACK'` или
текстом отменённого command. Пустой `query` или исчезновение pid не требуются.

1. Запустить запрос, который живёт заведомо дольше 5 с (`pg_sleep` в бюджете не запрещён, `ARCHITECTURE.md` §4.1; либо тяжёлый SELECT).
2. Дать named cursor уникальное имя, связанное с `trace_id`, и зафиксировать
   это имя вместе с backend `pid`. В `pg_stat_activity`: `state` в (`active`,
   `fastpath function call`), `xact_start IS NOT NULL`; `query` может быть
   исходным statement или `FETCH ... FROM "<cursor>"`.
3. Разорвать HTTP-клиент (обрыв сокета, не корректный abort с телом).
4. С этого момента засечь время до трёх условий **одновременно**:
   1. **Прекращение активного выполнения отменяемого запроса.** Этот `pid` либо
      отсутствует, либо больше не active для записанного cursor name/statement.
      Текст после cleanup любой (`ROLLBACK`, отменённый SQL, следующий
      `SELECT`) и на pass/fail не влияет.
   2. **Нет открытой транзакции.** Если pid ещё есть: `xact_start IS NULL` и `state` не из семейства `idle in transaction`.
   3. **Повторное использование соединения.** Следующий короткий запрос **того же целевого пула** (`connection_id` отменённого запуска: preview или `kind=view` эталона на этом подключении с дефолтным бюджетом) завершается успехом без рестарта процесса api. `GET /health/ready` **не** является этой проверкой: он смотрит пул `assist` (`ARCHITECTURE.md` §10), а не пул цели. Совпадение pid до и после не обязательно и не запрещено.
5. `run.status=cancelled` (не `failed`, не `aborted`).

Порог: условия 4.1–4.3 истинны за ≤ 5 с от шага 3; шаг 5 выполнен. Источник 5 с — `plan.md` S3b.

Не fail: pid остался в `pg_stat_activity` (пул держит backend); `query` не пустой; `query='ROLLBACK'`.
Fail: через 5 с отменяемый statement всё ещё `state='active'`; либо открыта транзакция (`idle in transaction` / `xact_start IS NOT NULL`); либо пул не обслуживает следующий запрос без рестарта процесса.

`ARCHITECTURE.md` §4.2 шаг 4: «соединение возвращается в пул чистым» = нет
открытой транзакции и соединение пригодно к выдаче. Production watcher вызывает
`await connection.cancel_safe()`; синхронный `cancel()` не является этим
Windows-compatible control.

### 7.4 Пул после серии таймаутов (`M-POOL`)

Источник: `plan.md` S13 («серия таймаутов → пул восстанавливается ≤ 10 с»; нагрузка на ×1M). Пул — **на подключение** (`ARCHITECTURE.md` §4.2 шаг 4: «соединение из пула подключения»), не общий на процесс api.

Инвариант: **один и тот же `connection_id`** у всех десяти таймаутов и у контрольного короткого запроса. Смена подключения — не эта процедура. В частности, таймауты на `conn_nw_1m` и контроль на `conn_nw` / `REF-1` / `northwind` **не** доказывают восстановление нагруженного пула: это другой пул.

Процедура S13:

1. Подключение: `conn_nw_1m` (`dbname=northwind_1m`). Зафиксировать его `connection.id` — далее `C`. Все запуски шагов 2–3 идут с `run.connection_id = C`.
2. Десять последовательных запусков через `C`: `timeout_ms=100` (тот же приём, что DoD S3b) на запросе, который на этой базе не укладывается в 100 мс (тяжёлый join без индекса — тот же класс, что `plan.md` S13 «тяжёлый join без индекса → timeout», либо эквивалент). Каждый обязан завершиться `error_class=timeout`.
3. Сразу после терминального статуса десятого — контрольный короткий запрос **через тот же `C`**: published `order_lines_1m` (`REF-3` на ×1M) с `order_id` = существующий ключ (результат ≥ 1 и ≤ `row_cap` строк), дефолтный view-бюджет. Не `REF-1`, не `conn_nw`, не `northwind`, не `conn_nw_100k`.
4. `recover_s` = стенка от `finished_at` десятого таймаута до `status=succeeded` контроля. Контроль обязан завершиться успехом **через пул `C`**, без рестарта процесса api.

Порог: все одиннадцать `run.connection_id` равны `C`; контроль `succeeded`; `recover_s ≤ 10`. Источник 10 с — `plan.md` S13.

Fail: хотя бы один из одиннадцати запусков имеет другой `connection_id`; либо через 10 с запрос через `C` не `succeeded`; либо api перезапускали между шагами 2 и 3.

### 7.5 Graceful shutdown (`M-SHUTDOWN`)

Источник: `plan.md` S14a («процесс завершился ≤ 35 с»); `ARCHITECTURE.md` §10: `drain_timeout` 30 с, затем `cancel`.

1. Долгий SQL `run` в статусе `running`; если X1 установлен, параллельно
   активный extension ask.
2. SIGTERM (Windows: эквивалент graceful shutdown api, не `taskkill /F`).
   Process launcher передаёт событие приложению и не разрешает uvicorn начать
   выход до завершения application-owned drain.
3. Admission атомарно закрывается: новые SQL runs и asks получают 503, а уже
   активные операции могут завершиться в течение 30 s.
4. После 30 s незавершённые SQL runs и asks отменяются; их audit rows получают
   `cancelled/cancelled`. Естественно завершившиеся outcomes сохраняются.
5. После cleanup приложение выставляет `server.should_exit=true`; `exit_s` —
   стенка от сигнала до исчезновения pid api.

Порог: `exit_s ≤ 35` с, если отмены укладываются в своё ожидание (cleanup
после cancel — до 4 с); outstanding run/ask после drain имеет
`status=cancelled`; 503 на новой операции наблюдается, пока process ещё жив.

35 с = drain 30 с + запас на cancel и выход; число 35 задано планом, 30 — архитектурой.

Пределы вне порога (решение владельца 2026-11-01, контракт под код):

- Жёсткий предел по таймаутам кода — 44 с: drain 30 с, ожидание отмены 4 с,
  `timeout_graceful_shutdown` uvicorn 4 с, затем в teardown lifespan ещё одно
  ожидание отмены 4 с, пулы целей 1 с и пул `assist` 1 с. Его достигает
  только отмена, которая не уложилась в ожидание: выход её не ждёт, run
  остаётся `running`, и его закрывает reaper (`EXEC_PIPELINE.md` §9.2,
  §11.3). Шаги без таймаута — тик uvicorn, teardown `asyncio.run`, выход
  интерпретатора — в 44 с не входят.
- systemd добивает группу процессов SIGKILL через `TimeoutStopSec=60` (44 с
  и запас 16 с на шаги без таймаута; `deploy/systemd/sqlplus.service`). Это
  предохранитель процесса, а не окно drain.

### 7.6 Первая страница (`M-FIRST`) — UI-7, DoD S6b

**Носитель ×100k:** `order_lines_100k` (`REF-3` на `northwind_100k`), параметр `order_id` пустой (101 285 потенциальных строк). **Носитель ×1M** (независимость масштаба ниже): `order_lines_1m`, тот же параметр (1 002 075 потенциальных строк). Сессия `acc_viewer` уже установлена **до** замера (логин не входит в интервал). Фикстуры — API S4b (§4.5), не UI S7a.

**Клиентский интервал.** Playwright: старт — `page.goto` URL отчёта (со всеми query, которые кладёт UI-2); стоп — первая ячейка данных грида видима (не шапка, не скелетон, не пустое состояние). Таймер — `monotonic` Playwright, миллисекунды. Не PerformanceNavigationTiming целиком: в него попал бы parse HTML оболочки.

**Серверный интервал.** `run.duration_ms` первого `kind=view` с `offset=0`, который грид выдал на этот URL. Это время конвейера `ARCHITECTURE.md` §4.2 до завершения этого запуска (курсор, сериализация блока, terminal-update), без отрисовки. При потоковой выдаче (§4.2 шаг 5: «Ответ стримится») первые строки могут отрисоваться **до** конца `duration_ms`; поэтому серверный интервал **не** обязан быть ≤ клиентского. Отдельная метрика «до первого chunk» в v1 не вводится: абсолютные пороги клиента и сервера независимы.

Warm-up: 3 прогона по той же процедуре, результаты **отбрасываются**. Затем 20 прогонов. Между прогонами дожидаться терминального `run.status` и отсутствия очереди.

p95: вариационный ряд из 20 по возрастанию, nearest-rank, элемент с 1-based индексом `ceil(0.95 × 20) = 19` (то есть 19-е значение). Отдельный p95 для клиента и для сервера.

Вариативность ±15 % (`plan.md` S0a, DoD S13): на **первой** серии действует только абсолютный порог. На повторной (S13 vs запись S6b) pass, если новый p95 ≤ абсолютного порога **и** `|p95_new − p95_old| / p95_old ≤ 0.15`. Сравнение только same-machine, same-volume.

Серверная часть на Windows — решение владельца 2026-11-07 (S13). Под нагрузкой других сессий ряд ×100k выходил медленнее ряда ×1M, и сравнение с записью S6b мерило загрузку машины, а не код (`docs/PERF.md`, `M-FIRST` ×1M). Поэтому сервер сравнивается не с записью, а с кодом S6b (`bce9c5f`) в том же окне: оба дерева поднимают свою API-фикстуру на одной машине, первая страница ×100k запрашивается у них по очереди парами (S6b, HEAD, затем HEAD, S6b), серверный интервал тот же, 3 warm-up и 20 замеров на сторону. Pass, если `|p95_HEAD − p95_S6b| / p95_S6b ≤ 0.15` **и** p95_HEAD ≤ серверного порога машины. Скрипт — `web/tests/mfirst_ab.py`. Клиент по-прежнему сравнивается с записью S6b; абсолютные пороги и независимость масштаба не меняются.

Абсолютные пороги. `plan.md` и `ARCHITECTURE.md` v3 числа первой страницы не фиксируют (v3 отдал их этому документу, §8). Исторические 2 с (`archive/ARCHITECTURE_v2.md` §8, TTFB SQLPage v1) **отклонены** как порог: 2 с пропускают и корректный LIMIT одного блока, и выгрузку всех 101 285 строк в браузер, то есть не отличают UX-5.

Предложение S0a (пересмотр только в S1c с измеренными цифрами в `docs/EVIDENCE.md`):

| машина | клиент p95 | сервер p95 | обоснование |
|---|---|---|---|
| Windows §6.1 | ≤ 1000 мс | ≤ 300 мс | Первая страница — один блок грида (`cacheBlockSize` 100, §7.7) index-aligned LIMIT-запроса (`sort_contract` REF-3 = PK `order_details`, §4.3). Локальная SPA с тёплым кэшем, несколько локальных round-trip и одна отрисовка грида укладываются в 1 с на dev-машине; 1 с — классический предел непрерывного потока мысли. 300 мс сервера — запас на обёртку + курсор + сериализацию блока, не на seq scan 101k. |
| iMac §6.2 | ≤ 2000 мс | ≤ 600 мс | 8 GB делят Postgres.app + api + Chromium; коэффициент 2× к Windows. |

Клиентский и серверный пороги **независимы**: не требуется `server p95 ≤ client p95`. Каждое сравнивается со своей колонкой таблицы. Реализация со стримингом, у которой первая ячейка появляется раньше конца `run.duration_ms`, не наказывается за порядок интервалов.

**Независимость масштаба** (наблюдаемое доказательство UX-5). Та же серия `M-FIRST` на `order_lines_1m` (`REF-3` на ×1M, `order_id` пустой, 1 002 075 потенциальных строк). Pass на ×1M, если оба абсолютных порога этой машины истинны **и**

`p95_server(×1M) ≤ max(2 × p95_server(×100k), p95_server(×100k) + 50 мс)`

на той же машине. Предусловие: дефолтный `sort_contract` REF-3 index-aligned (§4.3). Слайсы: ×100k — S6b (Windows, DoD S6b) и S15 (iMac); ×1M — S13 (Windows) и S15 (iMac). S6b не обязан гонять ×1M.

Что **не** входит в UI-7: полный скан без `LIMIT` как «успех» (он обязан провалить серверный порог и/или независимость масштаба), холодный старт процесса, первый запрос после reboot ОС, логин, импорт npm.

### 7.7 Дефолтные бюджеты приёмки (предложение S0a до `EXEC_PIPELINE.md`)

S1a обязан записать дефолты в `docs/EXEC_PIPELINE.md`. До этого приёмка использует таблицу. Числа, которые **уже** назвал план, в таблице помечены «план» и не подлежат смягчению.

| бюджет | view / drill | preview | export | источник |
|---|---|---|---|---|
| `row_cap` | 500 | 200 | 200 000 | view 500 — совпадает с DoD S3b и с батчем курсора 500 (`ARCHITECTURE.md` §4.2); preview 200 — пример `ARCHITECTURE_v2.md` §6, v3 говорит «уменьшенный бюджет»; export 200 000 — `plan.md` S9 |
| `byte_cap` | 8 × 1024² | 2 × 1024² | 64 × 1024² | предложение S0a: страница 500 узких строк Northwind ≪ 8 MiB; 8 MiB ловит материализацию, не режет эталон |
| `cell_cap` | 64 × 1024 | 64 × 1024 | 64 × 1024 | `ARCHITECTURE.md` §4.2 «по умолчанию 64 KB» |
| `timeout_ms` | 5000 | 5000 | 60 000 | предложение S0a (в v1 на роли было 5 с). Тест таймаута S3b ставит **100 мс**, не этот дефолт |
| `lock_timeout` | 1000 мс | 1000 | 1000 | предложение S0a |
| `queue_timeout_ms` | 10 000 | 10 000 | 10 000 | предложение S0a; S13 гоняет очередь явно |
| `max_concurrency` на подключение | не фиксируется здесь | — | — | S13 ставит 2 для теста очереди (`plan.md` S13) |

Батч курсора: 500 строк (`ARCHITECTURE.md` §4.2). Infinite Row Model: размер блока ≤ `row_cap`; для приёмки `cacheBlockSize = 100` (меньше `row_cap`, несколько блоков на «страницу бюджета»). «Первая страница» §7.6 — первый видимый блок, не обязательно все 500 строк.

---

## 8. Протокол установки (`M-INSTALL`)

Источник порога: `plan.md` S14a «чистая установка по `DEPLOY.md` укладывается в 30 минут по протоколу S0a»; sol, дефект 20 — нужны prerequisites и исходное состояние часов. Текст `DEPLOY.md` появится в S14a; этот раздел задаёт, **что** часы имеют право включать.

### 8.1 Prerequisites (вне 30 минут)

Всё ниже установлено, в PATH, проверено **до** старта часов. Установка Python, Node, PostgreSQL, git, компилятора колёс в 30 минут **не входит**.

| требование | как понять, что готово | источник |
|---|---|---|
| PostgreSQL 16 установлен и **запущен** | принимает TCP-соединения; версия `SHOW server_version` начинается с `16.` | `plan.md` S0a, ADR-001 (dev = 16.15) |
| Python 3.13 | `python` 3.13.x | `plan.md` S0a, ADR-001 (зафиксирован 3.13) |
| Node 24 LTS | `node` 24.x | `plan.md` S0a, ADR-001 («baseline не меняется до RC») |
| git | команда доступна | подразумевается клоном |
| сеть или кэш | `uv` может поставить зависимости api, npm — зависимости web (кэш разрешён) | — |
| Docker | **не требуется** и не ставится (`ARCHITECTURE.md` §0.5) | K2 ADR-001 |

Базы `assist` / `northwind*` в prerequisites **нет**: их создание — шаги `DEPLOY.md` и входит в часы, если документ это предписывает. Размножение ×100k/×1M в 30 минут **не входит** (это S0c, минуты-часы I/O).

### 8.2 Старт часов

Оператор подтвердил таблицу §8.1. Часы стартуют в момент **первой императивной команды** раздела установки `DEPLOY.md` после чеклиста prerequisites (ожидаемо: создание роли/БД `assist`, либо `uv sync` — что документ поставит первым). Размышление над текстом, чтение README, установка Node 24 — до старта.

Репозиторий уже клонирован на машину: clone вне часов (сеть владельца не нормируется). Если `DEPLOY.md` начнёт с clone — clone внутри часов; этот контракт предпочитает clone-вне, и S14a должен написать так.

### 8.3 Стоп часов

Часы останавливаются, когда **все** условия истинны:

1. `GET /health/ready` → 200 (пул `assist` и миграции, `ARCHITECTURE.md` §10).
2. Bootstrap-admin, созданный по `DEPLOY.md` (CLI `sqlplus admin create`, `ARCHITECTURE.md` §7), входит через UI login на экран-оболочку (не 5xx, не форма логина).
3. Процесс api запущен тем способом, который описывает `DEPLOY.md` (systemd / прямой / compose-альтернатива).

Не требуется для стопа: Northwind, три эталона, Playwright, создание viewer. Это S15, отдельно от 30 минут.

Порог: стоп − старт ≤ 30 минут астрономических. Одна попытка на чистом `assist` (не «после трёх неудачных»). Fail, если оператор правил код или обходил `DEPLOY.md`.

---

## 9. UX-контракт (8 пунктов)

Нумерация = `plan.md` «п.N» = `archive/ARCHITECTURE_v1.md` §8.

### UX-1 — Автор публикует отчёт без правки общих страниц

- **plan.md:** п.1. Полное доказательство через UI — S7a. В S6a доказуема только API-половина: ревизия, созданная API S4b (§4.5), открывается экраном `/r/$slug` без правки `web/` (см. §13). Связи в этот пункт **не** входят: редактор связей — S7b, drill — S8.
- **Утверждение.** Автор публикует отчёт через интерфейс автора, без правки общих страниц frontend, без деплоя и без коммита в `web/`. Новый отчёт открывается тем же экраном `/r/$slug`.
- **Процедура S6a** (API-половина, без UI автора и без связей). Эталоны уже published через API S4b (§4.5), **без** `revision_link`. `acc_viewer` открывает `/r/sales_by_month_category`: грид с колонками §4.1, не 404 и не заглушка. Дерево `web/` не меняется этим открытием. Ячейки не обязаны быть ссылками.
- **Процедура S7a** (UI автора, **без** связей).
  1. Роль `acc_author`. Рабочее дерево `web/` зафиксировано (хеш или чистый diff относительно HEAD слайса).
  2. UI `/authoring`: создать `REF-3`, `REF-2`, `REF-1` по §4 **без** `revision_link` и без редактора связей (его ещё нет: `plan.md` S7b). SQL, параметры, preview, колонки (`is_link_trigger` остаётся false), `sort_contract`, у `REF-1` — `chart_config`, seal, publish. Разрешение конфликта slug — §4.5.
  3. Ни один файл под `web/` не изменён шагами 2.
  4. Роль `acc_viewer`: каталог показывает три title UI-созданных отчётов; открытие корневого рендерит грид с колонками §4.1, не 404 и не заглушку. Переход drill в S7a **не** выполняется.
- **S7a явно не доказывает:** создание `revision_link` (S7b), drill (S8), экспорт (S9).
- **Порог.** S6a: API-ревизия без связей открывается `/r/$slug`. S7a: три published-ревизии, созданные через UI, **без** связей; viewer видит и запускает корневой; diff `web/` пуст; seal без `sort_contract` на контрольной попытке даёт понятную ошибку и не создаёт ревизию (`plan.md` S7a).
- **Протокол.** Нет численного замера. Наблюдение UI + git diff `web/` (хеш дерева, не вывод `git status`).
- **Слайсы.** S7a (DoD «п.1 через UI», без связей); вклад S4b (publish API и фикстуры S6a), S6a (экран отчёта), UI-9. S7b не закрывает UX-1.
- **Тип.** Playwright (создание может быть ручным на RC; регресс — Playwright). Pytest на API-половину (S4b).

### UX-2 — Viewer видит только опубликованные

- **plan.md:** п.2. Каталог — S5b; экран отчёта и `POST .../run` — S6a; publish API — S4b. S5b в серийном порядке идёт до S4b: полный publish-поток в S5b не требуется.
- **Утверждение.** Viewer в каталоге и прямым URL видит только published. Draft, retired и чужой preview недоступны.
- **Процедура S5b** (каталог, без экрана отчёта). Draft `ux2_hidden` создаётся **API S4a** (UI `/authoring` ещё нет). `acc_viewer`: каталог не содержит `ux2_hidden`; поиск и `Ctrl+K` не находят. `acc_author` тот же draft в каталоге видит. Прямой `/r/$slug` и `POST .../run` в S5b не требуются (экрана отчёта нет; DoD S5b — заглушка).
- **Процедура S6a** (экран отчёта).
  1. Draft `ux2_hidden` (API; не publish) — тот же или новый.
  2. `acc_viewer` открывает `/r/ux2_hidden` → UI отказа по `403 denied` от metadata API, не пустой грид. `POST .../run` этой draft-only slug при валидных session+CSRF → `403 denied` и для viewer, и для author с `can_edit`: `/run` исполняет только published. Положительный контроль — шаг 3 на том же slug и с тем же `RunRequest` после publish; меняется только publication state. Доступ author к draft отдельно доказывает `/preview` в S4a, он не служит успешным control для `/run`.
  3. Автор публикует (API S4b, к S6a уже есть); viewer видит и запускает. Автор публикует новую ревизию: старая retired не запускается как published (viewer ходит в `published_revision_id`).
- **S5b явно не доказывает:** GET `/r/$slug`, `POST .../run`, полный publish S4b.
- **Порог.** S5b: нет утечки draft в каталоге и палитре. S6a: нет утечки draft прямым URL и POST run; после publish — виден только published. Состояние UI отказа отличимо от пустого результата (UX-7).
- **Протокол.** Нет.
- **Слайсы.** S5b (каталог), S6a (экран отчёта), S4b (API publish).
- **Тип.** Playwright + pytest.

### UX-3 — Drill только по `revision_link`; произвольный target → 403

- **plan.md:** п.3. Термин v1 `report_link` заменён на `revision_link` (`ARCHITECTURE.md` §3.2, §5).
- **Утверждение.** Переход drill выполняется, только если backend подтвердил: source revision published, target report published, `target_param_contract_hash` совпадает с текущим контрактом цели. Target и mapping берутся только из immutable link. Чужой `link_id` → `403 denied`; добавление запрещённых DTO fields `target`/`mapping` → `400 invalid_request` до execution (`API.md`, `DrillRequest`).
- **Процедура.** Предусловие: связи канона созданы в S7b (§4.4). S6a/S6b/S7a этот пункт не закрывают.
  1. `acc_viewer`, канон, сценарий §3.2 шаги 1–3: переходы `REF-1` → `REF-2` → `REF-3` успешны, `run.kind=drill`.
  2. Сначала контроль — штатный drill `REF-1` → `REF-2` с валидными session+CSRF+телом успешен. Затем изменить только `link_id` на существующую связь `REF-2` → `REF-3`, не принадлежащую source revision `REF-1`. Ожидание: `403 denied`, target не вызван (`SEC-S8-01`). Отдельно снять только target `can_view` у control principal: тот же валидный link даёт `403 denied` (`SEC-S8-02`).
  3. К успешному control request добавить `target` либо `mapping` (например `order_id` ← чужая колонка). Валидные session+CSRF; результат `400 invalid_request`, target не вызван. Это проверка DTO, а не доказательство ACL. Произвольная target slug в URL не создаёт разрешённую связь.
  4. NULL в ключе триггера → ссылка не строится (`ARCHITECTURE.md` §5). На эталонах PK NOT NULL; S8 использует отдельный fixture-SELECT с `LEFT JOIN`, дающий NULL в триггере, не ломая три эталона.
  5. Публикация новой ревизии цели с другим `param_contract_hash` при живом источнике → 409 с перечнем источников (`plan.md` S8). API-блок 409 существует с S4b; этот шаг — сценарий на эталонах.
- **Порог.** Шаг 1 pass; 2 — `403 denied`; 3 — `400 invalid_request`; 5 — 409. Ни один отрицательный case не обращается к target. Клиентская подмена URL недостаточна для успеха.
- **Протокол.** Нет.
- **Слайсы.** S8 (DoD п.3, 4). Предусловие S7b (связи). S7a связи не создаёт.
- **Тип.** Playwright (шаг 1, UI 403) + pytest (подмена тела запроса).

### UX-4 — Back и breadcrumb восстанавливаются из URL

- **plan.md:** п.4.
- **Утверждение.** URL содержит `slug`, параметры, `sort`, `offset`, `path` (стек ≤ 5). Back и breadcrumb восстанавливают фильтры, сортировку и страницу. Ссылка из адресной строки открывается коллегой при его правах (`ARCHITECTURE.md` §5; `plan.md` S8).
- **Процедура.**
  1. `acc_viewer`, `REF-1`: сменить сортировку на `sales_amount desc` (tie-breaker остаётся), прокрутить Infinite Row Model так, чтобы `offset ≠ 0`, затем drill → `REF-2` → `REF-3`.
  2. Browser Back два раза: каждый раз совпадают slug, параметры, `sort`, `offset` с состоянием до ухода (не «сброс на дефолт»).
  3. Breadcrumb на `REF-3` ведёт на те же URL, что и Back.
  4. Скопировать URL `REF-3` (с `path`). Новая вкладка / новая сессия `acc_viewer` (коллега): тот же экран. Сессия `acc_viewer` без `can_view` на этот отчёт (временно снять ACL) → отказ, не данные.
- **Порог.** После Back×2 грид `REF-1` показывает ту же сортировку и тот же блок offset. Коллега с правом видит то же. `path` не длиннее 5.
- **Протокол.** Нет численного. Сверка query-string и видимых строк.
- **Слайсы.** S8 (DoD п.3, 4); вклад UI-2 / S6a (URL без drill).
- **Тип.** Playwright.

### UX-5 — 100k строк не уезжают в браузер

- **plan.md:** п.5.
- **Утверждение.** На наборе 101 285 строк браузер не получает весь набор. Серверная пагинация + бюджеты: клиенту в каждом ответе сериализуется **не больше `row_cap` строк**. Обёртка `ARCHITECTURE.md` §4.2 берёт `LIMIT :cap+1`, чтобы сервер узнал о следующей строке; служебная строка `cap+1` **не** входит в `rows[]` и на клиент не уезжает. `plan.md` S3b: при `row_cap=500` — ровно 500 строк и `truncated`.
- **Процедура.**
  1. Носитель: `order_lines_100k` (API S4b, §4.5), `acc_viewer`, `order_id` пустой. `row_cap` view = 500 (§7.7 / `plan.md` S3b). Набор больше 500 (101 285).
  2. Pytest (S3b), `POST .../run` `kind=view`, `offset=0` (страница бюджета, не урезанный block-size грида): в ответе `len(rows) = 500` и `completeness=truncated`. `len(rows) = 501` — fail (служебная строка сериализована). `len(rows) < 500` при 101 285 доступных — fail, если не сработал другой бюджет (`byte_cap`); на узких строках Northwind `byte_cap` не должен резать раньше `row_cap`.
  3. Playwright с перехватом сети: все ответы `POST .../run` экрана `order_lines_100k`.
  4. В каждом ответе `rows.length ≤ row_cap` (при `cacheBlockSize=100`, §7.7, типично 100). Сумма `rows` по всем ответам **до** действий пользователя (первый блок) ≤ `row_cap`.
  5. Ни один ответ не содержит 101 285 строк и не содержит `row_cap+1` строк. У ответа, после которого в наборе ещё есть строки, `completeness=truncated` (Infinite Row Model, UI-1).
  6. Смена сортировки: кэш блоков сброшен, устаревшие запросы отменены (DoD S6a, перехват сети).
- **Порог.** Шаги 2–6 истинны. Память api при этом не измеряется здесь (это `M-MEM-VIEW` на 50e6-ячейке, не на 100k узких строк). Независимость масштаба `M-FIRST` на ×1M (§7.6) — дополнительное наблюдаемое следствие того же LIMIT, закрывается в S13/S15, не в S6a.
- **Протокол.** Перехват сети Playwright; pytest S3b; `row_cap` из §7.7 / ревизии.
- **Слайсы.** S6a (грид), S3b (`row_cap=500` → 500 строк и `truncated`).
- **Тип.** Playwright + pytest (S3b).

### UX-6 — CSV той же ревизии, своя политика

- **plan.md:** п.6.
- **Утверждение.** Экспорт идёт той же published-ревизии, что и view. Политика своя: `export_budget`, `can_export`, `export_allowed`, disclosure policy. Completeness стрима заранее неизвестна — клиент читает `GET /runs/{trace_id}` (`ARCHITECTURE.md` §10; sol, дефект 20).
- **Процедура.**
  1. `acc_exporter`, `order_lines_1m`, `order_id` пустой, `export_budget.row_cap=200000`. Кнопка экспорта → поток CSV.
  2. Файл: 200 000 **строк данных** (не считая заголовка); `GET /runs/{trace_id}` → `completeness=truncated`; UI показывает пометку об обрезке (`plan.md` S9).
  3. Экспорт без `can_export` по шаблону §5.5: шаг 1 этой процедуры — контроль (+). Негатив: `acc_viewer` (нет `can_export`), валидные session+CSRF, то же тело, что у успешного экспорта → 403 `denied`, файла нет. CSRF без токена при сессии `acc_exporter` проверяется отдельно (S2b / UX-8) и не является этим шагом.
  4. `acc_exporter` на `REF-2`: колонка `ship_name` (`pii`) в файле замаскирована; `acc_pii` получает незамаскированную (контроль, что маска не «сломана насовсем»).
  5. Ячейка `=1+1` (fixture S9, не колонка эталона) → в файле `'=1+1` (`ARCHITECTURE.md` §10, `plan.md` S9).
  6. `sql_hash` / `revision_id` у `run.kind=export` совпадает с published-ревизией view, не с draft.
  7. RSS api: `M-MEM-EXPORT`.
  8. Формат: UTF-8, `numeric` без экспоненты, timestamps ISO 8601 с TZ, prefix `'` для `=`, `+`, `-`, `@` (`ARCHITECTURE.md` §10). BOM — по флагу, не обязателен.
- **Порог.** Все шаги. 200 000 — число плана, не «около».
- **Протокол.** `M-MEM-EXPORT`; `GET /runs/{trace_id}`.
- **Слайсы.** S9. Стриминг — вклад S3b, не замена S9. S12 — adversarial-корпус, не первое доказательство.
- **Тип.** pytest (файл, ACL, formula, память) + Playwright (кнопка и пометка UI).

### UX-7 — Таймаут / пусто / ошибка параметра / отказ различимы

- **plan.md:** п.7. Исходные четыре состояния v1 на экране отчёта — S6a. Расширенный набор честных состояний — UI-6 / S6b.
- **Утверждение.** Четыре исхода не маскируются друг под друга: timeout не выглядит как пустая таблица; пустой результат не выглядит как ошибка; неверный параметр называет имя; отказ — не «нет строк».
- **Процедура S6a** (четыре исхода v1 на `/r/$slug`, **без** drill и **без** экспорта).
  1. **Пусто.** `acc_viewer`, `REF-1`, `from_date=1900-01-01`, `to_date=1900-01-02`. `completeness=complete_empty` или эквивалент «0 строк, не ошибка». Нет `error_class`.
  2. **Таймаут.** `POST .../run` с `timeout_ms=100` на заведомо более медленном запросе (инфраструктура S3b: соединение с искусственным `statement_timeout` или эквивалент). UI-состояние timeout; `error_class=timeout`; не пустой грид. UI preview автора (S7a) не требуется.
  3. **Ошибка параметра.** `REF-2`, `category_id=abc` (не int) или отсутствующий required. `error_class=invalid_parameter`, в теле есть имя параметра, HTTP 400 (`ARCHITECTURE.md` §4.2).
  4. **Отказ.** По шаблону §5.5: slug без `can_view` или UX-2 draft. Контроль с правом успешен; негатив — валидные session+CSRF, `error_class=denied`, HTTP 403, не пустой грид. Подмена drill-target **не** входит в S6a (UX-3 / S8).
- **S6a явно не доказывает:** drill `denied` (S8), `queue_timeout` (S6b фикстура / нагрузка S13), экспорт 403 (S9).
- **Порог.** S6a: четыре скриншота/снапшота UI попарно различны (текст +, при наличии, код состояния). Для pre-run отказа проверяются HTTP envelope и отсутствие run; после INSERT run его `error_class` совпадает с outcome (для успеха null).
- **Протокол.** Нет численного.
- **Слайсы.** S6a (DoD п.7, четыре исхода без drill), S6b (семь UI-состояний, UI-6), S3b (`timeout`).
- **Тип.** Playwright по состоянию + pytest на `error_class`.

### UX-8 — Права проверяются на сервере

- **plan.md:** п.8. DoD S6a цитирует п.8 целиком; экспорт, админка и авторские ACL появляются позже (`plan.md` S9, S10, S2c, S4b). Ниже — разрез. Полный пункт = объединение строк §12; ни один ранний слайс не обязан закрывать поздние шаги.
- **Утверждение.** Скрытие кнопки в UI не является контролем. Запрос без права отвергается backend независимо от клиента. 403 CSRF не засчитывается как 403 ACL (§5.5; `ARCHITECTURE.md` §4.2 шаг 1).
- **Процедура S2b** (сессия и CSRF, не `report_acl`).
  1. Запрос без cookie → 401 (`plan.md` S2b).
  2. CSRF без токена (или с чужим) на изменяющем запросе при сессии **с** правом → 403 (`plan.md` S2b). Этот 403 не доказывает ACL.
- **Процедура S2c** (зависимость `can_use`, без preview API). На реальных `connection_acl` из `assist` вызвать серверную проверку доступа для `acc_author` и `conn_nw`: с правом — допуск; после снятия только `can_use` — отказ `denied`. Проверить отсутствие обращения к цели при отказе. Это проверка зависимости, HTTP n/a; успешное исполнение SQL не требуется. Полный шаблон §5.5 для HTTP применяется в S4a.
- **Процедура S4a** (save/preview и `can_use`). По шаблону §5.5: `acc_author` имеет `can_edit` и `can_use`, валидные session+CSRF, валидный draft и SQL → save 200 и preview 200 с успешным trailer. Снять только `can_use`, повторить каждый запрос с актуальной версией draft → 403/`denied`, обращений к цели нет. Отдельные cases снимают только `can_edit`. Проверить также порядок CSRF → role → report ACL → connection ACL (`SEC-S2B-06`, `SEC-S2C-01/02/07`, `SEC-S4A-04`).
- **Процедура S4b** (publish ACL). По шаблону §5.5. Контроль: `acc_author` (`can_publish`) → 2xx. Негатив: `acc_editor` (`can_edit`, нет `can_publish`), валидные session+CSRF → 403 (`plan.md` S4b).
- **Процедура S6a** (экран отчёта: view / run / ACL / CSRF). Все изменяющие негативы — по шаблону §5.5.
  1. `POST .../run` published slug без `can_view`. Контроль: `acc_viewer` с `can_view` → грид 2xx. Негатив: principal без `can_view` на этот slug, валидные session+CSRF, то же тело → 403 `denied`.
  2. `POST .../run` draft-only slug: viewer и author с `can_edit` получают `403 denied`. Положительный контроль — тот же principal, slug, ACL и тело после publish (UX-2, S6a шаг 3). Это проверка publication state, а не смены права; `/preview` не заменяет control `/run`.
  3. CSRF на `POST .../run` при сессии с правом, без токена или с чужим → 403. Отдельно от шагов 1–2; этот 403 не доказывает ACL.
  4. Подмена `sort` на колонку с `sortable=false` / произвольное имя при валидных session+CSRF → отказ, не SQL-инъекция (`ARCHITECTURE.md` §4.3, §7). Контракт колонки, не ACL.
  5. UI-дополнение (не замена): отсутствие пункта меню, на который нет права, не отменяет шаги 1–4. Кнопки экспорта в S6a нет и быть не должно: экспорта ещё нет.
- **S6a явно не доказывает:** успешный экспорт и 403 без `can_export` (эндпоинта `POST /export` нет до S9); `/admin/*` (S10); preview / `can_use` (S4a); publish без `can_publish` (S4b); drill-подмена target (S8).
- **Процедура S9** (экспорт). По шаблону §5.5.
  1. UI-дополнение: `acc_viewer` — кнопки экспорта нет.
  2. `POST /reports/{slug}/export`. Контроль: `acc_exporter`, валидные session+CSRF+тело → поток 2xx (совмещается с UX-6 шагом 1). Негатив: `acc_viewer`, валидные session+CSRF, то же тело → 403 `denied`, файла нет.
- **Процедура S10** (админка). Контроль: `acc_admin` → `/admin/*` 200. Негатив: `acc_author` и `acc_viewer` → 403, пункт меню скрыт (`plan.md` S10).
- **Порог.** На каждом слайсе — только свои шаги. Негатив не возвращает строки данных цели. Успешный экспорт **не** является порогом S6a.
- **Протокол.** Нет.
- **Слайсы.** S6a (view/run на экране отчёта); S2b; S2c; S4a; S4b; S9 (экспорт); S10 (админка). S12 — adversarial-корпус, не первое доказательство.
- **Тип.** pytest (главное) + Playwright (скрытие пункта — дополнение, не замена).

---

## 10. Критерии современного интерфейса (9 строк §8)

Порядок = таблица `ARCHITECTURE.md` §8.

### UI-1 — Плотная таблица с серверной подгрузкой

- **plan.md:** критерий 1. S6a DoD.
- **Утверждение.** AG Grid Community Infinite Row Model + block datasource: unknown row count, reset при сортировке, отмена устаревших запросов, truncated-семантика. Spike этих четырёх свойств — S1b, **не** S6 (`ARCHITECTURE.md` §8 сноска). S6a встраивает паттерн в продукт.
- **Процедура.**
  1. S1b: мини-приложение на ~100 строк демонстрирует четыре свойства; README spike — pass/fail.
  2. S6a: `acc_viewer`, `order_lines_100k`, пустой `order_id`. Грид не показывает total count как точное число, если сервер его не знает. Сортировка по `line_amount` сбрасывает блоки (сеть: новые `offset=0`, старые abort). При `row_cap` меньшем, чем набор, UI сообщает truncated (не бесконечный спиннер).
- **Порог.** Четыре свойства истинны на продуктовом экране. Не используется AG Grid Enterprise / Server-Side Row Model (ADR-001).
- **Протокол.** Перехват сети; для отклика — `M-FIRST` (соседний UI-7).
- **Слайсы.** S1b (доказательство возможности), S6a (продукт), UX-5.
- **Тип.** Spike README (S1b) + Playwright (S6a).

### UI-2 — Состояние в URL

- **plan.md:** критерий 2. S6a DoD.
- **Утверждение.** Открыть ссылку в новой вкладке → тот же экран (`ARCHITECTURE.md` §8). Параметры, `sort`, `offset` (drill-`path` — UX-4/S8).
- **Процедура.** `acc_viewer`, `REF-1`: задать даты, сортировку, прокрутить блок. Скопировать URL, новая вкладка той же сессии. Сверяются видимые параметры формы, порядок строк, первый ключ грида.
- **Порог.** Побитово тот же query не обязателен (канонизация), семантически состояние совпадает. Перезагрузки SPA целиком нет (клиентский переход).
- **Протокол.** Нет.
- **Слайсы.** S6a; расширение drill — S8 / UX-4.
- **Тип.** Playwright.

### UI-3 — Темы light / dark / system

- **plan.md:** критерий 3. Реализация — S5a; S6b DoD требует критерий 3 на экране отчёта (§13).
- **Утверждение.** shadcn tokens; три режима; скриншоты обеих явных тем (`ARCHITECTURE.md` §8; `plan.md` S5a — скриншоты в `docs/img/`).
- **Процедура.**
  1. S5a: login → shell, переключение light/dark/system.
  2. S6b: тот же переключатель на `/r/sales_by_month_category` (грид + график). Скриншоты light и dark — в `docs/img/`.
- **Порог.** Контраст и axe — по порогу UI-8 (WCAG 2.2 A/AA, не «0 critical»). Скриншоты существуют для shell и для экрана отчёта.
- **Протокол.** Нет численного (кроме axe).
- **Слайсы.** S5a, S6b.
- **Тип.** Playwright + ручной просмотр скриншотов на RC.

### UI-4 — Командная палитра `Ctrl+K`

- **plan.md:** критерий 4. Каркас — S5a; открытие из каталога — S5b (экран ещё заглушка); реальный `/r/$slug` — S6a.
- **Утверждение.** Палитра открывает отчёт по названию с клавиатуры (`ARCHITECTURE.md` §8, `plan.md` S5b).
- **Процедура S5b.** Playwright: login (principal, которому каталог что-то показывает: `acc_author` видит свой draft API S4a) → `Control+K` (на iMac в прогоне — `Meta+K` **не** замена: контракт — `Ctrl+K` как в §8; если OS перехватывает, тест шлёт chord в page) → ввести title этого отчёта → Enter → переход на маршрут отчёта. Содержимое может быть заглушкой (`plan.md` S5b: «отчёт пока заглушка»). `REF-1` и publish S4b не требуются (S5b в серийном порядке до S4b). Viewer: неопубликованное в палитре не предлагается (UX-2 / S5b).
- **Процедура S6a.** Тот же chord, title канона `REF-1` → URL `/r/sales_by_month_category` и грид §4.1, не заглушка.
- **S5b явно не доказывает:** реальный экран отчёта, эталон `REF-1`, publish S4b.
- **Порог.** S5b: переход без мыши, даже если содержимое — заглушка. S6a: открыт эталонный экран отчёта.
- **Протокол.** Нет.
- **Слайсы.** S5a (каркас), S5b (DoD «открыть отчёт по палитре», заглушка), S6a (реальный экран).
- **Тип.** Playwright.

### UI-5 — Клавиатурная навигация

- **plan.md:** критерий 5. S6a DoD закрывает форму и грид. Клавиатурный drill доказуем только в S8: связи `revision_link` и переход kind=drill появляются в S7b/S8 (`plan.md` ребро S8 ← S7b). Тело S6b упоминает клавиатуру — доводка графика, не drill и не замена S6a.
- **Утверждение.** AG Grid keyboard nav; фокус форм (`ARCHITECTURE.md` §8). Drill по Enter — часть того же критерия, но не требование S6a.
- **Процедура S6a** (форма и грид, без drill). `acc_viewer`, `REF-1` (API-фикстура §4.5): Tab доходит до полей `from_date`/`to_date` и кнопки запуска в осмысленном порядке; в гриде стрелки перемещают ячейку фокуса; нет ловушки фокуса. Enter на ячейке **не** обязан менять маршрут.
- **Порог S6a.** Форма заполняется и грид навигируется без мыши. Ловушки фокуса нет.
- **Процедура S8** (клавиатурный drill). `acc_viewer`, сценарий §3.2: фокус на триггере `category_id` → Enter (или chord из SCREENS.md) инициирует переход на `REF-2`; далее `order_id` → `REF-3`.
- **Порог S8.** Сценарий до `REF-3` без мыши. Нет ловушки фокуса на переходах.
- **Протокол.** Нет.
- **Слайсы.** S6a (форма+грид); S8 (клавиатурный drill). S6b — доводка, если график перехватывает фокус.
- **Тип.** Playwright.

### UI-6 — Честные состояния

- **plan.md:** критерий 6. S6b DoD. Таблица §8 перечисляет шесть: пусто, обрезано, таймаут, нет прав, неверный параметр, drift. S6b добавляет седьмое: очередь переполнена.
- **Утверждение.** Каждое состояние — свой UI и свой `error_class` / `completeness`, не общий «ошибка».
- **Процедура S6b.** По одному Playwright-тесту (`plan.md` S6b). Очередь и drift уже есть в S3b (`plan.md` S3b: очередь с `queue_timeout_ms`; schema drift по описанию курсора) — S6b показывает их UI, не ждёт S13/S10.

| состояние | как получить в S6b | ожидание S6b |
|---|---|---|
| пусто | UX-7 / S6a шаг 1 | `complete_empty`, не error |
| обрезано | `order_lines_100k`, пустой `order_id`, `row_cap=500` | `truncated`, пометка в UI |
| таймаут | UX-7 / S6a шаг 2 | `error_class=timeout` |
| нет прав | UX-7 / S6a шаг 4 (ACL/draft, не drill) | `denied` / 403 |
| неверный параметр | UX-7 / S6a шаг 3 | `invalid_parameter` + имя |
| schema drift | после publish изменить колонку цели (fixture S3b) | `error_class=schema_drift`, отчёт помечен в каталоге (`ARCHITECTURE.md` §4.2 шаг 6). Журнал админа — S10, не порог S6b |
| очередь переполнена | отдельное подключение-фикстура (не `conn_nw` / `conn_nw_100k` / `conn_nw_1m` приёмки): `max_concurrency=1` (`connection.max_concurrency`, `ARCHITECTURE.md` §3.1); один долгий `run` занимает слот; второй `kind=view` с коротким `queue_timeout_ms` | `error_class=queue_timeout`, UI отличим от timeout исполнения |

- **S6b явно не доказывает:** нагрузка S13 (`max_concurrency=2` и 5 запросов на ×1M, fairness); запись drift в `/admin/runs` (S10); drill `denied` (S8).
- **Процедура S13** (нагрузка, не первое UI). `max_concurrency=2` и 5 запросов на ×1M → очередь и `queue_timeout` (`plan.md` S13). UI тот же класс, что фикстура S6b.
- **Процедура S10** (журнал). Админ видит `schema_drift` (и `timeout` / `aborted`) в `/admin/runs` (`plan.md` S10).
- **Порог.** S6b: семь тестов зелёные, семь UI различны. Классы ошибок конвейера, которые §8 не требует отдельно (`byte_cap`, `connection`, `driver`, `cancelled`, `sql_rejected`), всё равно не маскируются под эти семь, но не входят в pass UI-6.
- **Протокол.** Нет численного (нагрузка очереди — S13).
- **Слайсы.** S6b (семь UI); drift-инфраструктура S3b; журнал S10; нагрузка очереди S13.
- **Тип.** Playwright + pytest на `error_class`.

### UI-7 — Отклик первой страницы

- **plan.md:** критерий 7. DoD S6b: «p95 первой страницы на ×100k по протоколу S0a».
- **Утверждение.** Первая страница на ×100k укладывается в абсолютные пороги машины по `M-FIRST`. На ×1M те же абсолютные пороги держатся, и серверный p95 не растёт быстрее правила независимости масштаба (§7.6).
- **Процедура.** §7.6 целиком. ×100k — S6b (Windows) и S15 (iMac). ×1M (независимость масштаба) — S13 и S15. Носители — API-фикстры `order_lines_100k` / `order_lines_1m` (§4.5), не UI S7a.
- **Порог.** Клиентский и серверный p95 **независимо** ≤ таблицы §7.6 для данной машины и данного объёма. Порядок «сервер ≤ клиент» не требуется. Независимость масштаба — неравенство §7.6. Вариативность на регрессе ±15 % (same-machine, same-volume; сервер на Windows — A/B с кодом S6b в одном окне, §7.6).
- **Протокол.** `M-FIRST`.
- **Слайсы.** S6b (×100k, первая запись), S13 (×1M и регресс ±15 %), S15 (iMac).
- **Тип.** Playwright timing + чтение `run.duration_ms`. Ручная таблица в `docs/PERF.md` (S13).

### UI-8 — Доступность AA

- **plan.md:** критерий 8. S6b DoD «axe AA». S5a имеет **свой** более слабый бар оболочки («axe без критичных нарушений», `plan.md` S5a) — это не этот пункт и не замена WCAG A/AA.
- **Утверждение.** Соответствие **WCAG 2.2** уровней **A и AA** на перечисленных экранах; aria на гриде и формах (`ARCHITECTURE.md` §8: «Доступность AA, aria»). Уровень `impact` в axe (critical / serious / moderate / minor) **не** равен уровню WCAG и не смягчает порог.
- **Автоматическая процедура (axe-core).**
  1. Движок: axe-core (пакет `@axe-core/playwright` или эквивалент; версия записывается в журнале S6b).
  2. Набор правил: теги `wcag2a`, `wcag2aa`, `wcag21a`, `wcag21aa`, `wcag22a`, `wcag22aa`. Правила только `best-practice` / `experimental` / WCAG AAA в pass/fail UI-8 не входят.
  3. Экраны (после отрисовки первого содержимого, не скелетона): login; shell; каталог; `/r/sales_by_month_category` (форма+грид+график, обе явные темы light и dark); `/authoring/...` — в S7a, не блокер S6b.
  4. **Нарушение** = любой элемент `violations[]`, у которого пересечение `tags` с набором шага 2 непусто. Таких нарушений **0**, независимо от `impact`. Нарушение A/AA с impact `moderate` или `serious` — fail, не «журнал».
  5. **`incomplete`:** каждый результат с тегами набора шага 2 разбирается вручную (ниже). Неразобранный `incomplete` = fail UI-8. `incomplete` не становится pass молчанием.
- **Ручная процедура** (дополнение axe, не замена).
  1. Клавиатура — UI-5 (S6a форма/грид; S8 drill). Fail UI-5 → fail UI-8 на полном прогоне S15; в S6b достаточно UI-5 S6a.
  2. Видимый индикатор фокуса на полях формы, кнопке запуска, ячейке грида (WCAG 2.4.7 Focus Visible, AA; 2.4.11 Focus Not Obscured Minimum, AA). WCAG 2.4.13 Focus Appearance — AAA, в v1 не требуется.
  3. Контраст текста тем light и dark: обычный текст ≥ 4.5:1, крупный ≥ 3:1 (WCAG 1.4.3 Contrast Minimum, AA). Канва графика: у контейнера доступное имя; данные доступны соседней таблицей `REF-1` (WCAG 1.1.1).
  4. Разбор каждого `incomplete` шага 5: pass с причиной, fail, или n/a (декоративный узел). Запись в журнале S6b.
- **Порог.** Автомат шаги 4–5 и ручные 1–4 истинны на экранах S6b. «0 critical» само по себе **не** pass.
- **Протокол.** axe-core + журнал incomplete + скриншоты тем UI-3.
- **Слайсы.** S5a (оболочка, свой DoD); S6b (этот пункт); authoring — S7a.
- **Тип.** Playwright/axe + ручной разбор incomplete на RC. Скринридер в v1 не обязателен.

### UI-9 — Один metadata-driven экран отчёта

- **plan.md:** критерий 9.
- **Утверждение.** Новый отчёт не требует правки frontend и деплоя (`ARCHITECTURE.md` §8: «новый отчёт без деплоя»). Все эталоны рендерит `/r/$slug`.
- **Процедура.** Как UX-1: в S6a API-фикстура **без связей** открывается `/r/$slug`; в S7a автор создаёт канон через UI **без связей**. Плюс: в `web/` нет маршрута/компонента, чьё имя совпадает со slug эталона; третий отчёт появляется тем же экраном, что первый.
- **Порог.** UX-1 pass (S6a API-половина и S7a UI без связей) и нет per-report страницы в `web/`. Связи (S7b) и drill (S8) не требуются.
- **Протокол.** Нет.
- **Слайсы.** S6a (экран), S7a (новые отчёты без связей), UX-1.
- **Тип.** Playwright + просмотр дерева `web/` (ревью, не вывод `ls` в этом документе).

---

## 11. Kill-criteria ADR (ось B, после S1c)

Источник: `docs/ADR-001-platform.md` §«Две оси» и последний абзац этой секции: пробы S1b должны поднять ось B по **ADR-C2** и **ADR-C5** до ≥ 4; иначе ADR пересматривается **до начала S2a**. `plan.md` S0a: «если после S1c доказанная capability по C2 или C5 ниже 4 — ADR пересматривается». `plan.md` S1c: проверка kill-criteria входит в evidence gate.

Ось A (стратегическая) даёт Custom 5 по обоим; kill смотрит **только ось B**.
До S1b оценки были ADR-C2=2, ADR-C5=2 и сумма Custom=89. Итог S1c по
`EVIDENCE.md`: **ADR-C2=4**, **ADR-C5=5**, сумма Custom axis B **114**.
Оба балла не ниже 4, поэтому kill не сработал и дан GO на S2a.

Пересмотр ADR — решение остановиться и выбрать другую основу (или сузить контракт). Код продукта (`api/`, `web/`) при срабатывании kill **не** начинают.

Ниже — сохранённая операционализация баллов 4 и 5. Итог S1c выставлен
**только** по `spikes/*/README.md` и таблице «предположение → результат» в
`docs/EVIDENCE.md`.

### 11.1 ADR-C2 — современный интерфейс (вес 5)

Предмет оси B после фазы 0 — не все девять UI-пунктов (их ещё нет в продукте), а доказанная возможность собрать §8 на заявленном стеке.

| балл | правило (все пункты балла обязательны) |
|---|---|
| 2 | Исходное состояние ADR: IRM не проверен. |
| 3 | Мини-приложение IRM запускается, но хотя бы одно из четырёх свойств (unknown row count; reset при sort; отмена устаревших блоков; truncated) fail или не наблюдалось. |
| **4** | Spike IRM на AG Grid **Community** (версия записана; цель — 36.1.0 ADR-001): все **четыре** свойства PASS на **хотя бы одной** машине §6; в README — как наблюдали (Playwright лог или пошаговый протокол). Unknown row count не подменяется фиктивным `rowCount=N`. |
| **5** | Балл 4, **и** hello-world `web` собирается на **обеих** машинах §6 выбранным в S1c major TypeScript, Vite 8 spike PASS, и IRM-миниприложение PASS на **второй** машине тем же набором четырёх свойств. |

Kill: балл ≤ 3 после S1c.

### 11.2 ADR-C5 — governed-исполнение (вес 5)

| балл | правило |
|---|---|
| 2 | Исходное: cancellation и byte_cap не доказаны. |
| 3 | `BEGIN READ ONLY` + `SET LOCAL` + серверный курсор на Northwind PASS, но HTTP-отмена **или** ячейка 50e6 не доказаны (нет цифр RSS / нет `pg_stat_activity`). |
| **4** | Все три PASS на хотя бы одной машине §6: (1) READ ONLY + `SET LOCAL` + курсор на Northwind; (2) ASGI-over-socket разрыв клиента: `M-CANCEL` pass — активное выполнение отменяемого запроса прекратилось ≤ 5 с, открытой транзакции нет, соединение повторно используется (pid пула **может** остаться, `query` **может** быть непустым / `ROLLBACK`); (3) ячейка `repeat('x', 50e6)`: срабатывает `cell_cap`, `peak RSS ≤ baseline + 150 MiB` (`M-MEM-VIEW`). |
| **5** | Балл 4, **и** корпус токенизатора + `pglast` ≥ 40 кейсов все PASS, включая `:name` внутри строк и комментариев, `$tag$…$tag$`, `WITH d AS (DELETE …)`, multi-statement, unicode-идентификаторы (`plan.md` S1b/S3a), **и** пункты (2)+(3) балла 4 повторены на второй машине §6. |

Kill: балл ≤ 3 после S1c.

### 11.3 Что не является kill

- ADR-C1 / ADR-C3 не реализованы до S1c — это ожидаемо (ось B сейчас 3), порог ≥ 4 на них план не ставит.
- Выбран TypeScript 6.0.3 по S1b1; выбор major сам по себе не был kill ADR-C2,
  поскольку IRM и сборка прошли отдельно.
- Неуспех опционального X1 / NL — вне релиза и вне kill.
- Неуспех порогов p95 UI-7 — это fail приёмки **продукта** в S6b/S15, не kill платформы в S1c (измерять p95 до кода экрана нечего).

### 11.4 Решение S1c

`docs/EVIDENCE.md` фиксирует `ADR-C2 axis B = 4` и `ADR-C5 axis B = 5` со
ссылками на spike README. Custom axis B пересчитана с 89 до 114. Kill не
сработал; оркестратор принял делегированное владельцем решение **GO на S2a**.
R1b выполнен как целевой self-review из-за запрета sub-agents.

---

## 12. Трассируемость: пункт → слайс → что доказывает / чего не требует

Правило: слайс доказывает только свою строку. Возможность более позднего слайса в его порог не входит. Полный пункт на RC (S15) = объединение строк этого пункта.

Тип проверки — в последней колонке.

| id | слайс | этот слайс доказывает | этот слайс явно не доказывает | тип |
|---|---|---|---|---|
| UX-1 | S4b | API draft → seal → publish; фикстуры §4.5 без связей | UI `/authoring`; связи | pytest |
| UX-1 | S6a | API-ревизия без связей открывается `/r/$slug` без правки `web/` | UI автора; `revision_link`; drill | Playwright |
| UX-1 | S7a | три канона через UI: SQL, параметры, preview, колонки, `sort_contract`, `chart_config` у REF-1, seal, publish; diff `web/` пуст | связи (S7b); drill (S8); CSV (S9); носители S6a/S6b | Playwright |
| UX-2 | S4b | API-каталог по ACL и статусу; viewer API не видит draft | UI каталога; экран `/r/` | pytest |
| UX-2 | S5b | каталог и палитра viewer не показывают draft (draft — API S4a) | GET `/r/`; `POST .../run`; полный publish S4b | Playwright |
| UX-2 | S6a | `/r/draft` показывает отказ metadata API; `POST .../run` draft → 403 для всех ролей; после publish viewer запускает | UI `/authoring` | Playwright + pytest (§5.5) |
| UX-3 | S7b | связи канона `REF-1`→`REF-2`→`REF-3` через редактор | drill-переход; 403 подмены target | Playwright |
| UX-3 | S8 | сценарий §3.2; чужой link/нет target ACL → 403; unknown target/mapping fields → 400; NULL без ссылки; 409 контракта; pii не триггер | создание связей (уже S7b) | Playwright + pytest (§5.5) |
| UX-4 | S6a | URL: params/sort/offset без `path`; новая вкладка — тот же экран | Back после drill; breadcrumb; `path` | Playwright |
| UX-4 | S8 | Back×2, breadcrumb, `path` ≤ 5, URL коллеги | — | Playwright |
| UX-5 | S3b | `row_cap=500` → ровно 500 строк и `truncated`; 501 = fail | грид; браузер | pytest |
| UX-5 | S6a | перехват сети: клиенту ≤ `row_cap` на `order_lines_100k`; не 101 285 | независимость масштаба ×1M (`M-FIRST` / S13); CSV | Playwright |
| UX-6 | S9 | CSV той же ревизии; 200 000 строк; `truncated`; `can_export`; disclosure; formula; `M-MEM-EXPORT` | view-пагинация; drill | pytest + Playwright |
| UX-7 | S3b | `error_class=timeout` при 100 мс | UI состояний | pytest |
| UX-7 | S6a | четыре исхода v1 на `/r/$slug`: пусто, timeout, `invalid_parameter`, `denied` (ACL/draft) | drill `denied` (S8); `queue_timeout`; экспорт 403 | Playwright + pytest |
| UX-7 | S6b | те же четыре как часть семи UI-состояний (UI-6) | нагрузка очереди S13 | Playwright |
| UX-8 | S2b | 401 без cookie; CSRF 403 | `report_acl`; экспорт | pytest |
| UX-8 | S2c | зависимость connection ACL: с `can_use` допуск, без него `denied`, target не вызван | HTTP save/preview; executor | pytest (HTTP n/a, §9 UX-8) |
| UX-8 | S4a | HTTP save/preview: controls 200, отсутствие `can_use` или `can_edit` → 403/`denied`, target не вызван | экран отчёта viewer | pytest (§5.5) |
| UX-8 | S4b | publish без `can_publish` → 403 | экспорт; админка | pytest (§5.5) |
| UX-8 | S6a | `POST .../run` без `can_view` / draft → 403; CSRF на run; whitelist `sort` | экспорт (S9); `/admin/*` (S10); preview/`can_use` (S4a); publish ACL (S4b); drill (S8) | pytest + Playwright (§5.5) |
| UX-8 | S9 | `POST .../export` без `can_export` → 403; кнопки экспорта нет у viewer; контроль — успешный поток | админка | pytest + Playwright (§5.5) |
| UX-8 | S10 | author/viewer → `/admin/*` 403, пункт скрыт | экспорт | Playwright + pytest |
| UX-8 | S12 | adversarial-корпус (обход ACL/бюджета) | первое доказательство (уже закрыто слайсами выше) | pytest |
| UI-1 | S1b | spike IRM: четыре свойства | продуктовый `/r/` | spike README |
| UI-1 | S6a | IRM на `order_lines_100k` | Enterprise / SSRM | Playwright |
| UI-2 | S6a | params/sort/offset в URL, новая вкладка | `path` drill (S8) | Playwright |
| UI-3 | S5a | темы на shell, скриншоты | экран отчёта | Playwright |
| UI-3 | S6b | темы на `/r/` (грид+график) | — | Playwright |
| UI-4 | S5a | каркас палитры | открытие отчёта | Playwright |
| UI-4 | S5b | палитра открывает отчёт-заглушку; draft в палитре viewer нет | реальный грид; `REF-1`; publish S4b | Playwright |
| UI-4 | S6a | палитра открывает `REF-1` на `/r/sales_by_month_category` | — | Playwright |
| UI-5 | S6a | Tab по форме, стрелки по гриду; без ловушки фокуса | Enter-drill | Playwright |
| UI-5 | S6b | фокус не теряется на графике | drill | Playwright |
| UI-5 | S8 | клавиатурный drill §3.2 | — | Playwright |
| UI-6 | S6b | семь UI-состояний; очередь — фикстура `max_concurrency=1` (очередь S3b); drift — UI и метка каталога | нагрузка S13 (`max_concurrency=2`, 5 запросов); журнал `/admin/runs` (S10); drill `denied` | Playwright + pytest |
| UI-6 | S10 | журнал показывает `schema_drift` / `timeout` / `aborted` | первое UI состояния | Playwright |
| UI-6 | S13 | нагрузка очереди на ×1M | первое UI `queue_timeout` (уже S6b) | pytest |
| UI-7 | S6b | `M-FIRST` ×100k Windows | ×1M; iMac | Playwright timing |
| UI-7 | S13 | `M-FIRST` ×1M и ±15 % на Windows | iMac | `PERF.md` |
| UI-7 | S15 | `M-FIRST` обеих объёмов на iMac | — | Playwright timing |
| UI-8 | S5a | axe оболочки по своему DoD («без критичных нарушений») | WCAG 2.2 A/AA экрана отчёта | Playwright/axe |
| UI-8 | S6b | WCAG 2.2 A/AA на login/shell/каталог/`/r/` (обе темы); incomplete разобран | `/authoring` | Playwright/axe + ручной |
| UI-8 | S7a | axe `/authoring` тем же баром A/AA | — | Playwright/axe |
| UI-9 | S6a | API-фикстура без связей рендерится `/r/$slug`; нет per-report страницы | UI автора | Playwright + ревью `web/` |
| UI-9 | S7a | новый отчёт через UI без деплоя, тот же экран, без связей | связи; drill | Playwright |
| `M-MEM-VIEW` | S1b, S3b | ячейка 50e6, RSS ≤ baseline + 150 MiB | экспорт | spike / pytest |
| `M-MEM-EXPORT` | S9 | CSV ×1M, RSS ≤ baseline + 100 MiB | view 50e6 | pytest |
| `M-CANCEL` | S1b, S3b | §7.3 | пул после таймаутов (`M-POOL`) | spike + pytest |
| `M-POOL` | S13 | десять таймаутов и контроль на одном `connection_id=conn_nw_1m`; `recover_s` ≤ 10 с | контроль на `conn_nw` / `REF-1` | pytest |
| `M-SHUTDOWN` | S14a | SIGTERM, `cancelled`, exit ≤ 35 с при отменах в своём ожидании; предел кода 44 с, systemd — 60 с | — | pytest / сигнал |
| `M-INSTALL` | S14a | ≤ 30 мин по §8 | эталоны, Playwright | ручной секундомер |
| `M-INSTALL` | S15 | повтор на iMac как часть RC | — | скрипт команд `DEPLOY.md` §3 дословно (решение 2026-11-14, `s15-acceptance.md`) |
| Kill ADR-C2/C5 | S1b, S1c | итоговые баллы 4/5 по §11, GO | код продукта | README + `EVIDENCE.md` |

Полный прогон всех строк — S15 на iMac, вручную и Playwright (`plan.md` S15).

Сводка DoD, которые ссылаются на этот документ (вытекает из таблицы; не расширяет её):

| слайс | что обязан закрыть | что явно не закрывает |
|---|---|---|
| S3b | отдельный descriptor и server-bounded wire projection; `row_cap=500` → **500** строк и terminal `truncated` (не 501); timeout 100 мс; `M-CANCEL` ≤ 5 с с cursor/PID (§7.3); `M-MEM-VIEW`; reaper; 503 без `assist` | грид; CSV; `M-POOL` |
| S4b | publish/ACL API; фикстуры §4.5 без связей; UX-8 publish без `can_publish` | UI автора; связи UI; экран `/r/` |
| S5b | UX-2 в каталоге; UI-4 на заглушке | `/r/` реальный; `REF-1`; publish S4b |
| S6a | UX-1 API-половина без связей; UX-2 на `/r/` и POST run; UX-7 четыре исхода без drill; UX-8 view/run/ACL/CSRF на экране отчёта; UI-1, UI-2, UI-4 (реальный экран), UI-5 форма+грид **без** drill, UI-9 экран; сброс кэша при sort | экспорт; связи; drill; UI автора; `/admin/*`; preview `can_use`; publish ACL |
| S6b | UI-3, UI-6 (семь состояний, очередь — фикстура S3b), UI-8 WCAG 2.2 A/AA; `M-FIRST` ×100k Windows; эталоны — API S4b без связей, не UI S7a | ×1M `M-FIRST`; журнал админа; нагрузка S13; `/authoring` |
| S7a | UX-1 и UI-9 через UI: три эталона §4 **без связей** | редактор связей; drill; CSV; носители S6a/S6b |
| S7b | связи канона через UI; несовместимая цель до seal; ACL-редактор без `can_manage_acl` недоступен | UX-1; drill-переход |
| S8 | UX-3, UX-4; UI-5 клавиатурный drill; 409 контракта на эталонах; pii не триггер | создание связей (S7b); CSV |
| S9 | UX-6; UX-8 экспорт; 200 000 строк; `M-MEM-EXPORT`; ACL экспорта по §5.5 | админка; drill |
| S10 | UX-8 `/admin/*`; журнал `timeout`/`aborted`/`schema_drift` | первое UI состояний |
| S13 | численные пороги §7 с p95 и ±15 %; `M-FIRST` ×1M; `M-POOL` на `conn_nw_1m`; матрица PG 16/17/18 | первое UI `queue_timeout` (S6b) |
| S14a | application-owned `M-SHUTDOWN` ≤ 35 с, включая active asks; `M-INSTALL` ≤ 30 мин | полный ACCEPTANCE |
| S15 | 100 % строк §9–§10 на iMac | — |

---

## 13. Замечания к `plan.md`

Замечания возникли в S0a; исправления плана в S1aR отмечены ниже и в журнале.

1. **Нумерация согласована.** «п.1…8» = UX-1…UX-8. «критерии 1…9» = UI-1…UI-9 в порядке таблицы `ARCHITECTURE.md` §8. При другом порядке (например, если «критерий 1» принять за UX-1) DoD S6a/S6b потеряли бы смысл.
2. **S6a, критерии 1, 2, 5.** Это UI-1 (грид), UI-2 (URL), UI-5 (клавиатура **формы и грида**). Тело S6a — «форма, грид, URL». Клавиатура грида появляется вместе с гридом. Осмысленно. Enter-drill **не** входит в S6a: план реализует drill в S8. Процедура UI-5 разделена: S6a — Tab/стрелки; S8 — клавиатурный переход.
3. **S6b, критерии 3, 6, 8.** Это UI-3 (темы), UI-6 (состояния), UI-8 (AA). Реализация тем — S5a; S6b проверяет их на экране отчёта (грид+график). Осмысленно, не требует правки плана.
4. **S6a цитирует п.1 (UX-1) до UI автора.** Формулировка UX-1 — «через интерфейс автора». Интерфейс появляется в S7a (и DoD S7a снова цитирует п.1). В S6a доказуемо только: опубликованная без правки `web/` ревизия (API S4b, без связей) открывается metadata-driven экраном. Это опережающая ссылка, не сбой нумерации. Полный UX-1 = S7a **без связей**.
5. **Семь состояний S6b vs шесть в таблице §8.** S6b добавляет «очередь переполнена». Очередь есть с S3b; S6b доказывает UI на фикстуре `max_concurrency=1`. Нагрузка `max_concurrency=2` и 5 запросов — S13, не порог S6b. Таблицу архитектуры этот слайс не правит.
6. **Node на Windows-снимке 2026-09-11 — 22.20.0, контракт требует 24 LTS.** Это факт машины, не противоречие плана. Часы `M-INSTALL` не стартуют на Node 22.
7. **Эталоны S6a/S6b нельзя создавать через UI S7a.** S7a зависит от S6b (`plan.md` ребро S6b→S7a, серийный порядок). Подготовка канона и копий `_100k`/`_1m` для S6a/S6b — API S4b без связей (§4.5). Создание через интерфейс автора — доказательство S7a (UX-1/UI-9) и тоже **без связей**. Редактор связей — S7b. План эту очерёдность не выписывает — ограничение контракта, не правка `plan.md`.
8. **S1aR: `plan.md` S3b согласован с `M-CANCEL`.** §7.3: прекращение active-выполнения, нет открытой транзакции, тот же пул обслуживает следующий запрос за ≤ 5 с. Пустой `query` и исчезновение пулового backend не требуются (PostgreSQL сохраняет текст последнего запроса у `idle`). Тот же смысл у балла 4 ADR-C5 (§11.2).
9. **`plan.md` S5a «axe без критичных нарушений» vs S6b «axe AA».** Это разные бары. UI-8 = WCAG 2.2 A/AA независимо от axe `impact`. DoD S5a оболочки слабее и не закрывает UI-8.
10. **`plan.md` S3b: `row_cap=500` → 500 строк и `truncated`.** Обёртка `LIMIT :cap+1` (`ARCHITECTURE.md` §4.2) — служебная, не сериализуется. UX-5 совпадает с планом: клиенту 500, не 501.
11. **Пороги `M-FIRST`.** План числа не фиксирует. Исторические 2 с отклонены: не отличают LIMIT блока от выгрузки 101 285 строк. Зафиксированы 1000/300 мс (Windows) и 2000/600 мс (iMac) плюс независимость масштаба на ×1M. Пересмотр — только S1c с цифрами в `docs/EVIDENCE.md`.
12. **S6a цитирует п.8 (весь UX-8), экспорт — S9.** DoD S6a: «п.1, 2, 7, 8». `POST /export` появляется в S9 (`plan.md` S9). Контракт режет UX-8: S6a — view/run/ACL/CSRF на экране отчёта; S9 — экспорт; S10 — админка; S2c — зависимость `can_use`; S4a — HTTP save/preview; S4b — publish ACL. Полный UX-8 = объединение §12. Это опережающая ссылка плана, не сбой нумерации.
13. **S7a цитирует п.1 через UI; редактор связей — S7b.** Тело S7a связи не называет (`plan.md` S7a: SQL, параметры, preview, колонки, `sort_contract`, визуализация, seal, publish). S7a принимает три эталона без `revision_link`. Связи — S7b, drill — S8.
14. **S5b в серийном порядке до S4b.** DoD S5b: «открыть отчёт по палитре (отчёт пока заглушка)» и «viewer не видит неопубликованные». Палитра в S5b не обязана открывать published `REF-1`. UI-4 реальный экран — S6a.
15. **`plan.md` S13: серия таймаутов на ×1M.** `M-POOL` гоняется на `conn_nw_1m`; контроль — тот же `connection_id`. REF-1 на `northwind` не является этим протоколом (`ARCHITECTURE.md` §4.2: пул на подключение).

---

## 14. Границы: что этот контракт сознательно не принимает в v1

Из `ARCHITECTURE.md` §11: тенанты, чувствительные параметры, per-user RLS, keyset-пагинация, планировщик, сохранённые виды, пивот, OIDC, реальная NL-интеграция (трек X1 не гейт S15). Fail по ним невозможен, их нет в §9–§10.

RPO 24 ч и RTO 2 ч (`ARCHITECTURE.md` §10, `plan.md` S14b) — эксплуатационные пороги, не строки UX/UI. S14b проверяет их отдельно; в S15 они не входят как пункты этого документа.

---

Статус: принято оркестратором по делегированию владельца (делегирование от 2026-09-10).

## Журнал

- 2026-10-05 — S8 завершён: `web/tests/report-drill-acceptance.spec.ts` выполняет сценарий §3.2 и процедуры UX-3, UX-4 и UI-5 S8: читатель — `acc_viewer`, шаг 5 UX-3 и проверка вариантов триггера идут в редакторе под `acc_author`. Носители — не отчёты S7b (сняты с публикации в конце его спека) и не канонические API-фикстуры (связей у них нет, новых ревизий они получать не должны): спек создаёт через API `sales_by_month_category_s8`, `orders_by_month_category_s8`, `order_lines_s8` на `conn_nw`, папка `S8`, с содержимым и связями §4.1–§4.3, выдаёт `acc_viewer` право `can_view` и после проверок снимает отчёты с публикации, также после неуспешного теста. Создание связей редактором — доказательство S7b, здесь связи записаны через API. Подмена тела на каноне (UX-3 шаги 2–3) выполнена в том же Playwright-спеке запросами сессии `acc_viewer` с её CSRF-токеном: чужой `link_id`, тело `REF-1` на адресе `REF-2` и `REF-3` — `403 denied`; поля `target`, `target_slug`, `mapping` — `400 invalid_request`; тот же запрос без токена — 403 `csrf`, в счёт ACL-отказа не идёт (§5.5 шаг 3). Обращение к цели в отказах `denied` и `invalid_request` исключено ответом 404 на `GET /runs/{trace_id}`: run не создан. pytest-часть типа UX-3 — `api/tests/test_drill_s8a.py` (S8a) на отчётах тестовой базы, где проверяется таблица `run`. `SEC-S8-02` проверен в UI (alert, строки и фокус на месте) и тем же телом из новой сессии читателя (§5.5 шаг 2); после перезагрузки источник ссылку не показывает. NULL-триггер (шаг 4) — fixture `drill_categories`, колонка `odd_id` из `LEFT JOIN`. Шаг 5 — Publish в редакторе ревизии `REF-3` с дополнительным обязательным параметром: 409 и список с `orders_by_month_category_s8`, опубликованной остаётся прежняя ревизия. UX-4 шаг 4: скопированный URL `REF-3` открыт в новом контексте браузера с новой сессией `acc_viewer` — те же строки, статус и breadcrumb, один `/run` без drill; после снятия `can_view` на `REF-3` — экран `/403` без запросов run и drill. UI-5 S8: от палитры до `REF-3` и обратно по breadcrumb без мыши, остановки Tab перечислены в спеке точным списком. Предел `path` ≤ 5 доказывает `web/tests/report-drill.spec.ts` (S8b); сценарий канона использует три уровня. Продуктовый код S8c не менял. Далее S9.

- 2026-10-04 — S7b завершён: `web/tests/authoring-links-acceptance.spec.ts` создаёт связи `REF-1`→`REF-2` и `REF-2`→`REF-3` по §4.1–§4.2 в редакторе связей и проверяет три контроля DoD S7b. Носители доказательства — не `_ui`, как обещала §4.5: отчёты `_ui` существуют только внутри спека S7a и сняты с публикации в его конце, а канонические API-фикстуры делят спеки экрана отчёта и новых ревизий получать не должны. Спек сам создаёт через API три отчёта с содержимым §4.1–§4.3 — `sales_by_month_category_s7b`, `orders_by_month_category_s7b`, `order_lines_s7b` на `conn_nw`, папка `S7b`, опубликованы без связей; связи, выдача `can_view` viewer и откат выполняются через UI. После проверок спек восстанавливает ACL и снимает три отчёта с публикации через UI Retire, также после неуспешного теста. Drill по связям (S8) этот спек не проверяет; носители drill-сценария §3.2 выбирает S8.

- 2026-10-04 — S7a завершён: `web/tests/authoring-acceptance.spec.ts` доказывает UX-1/UI-9, создавая через UI `order_lines_ui`, `orders_by_month_category_ui`, `sales_by_month_category_ui` на `conn_nw`, папка `Northwind`, без связей (§4.5). ACL viewer — единственная API-запись при подготовке; afterEach восстанавливает ACL и снимает публикации через UI Retire также после неуспешного теста, чтобы сохранить общий каталог fixtures. Проверены DoD negatives, имена и содержимое web/src, неизменность SHA-256 дерева web/ и git status. Снимки `docs/img/s7a-authoring-{light,dark,mobile}.png` находятся в docs/img и перезаписываются только с `SQLPLUS_UPDATE_SCREENSHOTS=1`. Далее LOC1, затем S7b.

- 2026-09-12 — S1c: evidence S1b сохранил численные пороги. M-CANCEL теперь
  связывает run по cursor name и PID и допускает active `FETCH`; M-MEM-VIEW
  требует server wire bound до psycopg; M-SHUTDOWN принадлежит приложению и
  включает active asks. ADR-C2=4, ADR-C5=5, Custom axis B=114; kill не сработал,
  GO на S2a.

- 2026-09-12 — подготовка S1aR, сверка с API: направление `mapping` исправлено на target parameter → source column; `/run` draft-only отклоняется для всех ролей, положительный контроль идёт после publish; drill различает чужой link/ACL (`403 denied`) и запрещённые DTO fields (`400 invalid_request`). Требование отсутствия target data сохранено.

- 2026-09-12 — подготовка S1aR: F-S0a-16 — проверка зависимости `can_use` остаётся S2c, HTTP save/preview с controls и negative cases — S4a; таблицы обязательств согласованы. §6.2 уточнён по измерениям S0b: i5-7500 3.40 GHz, 8 589 934 592 байт RAM, macOS 13.7.8; пороги не менялись. `plan.md` S3b согласован с `M-CANCEL`. R1 ещё не пройден.

- 2026-09-11 — S0a: контракт приёмки. Восемь UX-пунктов (нумерация v1, термины v3) и девять UI-критериев (порядок таблицы ARCHITECTURE §8) с процедурой, порогом, протоколом и типом проверки. Три эталона Northwind и drill «месяц/категория → заказы → строки → Back×2». Матрица admin/author/viewer для прогона. Протоколы `M-FIRST` / память / отмена / пул / shutdown / установка. Kill ADR-C2 и ADR-C5 операционализированы до баллов 4 и 5. Писатель — grok-4.6 по делегированию владельца от 2026-09-10 («Все решения на тебе»).
- 2026-09-11 — S0a repair-1 (делегировано владельцем оркестратору). F-S0a-1: эталоны S6a/S6b через API S4b, UI-5 разделён (форма/грид в S6a, drill в S8), UI автора остаётся S7a. F-S0a-2: `M-CANCEL` и ADR-C5 балл 4 — прекращение active-выполнения, нет транзакции, reuse; не пустой `query` и не исчезновение pid. F-S0a-3: шаблон §5.5 (контроль с правом, затем только ACL, CSRF отдельно). F-S0a-4: UI-8 = WCAG 2.2 A/AA независимо от impact; incomplete разбирается. F-S0a-5 + решение оркестратора: независимые пороги `M-FIRST` Windows 1000/300 мс, iMac 2000/600 мс; независимость масштаба на ×1M; без требования server ≤ client. F-S0a-6: клиенту `row_cap` строк, служебная `cap+1` не сериализуется. `sort_contract` REF-3 уже был index-aligned с PK `order_details`.
- 2026-09-11 — S0a repair-2 (делегировано владельцем оркестратору). F-S0a-13: `M-POOL` — один `connection_id=conn_nw_1m` на десять таймаутов и короткий контроль (`order_lines_1m` с ключом); контроль на `conn_nw`/`REF-1` явно fail. F-S0a-1 (подтверждён проходом 2) + разрез класса F-S0a-7: обязательства слайса только из его графа зависимостей; §12 — таблица «пункт → слайс → доказывает / не доказывает». UX-8 разрезан (S6a = view/run на экране отчёта; экспорт = S9; админка = S10). UX-1 / S7a — три эталона без связей; связи — S7b; drill — S8. UX-7 без drill-target. UI-4: S5b заглушка, S6a реальный экран. UI-6: очередь — фикстура S3b в S6b, нагрузка — S13; журнал drift — S10.
