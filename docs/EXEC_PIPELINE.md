# SQLplus v1 — governed execution pipeline

Статус: контракт S1a2, уточнённый evidence gate S1c, для реализации S3a/S3b,
S6a, S8 и S9. Документ
описывает исполнение `view`, `preview`, `drill` и `export`; product code в этом
слайсе не создаётся.

Источники истины: `docs/ARCHITECTURE.md` §4, §5, §7 и §10,
`docs/DATA_MODEL.md`, `docs/ACCEPTANCE.md` §7 и §9, а также решения прохода 3
в `docs/reviews/REVIEW_sol.md`. Имена таблиц, колонок, статусов и error classes
ниже совпадают с `DATA_MODEL.md`.

Слова «должен», «только» и «запрещено» задают нормативное поведение. Все
лимиты измеряются после применения server-side ACL и disclosure policy.
Проверка SQL помогает автору, но не является sandbox: настоящая граница —
минимальные grants целевой роли, `BEGIN READ ONLY` и backend.

## 1. Обзор четырёх путей

Во всех путях backend сначала работает с `assist`. Ни одного соединения с
target database нельзя брать до успешной фиксации `run` со статусом `running`.
Интерактивные ответы используют NDJSON; экспорт использует CSV и отдельную
проверку итогового статуса.

### 1.1 View

```mermaid
sequenceDiagram
    participant C as Browser
    participant A as API
    participant M as assist
    participant Q as Admission queue
    participant T as Target PostgreSQL

    C->>A: POST /reports/{slug}/run (kind=view)
    A->>M: session, CSRF, report_acl, published revision
    A->>M: INSERT run(status=running, deadline_at)
    M-->>A: committed trace_id
    A->>Q: user + connection admission
    Q-->>A: slot before queue/deadline
    A->>T: BEGIN READ ONLY + SET LOCAL
    A->>T: descriptor query, then wrapper cursor
    T-->>A: cursor batches
    A-->>C: NDJSON header + rows
    A->>T: COMMIT or ROLLBACK, reset
    A->>M: conditional terminal UPDATE
    A-->>C: NDJSON trailer
```

### 1.2 Preview

```mermaid
sequenceDiagram
    participant C as Author
    participant A as API
    participant M as assist
    participant T as Target PostgreSQL

    C->>A: preview(draft_id, expected_version, params)
    A->>M: can_edit + connection_acl.can_use
    A->>M: read draft, INSERT run(kind=preview)
    A->>T: reduced budget, BEGIN READ ONLY
    A->>T: parse and descriptor query
    T-->>A: columns
    A->>M: check draft version, keep descriptor request-local
    M-->>A: version matches or conflict
    alt version conflict before header
        A->>T: ROLLBACK and pool reset
        A->>M: terminal failed/draft_conflict
        A-->>C: JSON 409
    else version matches
        A->>T: wrapper cursor
        T-->>A: bounded row batches
        A-->>C: NDJSON header + rows
        A->>T: close transaction and reset
        A->>M: atomic version check + metadata + terminal CAS
        A-->>C: success trailer or draft_conflict error trailer
    end
```

Preview никогда не читает `report.published_revision_id`. Он исполняет
текущий `report_draft`, требует одновременно `report_acl.can_edit` и
`connection_acl.can_use`, применяет ту же disclosure policy и меньший профиль
бюджета. После descriptor, до streaming header, backend проверяет
`report_draft.version`, сохраняя descriptor только в памяти текущего request.
Конфликт означает target rollback/reset и terminal `failed/draft_conflict`;
клиент получает обычный JSON 409 без header/rows. При совпадении version
открывается data cursor и передаются bounded NDJSON rows.

Только после успешного bounded исполнения и target cleanup одна короткая
assist-транзакция блокирует draft, повторно проверяет expected version,
захватывает columns, `last_preview_at`, `schema_fingerprint` и выполняет
conditional terminal UPDATE run в `succeeded`. Commit разрешён только если
CAS обновил одну running row; проигрыш cancellation/reaper откатывает все
изменения metadata. Version conflict после header даёт error trailer
`draft_conflict` при HTTP 200 и `failed/draft_conflict`, без записи metadata.
Ни failure, ни cancellation не создают новый признак успешного preview.
Ранее успешно захваченные metadata той же неизменённой формы могут оставаться.
`complete_empty` и `truncated` являются успешными bounded preview.
Два одновременных preview одной version не должны перезаписывать metadata
без optimistic conflict: успешный захват увеличивает draft version на 1.
UI после успешного trailer перечитывает draft и использует новую version.

### 1.3 Drill

```mermaid
sequenceDiagram
    participant C as Browser
    participant A as API
    participant M as assist
    participant T as Target PostgreSQL

    C->>A: run(kind=drill, source_revision_id, link_id, values)
    A->>M: load immutable revision_link
    A->>M: source still published, target published, hash equal
    A->>M: target can_view, INSERT run(kind=drill)
    A->>T: target revision through normal view pipeline
    T-->>A: bounded rows
    A->>M: conditional terminal UPDATE
    A-->>C: NDJSON result
```

Клиент не задаёт произвольные `target_report_id` или `mapping`. Он передаёт
`revision_link.id` и значения source-row; backend загружает target и mapping
из immutable `revision_link`. Source revision должна оставаться опубликованной,
target report должен иметь опубликованную ревизию, а сохранённый
`target_param_contract_hash` должен совпасть с её `param_contract_hash`.
Нарушение даёт `denied`; NULL trigger value не создаёт ссылку. В URL попадают
только параметры с `sensitivity=none`, глубина `path` не превышает 5.

### 1.4 Export

```mermaid
sequenceDiagram
    participant C as Browser
    participant A as API
    participant M as assist
    participant T as Target PostgreSQL

    C->>A: POST /reports/{slug}/export
    A->>M: can_view + can_export + export_allowed
    A->>M: INSERT run(kind=export)
    A->>T: export_budget, BEGIN READ ONLY, cursor
    T-->>A: batches of 500
    A-->>C: CSV stream + X-SQLplus-Trace-Id
    A->>T: COMMIT or ROLLBACK, reset
    A->>M: conditional terminal UPDATE
    C->>A: GET /runs/{trace_id}
    A->>M: final status and completeness
    M-->>C: succeeded/failed + complete/truncated
```

Export всегда использует ту же published `report_revision`, что view, но
берёт `export_budget`. Результат CSV не может сообщить финальную completeness
в начале потока; её источником является `GET /runs/{trace_id}`.

## 2. Токенизатор `:name`

### 2.1 Вход и результаты

Вход — уже нормализованный в NFC и LF `sql_text` из draft/revision. NUL,
непарная surrogate code point и незакрытая lexical construct отклоняются как
`sql_rejected`. Один проход строит общий token stream и четыре результата:

1. `bind_sql` — embeddable SQL для обычного psycopg cursor с именованными
   placeholders `CAST(%(name)s AS <canonical pg_type>)` (§4.1); именно он хранится в
   `report_revision.bind_sql`.
2. `parse_sql` — структурно та же embeddable строка, но уникальные параметры
   заменены на `CAST($1 AS <canonical pg_type>)`, `CAST($2 AS ...)`, ...;
   её разбирает `pglast`. Тип берётся из validated parameter metadata.
3. `ordered_names` — уникальные имена в порядке первого появления. Повтор
   имени использует тот же ordinal и то же значение.
4. `occurrences` и две run-length encoded position maps. Каждая occurrence
   содержит `name`, ordinal и полуинтервал исходных UTF-8 byte offsets.
   Карты переводят каждый диапазон `bind_sql`/`parse_sql` обратно в byte offset
   авторского SQL. Все байты созданного placeholder указывают на исходный `:`;
   дополнительный `%` из escape `%%` указывает на исходный `%`, а неизменённые
   диапазоны отображаются взаимно однозначно.

`sql_text` остаётся полностью сохранённым и хэшируется без trim. Перед
rendering tokenizer выделяет единственный statement region: один top-level
`;` допустим только как последний non-trivia token. Этот terminator и весь
trailing trivia (whitespace и comments) не входят ни в `bind_sql`, ни в
`parse_sql`; удалённый диапазон остаётся известен position map. Любой другой
top-level `;` отклоняется как multiple statements. Поэтому обе формы безопасно
встраиваются в `FROM (\n<sql>\n)`, включая author SQL с terminal `;` или
EOF line comment.

UTF-8 byte offsets выбраны потому, что parser locations PostgreSQL считаются
по байтам. На API-границе backend дополнительно вычисляет 1-based Unicode
line/column для показа в редакторе. Сырые позиции psycopg и pglast никогда не
возвращаются без обратного отображения.

`parse_sql` не хранится в control plane: он детерминированно получается из
того же token stream. Это операционализирует архитектурное сокращение
«pglast парсит bind_sql»: psycopg placeholders не являются грамматикой
PostgreSQL, поэтому передавать строку с `%(name)s` прямо в pglast запрещено.

Перед preview и seal множество `ordered_names` должно точно, case-sensitive
совпасть с множеством имён соответствующих `draft_parameter`. Placeholder без
metadata даёт `sql_rejected`/`parameter_metadata_missing` с
`parameter_name` и позицией первой occurrence; metadata без placeholder даёт
`sql_rejected`/`parameter_metadata_unused` с `parameter_name` и
`position=null`. Ни target connection, ни seal INSERT после такого результата
не допускаются. Порядок metadata не обязан совпадать с `ordered_names`, а
повторные occurrences одного имени не создают дополнительных parameters.

### 2.2 Состояния

| Состояние | Вход | Правило выхода |
|---|---|---|
| `normal` | обычный SQL | распознаёт комментарии, quotes, `::`, slice и параметры |
| `standard_string` | `'` | `''` — один символ; одиночный `'` закрывает |
| `escape_string` | `E'`/`e'` | `\\` экранирует следующий code point; `''` не закрывает |
| `unicode_string` | `U&'`/`u&'` | `\\` начинает Unicode escape; `''` не закрывает |
| `quoted_identifier` | `"` или `U&"` | `""` — кавычка внутри; одиночная `"` закрывает |
| `line_comment` | `--` | заканчивается перед LF или в EOF |
| `block_comment` | `/*` | хранит depth; вложенный `/*` увеличивает, `*/` уменьшает |
| `dollar_quote` | `$$` или `$tag$` | закрывается только точным case-sensitive delimiter |

Префиксы `E`, `U&` распознаются только как отдельная lexical prefix, а не как
хвост unquoted identifier. Backslash в standard string при PostgreSQL 16
`standard_conforming_strings=on` не экранирует кавычку. Настройка подключения,
которая меняет это правило, запрещена контрактом роли.

Dollar tag пуст либо соответствует PostgreSQL unquoted identifier без `$`:
первый code point — ASCII letter, `_` или non-ASCII code point; последующие
могут дополнительно быть ASCII digits. Delimiter case-sensitive. Содержимое
dollar quote не анализируется.

### 2.3 Порядок распознавания в `normal`

На каждой позиции применяется первый подходящий пункт:

1. `--`, `/*`, quote-prefix или dollar delimiter открывают своё состояние.
2. ASCII letter, `_` или non-ASCII code point начинает unquoted identifier;
   tokenizer целиком копирует максимальный token, продолжение которого может
   также содержать ASCII digits и `$`.
3. Оставшийся в `normal` самостоятельный `$` с последующими ASCII digits
   отклоняется как зарезервированный native positional placeholder.
4. `::` копируется целиком как cast operator и никогда не начинает parameter.
5. Single colon на прямом уровне текущего `[...]`, который является первым
   slice separator этого subscript, копируется как PostgreSQL slice colon.
6. В остальных местах `:` плюс допустимый первый символ начинает parameter;
   tokenizer забирает максимально длинное имя.
7. Всё остальное копируется как обычный code point.

Правило `$` действует только на standalone ParamRef token в `normal`: `$1`,
`$2` и любая достигнутая после шага 2 форма `$[0-9]+` дают `sql_rejected` с
message `native_placeholder_reserved` и позицией `$`. Иначе psycopg может
назначить тот же `$1` первому named placeholder wrapper и молча связать
авторскую ссылку со служебным значением. PostgreSQL разрешает `$` в продолжении
unquoted identifier, поэтому `SELECT 1 AS x$1` шаг 2 копирует как один valid
identifier и не отклоняет. Содержимое strings, quoted identifiers, comments и
dollar quotes также не анализируется этим правилом; например, `'$1'`,
`/* $2 */` и `$tag$$3$tag$` остаются допустимыми controls. `$1` в
сгенерированном `parse_sql` не является авторским token и создаётся только
после этой проверки.

Имя параметра case-sensitive и точно соответствует ограничению
`draft_parameter_name_ck`: `[A-Za-z_][A-Za-z0-9_]{0,127}`. `:id` и `:ID` —
разные имена. Unicode в имени не допускается, но Unicode рядом с parameter не
мешает распознаванию: `café=:id` содержит parameter `id`. Имя длиной более 128
отклоняется целиком, а не режется до допустимого префикса.

У parameter есть обязательная левая граница. `:` начинает parameter только в
начале текста либо когда предыдущий code point не может продолжать
PostgreSQL unquoted identifier: это не `[A-Za-z0-9_$]` и не non-ASCII code
point. Иначе tokenizer отклоняет SQL как `sql_rejected` с message
`parameter_left_boundary_required` и позицией `:`, не создавая `bind_sql` для
исполнения. Это исключает слияние `x:p` в identifier `x$1`; `x:p`, `1:p` и
`é:p` — negative cases. `x=:p`, `1+:p` и `café=:id` остаются valid controls.

### 2.4 Array slices

Нативная семантика PostgreSQL имеет приоритет над shorthand parameter:

- `arr[1:2]` остаётся slice;
- `arr[:n]` означает slice с omitted lower bound и SQL-выражением `n`, а не
  parameter;
- parameter как простой subscript пишется `arr[(:n)]`;
- parameter как upper bound slice пишется `arr[:(:n)]`;
- два bounds-параметра пишутся `arr[(:lo):(:hi)]`.

«Прямой уровень» означает отсутствие незакрытой пары `()` или вложенной `[]`
после текущей `[`. Поэтому `:` внутри `(:n)` распознаётся как parameter. Это
правило сохраняет валидный PostgreSQL `arr[:n]` и даёт автору однозначную
форму для bind. Corpus S1b обязан проверить nested arrays и parentheses.

### 2.5 Повторные параметры и `%`

`WHERE a=:id OR b=:id` создаёт один элемент `ordered_names` и две occurrence;
в `bind_sql` обе позиции равны `CAST(%(id)s AS <pg_type>)`, в `parse_sql` —
`CAST($1 AS <pg_type>)`, где type берётся из metadata (§4.1). Mapping для
psycopg содержит ровно один ключ `id`.

Каждый literal `%`, пришедший из авторского текста, всегда удваивается в
`bind_sql` до `%%` во всех состояниях, включая strings, comments и dollar
quotes. Проценты, созданные самим renderer в `%(name)s`, не удваиваются.
`parse_sql` всегда сохраняет исходный `%`.

Descriptor и data wrapper всегда содержат хотя бы один служебный named
placeholder и передают psycopg mapping, даже если `ordered_names` пуст.
Descriptor связывает `__sqlplus_descriptor_limit=0`; data wrapper связывает
`__sqlplus_limit` и `__sqlplus_offset`. Поэтому у executor нет небезопасной
zero-parameter ветки, которая отправила бы сохранённое `%%` в PostgreSQL без
placeholder conversion.

S1b2 подтвердил правило на обеих целевых машинах: оператор `%`, LIKE-pattern,
quoted text и comments дошли до PostgreSQL без изменения через непустой
service mapping как при наличии, так и при отсутствии author parameters.
Удвоение применяется только к `bind_sql`; `parse_sql` и `sql_text` не меняются.

## 3. Рекурсивная AST-валидация

Tokenizer сначала выдаёт позитивный результат, затем `pglast` разбирает
`parse_sql`. Валидация проходит весь AST, включая CTE, subqueries, LATERAL,
expressions и обе ветви set operation.

### 3.1 Обязательные правила

1. Parser возвращает ровно один непустой `RawStmt`; один завершающий `;`
   допустим. Несколько statements запрещены.
2. Корень `RawStmt.stmt` — `SelectStmt`. `UNION`, `INTERSECT` и `EXCEPT`
   допустимы, потому что представлены `SelectStmt`.
3. Любой встретившийся `InsertStmt`, `UpdateStmt`, `DeleteStmt` или
   `MergeStmt` запрещён, в том числе внутри data-modifying CTE.
4. У каждого `SelectStmt` поле `intoClause` должно отсутствовать.
5. У каждого `SelectStmt` `lockingClause` пуст. Запрещены `FOR UPDATE`,
   `FOR NO KEY UPDATE`, `FOR SHARE` и `FOR KEY SHARE`, включая `NOWAIT` и
   `SKIP LOCKED`.
6. Каждая `FuncCall` проверяется по deny-list ниже.

COPY, LOCK, DDL, CALL и top-level DML не требуют отдельных name-based правил:
они не имеют корня `SelectStmt` и отклоняются пунктом 2. Пункт 3 нужен отдельно,
потому что writable CTE вложен в допустимый корневой SELECT.

### 3.2 Function deny-list

Проверяется нормализованное имя `FuncCall.funcname`. Unquoted identifiers
folded в lower case по правилам PostgreSQL. Опасное leaf-name запрещается,
если вызов unqualified либо явно находится в `pg_catalog`; то же leaf-name в
явно другой schema не блокируется только по совпадению. Единственное
schema-independent исключение — family `dblink`/`dblink_*`: её normalized
leaf-name запрещается при любой qualification. Extension `dblink` имеет
`relocatable=true` и создаёт функции в выбранной при установке schema, поэтому
`public.dblink_exec(...)` и `extensions.dblink(...)` столь же опасны, как
unqualified вызов. Wrapper-функции всё равно не обнаруживаются этим списком —
поэтому он не считается security boundary.

| Имя или family | Решение | Причина |
|---|---|---|
| `set_config` | deny | меняет session/transaction settings в обход executor |
| `pg_advisory_*` | deny | создаёт или меняет advisory locks, включая try/unlock |
| `dblink`, `dblink_*` | deny в любой schema | relocatable extension выполняет работу через внешнее подключение |
| `lo_*` | deny | читает или мутирует server-side large objects |
| `pg_read_file`, `pg_read_binary_file` | deny | читает server filesystem |
| `pg_ls_dir`, `pg_stat_file` | deny | раскрывает server filesystem metadata |
| `pg_terminate_backend`, `pg_cancel_backend` | deny | воздействует на чужие backend processes |
| `pg_reload_conf` | deny | меняет runtime configuration сервера |
| `pg_notify` | deny | создаёт внешний side effect вне result set |
| `txid_*` | deny | может выделять/наблюдать transaction IDs и создавать нагрузку |
| `pg_current_xact_id`, `pg_current_xact_id_if_assigned` | deny | выделяет либо раскрывает текущий transaction ID |
| `query_to_xml`, `query_to_xmlschema`, `query_to_xml_and_xmlschema`, `cursor_to_xml`, `cursor_to_xmlschema`, `ts_stat`, `ts_rewrite` | deny | выполняют SQL-текст из значения: строковый литерал недоступен AST и вызывает любое имя этого списка (S12-TARGET-02) |
| `pg_sleep`, `pg_sleep_for`, `pg_sleep_until` | allow | timeout/deadline — измеряемая граница; нужен cancellation corpus |

Qualified `pg_catalog.pg_notify(...)` и unqualified `pg_notify(...)`
отклоняются. Явно qualified `reporting.pg_notify(...)` не отклоняется только
по имени: права `EXECUTE`, grant audit и READ ONLY отвечают за реальную
возможность side effect. Такое различие является false-reject control для
безопасных пользовательских функций с совпавшим leaf-name и не применяется к
schema-independent family `dblink`.

Integration corpus создаёт этот positive control как временную
`reporting.pg_notify(text,text) RETURNS void IMMUTABLE` fixture, выдаёт
`EXECUTE` только тестовой target role и выполняет server `EXPLAIN`. Fixture
создаётся отдельным privileged setup, не кодом приложения; teardown обязан
вернуть schema, function и grants в исходное состояние и проверяется даже при
падении case. AST-only исключение для этого accepted case не допускается.

### 3.3 Ошибка и позиция

До обращения к target любая lexical, parse или AST ошибка возвращает API
error envelope:

```json
{
  "error_class": "sql_rejected",
  "message": "SQL отклонён",
  "details": {
    "message_key": "one_select_statement_required",
    "position": {"byte": 17, "line": 2, "column": 5}
  },
  "trace_id": "018f47e2-6d2c-7a70-8d6b-1dc93f124001"
}
```

`byte` — 0-based offset в исходном UTF-8 `sql_text`; line/column — 1-based
Unicode coordinates. `details.message_key` — стабильный machine-readable key,
не сырая ошибка parser. Для запрета без точной AST location position указывает начало
запрещённого node. pglast 8.4 не сообщает location для `InsertStmt`,
`UpdateStmt`, `DeleteStmt`, `MergeStmt`, `LockingClause` и syntax error в EOF;
для них `position=null`. `SELECT INTO` указывает location target `RangeVar`,
а `FuncCall.location` отображается через исходную UTF-8 карту.

Позитивный control corpus включает SELECT с CTE без DML, set operations,
LATERAL, nested block comments, quoted identifiers, повторными параметрами,
Unicode рядом с parameter и разрешённым `pg_sleep`. Ужесточение, которое
отклоняет этот corpus, считается дефектом.

## 4. Параметры

### 4.1 Типы v1 и wire form

`pg_type` параметра — одно из точных canonical names ниже. `smallint` включён,
потому что эталонный REF-2 использует `category_id smallint`. Input arrays,
domains, enums, `json/jsonb`, `bytea`, time without timezone и interval в v1
не поддерживаются. Input-набор не ограничивает отдельный закрытый output-набор
ниже.

| `pg_type` | допустимый `ui_type` | JSON request | psycopg value |
|---|---|---|---|
| `text` | `text` | string | `str` |
| `smallint` | `number` | integer number | `int`, range int16 |
| `integer` | `number` | integer number | `int`, range int32 |
| `bigint` | `number` | decimal string | `int`, range int64 |
| `numeric` | `number` | decimal string | `Decimal`, finite only |
| `boolean` | `boolean` | JSON boolean | `bool` |
| `date` | `date` | `YYYY-MM-DD` string | `date` |
| `timestamptz` | `datetime` | RFC 3339 string with offset | aware `datetime` normalized to UTC |
| `uuid` | `text` | canonical UUID string | `UUID` |

JSON number для bigint/numeric запрещён, чтобы JavaScript не терял точность.
NaN, Infinity, implicit string-to-number coercion и naive datetime запрещены.
Psycopg получает Python values и parameter mapping; значения никогда не
конкатенируются в SQL.
Каждое generated parameter expression в bind_sql и parse_sql оборачивается
в `CAST` к точному allowlisted `pg_type` из таблицы, включая NULL и repeated
occurrences. Тип не берётся из request value; пользовательский текст типа
не интерполируется. Сначала tokenizer сверяет names/metadata, затем renderer
строит typed placeholders и position maps (весь generated CAST указывает на
исходный `:`). Preview, seal и run используют одинаковый renderer; wrapper
служебные параметры имеют свои фиксированные типы.
S1b/S3a controls: `SELECT :p AS value`, metadata `integer`, значения 1 и
40000 дают одинаковый descriptor `integer`; `SELECT :p IS NULL AS value`
с nullable `p=null` исполняется успешно. Это устраняет зависимость descriptor
от выбранного psycopg OID для Python int и выводимость типа NULL.

Для output после canonical descriptor допустима только следующая таблица.
Значение `wire_type` в NDJSON header выводится из неё, а не из runtime Python
class. `json.dumps` использует UTF-8, `ensure_ascii=False`, `allow_nan=False` и
`separators=(",", ":")`; до него выполняется указанная нормализация.

| Output `pg_type` | `wire_type` | JSON token в `row.values` |
|---|---|---|
| `smallint`, `integer` | `integer` | JSON number из Python `int` в диапазоне соответствующего PostgreSQL type |
| `bigint` | `integer-string` | JSON string: знаковая base-10 запись без exponent и leading `+` |
| `numeric` | `decimal-string` | JSON string `format(value, "f")`; finite `Decimal`, без exponent и locale separators |
| `real`, `double precision` | `number` | finite JSON number из Python `float`; `NaN` и infinities запрещены |
| `boolean` | `boolean` | ровно JSON `true` или `false` |
| `text`, `varchar` | `string` | JSON string; control characters экранирует JSON encoder, literal CR/LF в NDJSON record нет |
| `date` | `date` | JSON string `YYYY-MM-DD` из `date.isoformat()` |
| `timestamp` | `timestamp` | JSON string `YYYY-MM-DDTHH:MM:SS.ffffff`, ровно шесть fractional digits, без offset |
| `timestamptz` | `timestamptz` | aware `datetime`, нормализованный в UTC; JSON string `YYYY-MM-DDTHH:MM:SS.ffffffZ` |
| `uuid` | `uuid` | lowercase canonical 8-4-4-4-12 JSON string |
| `bytea` | `base64` | RFC 4648 base64 JSON string со standard alphabet и padding, без prefix/line breaks |
| `T[]` | `array<wire_type(T)>` | вложенные JSON arrays той же размерности; каждый non-NULL leaf нормализуется по строке `T`, SQL NULL element становится JSON `null` |
| `json`, `jsonb` | `json-text` | JSON string с PostgreSQL textual representation: исходным для `json`, нормализованным сервером для `jsonb`; это не raw fragment внешнего NDJSON |

Execution cursor настраивает psycopg `json/jsonb` loaders вернуть UTF-8 text
серверного output function; serializer кодирует этот text как обычную внешнюю
JSON string и не передаёт driver `dict`, `list` или вложенный `Decimal` в
`json.dumps`.

`T[]` разрешён только при допустимом scalar `T`; multidimensional shape и
пустые arrays сохраняются. SQL NULL любой допустимой колонки всегда даёт JSON
`null` и не запускает type normalizer. Masked value всегда даёт JSON string
`"***"`. Единственное намеренное нарушение header type — строковый marker
`"…[truncated]"` при `cell_cap`; его позицию сообщает обязательный
`row.truncated_cells` из §§7.3 и 8.

Domain над поддержанным типом получает canonical `pg_type` базового типа:
PostgreSQL отдаёт базовый OID в RowDescription. Domain над неподдержанным
типом и массив над domain остаются неподдержанными. Любой descriptor type
вне таблицы — в том числе enum, composite, range/multirange, extension или
иной user-defined type — отклоняется после
получения descriptor, но до NDJSON/CSV header: run=`failed`,
`error_class=driver`, HTTP 502, `message_key=run.unsupported_output_type`.
Runtime type/adaptation failure поддержанного типа, out-of-range temporal или
non-finite numeric/float после NDJSON header завершает поток error trailer с
`error_class=driver` и `message_key=run.driver_error`; тот же сбой во время CSV
preflight возвращает обычный JSON 502 до response start, а после начала CSV
оставляет partial file и failed run по §13. Raw value не попадает ни в trailer,
ни в log; допустимы только `trace_id`, column position/name и canonical
`pg_type`. `Decimal`, `date`, `datetime`, `UUID`, bytes и их значения в arrays
сначала нормализуются по таблице и никогда не передаются напрямую в
`json.dumps`.

### 4.2 Required, defaults и allowed values

Порядок один для view, preview, drill и export:

1. JSON decoder отклоняет duplicate keys и неизвестные parameter names.
2. Отсутствующее значение заменяется `default_value`, если оно не NULL.
3. Если значения/default нет и `required=true`, возвращается
   `invalid_parameter` с именем.
4. Если `required=false`, отсутствие и явный JSON null дают SQL NULL.
   `required=true` запрещает также явный null.
5. Значение и default проходят один и тот же строгий adapter по `pg_type`.
6. Каждый элемент `allowed_values` валидируется тем же adapter при save/seal;
   runtime value сравнивается уже в canonical adapted form.

Drill применяет эти правила после immutable mapping. Default не подменяет
явное mapped NULL: NULL trigger вообще не создаёт drill-link.

### 4.3 Размеры и зарезервированные имена

| Ограничение | Значение v1 |
|---|---:|
| parameters на report | 100 |
| имя | 1–128 ASCII chars по grammar tokenizer |
| request parameter object | 256 KiB UTF-8 до adaptation |
| одно `text` value/default | 64 KiB UTF-8 |
| lexical form `numeric` | 256 ASCII chars |
| `allowed_values` на parameter | 1000 элементов и 256 KiB JSON |
| nesting JSON request | только плоский object name → scalar/null |

Prefix `__sqlplus_` зарезервирован для wrapper parameters и запрещён у
`draft_parameter.name` на application layer. Превышение любого лимита —
`invalid_parameter` HTTP 400; в сообщении присутствует parameter name, кроме
ошибки размера всего object (`name=null`).

`params_hash` — lowercase SHA-256 от JCS-JSON ограниченного request object
после NFC, но до type adaptation; ключи сортируются, defaults добавляются как
effective values. Bigint/numeric остаются canonical decimal strings. В run и
логах значения не сохраняются.

## 5. Wrapper SELECT, masking и sort

### 5.1 Descriptor и data wrappers

Для published revision сначала выполняется descriptor query с теми же bind
values и нулём строк:

```sql-example
SELECT q.*
FROM (
    <bind_sql>
) AS q
LIMIT %(__sqlplus_descriptor_limit)s;
```

`__sqlplus_descriptor_limit` всегда равен integer 0. Его cursor description
проверяется до отправки NDJSON header (§10). Затем строится data wrapper.
Descriptor и wire projection намеренно разделены: первый сохраняет исходный
`pg_type`, второй может вернуть bounded text для variable-width значения, не
меняя header contract.
Идентификаторы создаются только через `psycopg.sql.Identifier`;
direction/nulls выбираются из enum, а limits — bind values. Строковая
конкатенация клиентских имён запрещена.

```sql-example
SELECT
    left(q."visible_text"::text, %(__sqlplus_cell_chars)s)
        AS "visible_text",
    q."fixed_integer" AS "fixed_integer",
    left(encode(q."visible_bytea", 'base64'), %(__sqlplus_cell_chars)s)
        AS "visible_bytea",
    CASE WHEN false THEN q."masked_column"::text ELSE NULL END
        AS "masked_column"
FROM (
    <bind_sql>
) AS q
ORDER BY
    q."requested_sort" ASC NULLS LAST,
    q."stable_key" ASC NULLS LAST
LIMIT %(__sqlplus_limit)s
OFFSET %(__sqlplus_offset)s;
```

`__sqlplus_cell_chars=effective_cell_cap+1`. Для text/varchar и `json/jsonb`
bounded expression использует PostgreSQL text; `bytea` — RFC 4648 base64 без
переносов строк; array — `to_json(array)::text`. Переносы, которые может
добавить PostgreSQL base64 encoder, удаляются до `left`. Complete bounded
array после psycopg разбирается обратно как JSON array; oversized bytea/array
остаётся строковым marker и отмечается в `truncated_cells`. Fixed-width types
и NULL не переводятся в text. S3b проверяет production expressions для каждого
разрешённого variable-width family и совпадение header `pg_type` с отдельным
descriptor.

`__sqlplus_limit` связывается с `query_limit`, а не с cursor batch size. Для
view/preview/drill `remaining_row_cap = effective_row_cap - offset` (request с
`offset >= effective_row_cap` отклоняется до target),
`result_cap = min(effective_page_size, remaining_row_cap)` и
`query_limit = result_cap + 1`. Поэтому `row_cap` ограничивает всю выдачу по
absolute offset, а не каждый HTTP block отдельно. Для export client page отсутствует:
`result_cap = effective_row_cap`, `query_limit = effective_row_cap + 1`.
Служебная строка `+1` определяет наличие продолжения, но никогда не
сериализуется. Offset — integer `0..2147483647`; отрицательное/нецелое значение
отклоняется до target.

Projection содержит только `revision_column.visible=true`. Для
`sensitivity=none` и разрешённой PII выбирается исходное значение. Для
`secret` всегда, а для PII без `can_view_pii`, выбирается type-preserving
`CASE WHEN false THEN q.col ELSE NULL END`; serializer по server-side mask
bitmap заменяет этот NULL строкой `***`. Поэтому raw value не выходит из SQL
wrapper, а header сохраняет исходный `pg_type` и ставит `masked=true`.
Маскирование происходит до type-specific wire bound, точного `cell_cap`,
JSON/CSV serialization и `byte_cap`.

### 5.2 Нормализация сортировки

Default order — `report_revision.sort_contract` в сохранённом порядке. Каждый
элемент имеет `column`, `direction` (`asc|desc`), `nulls` (`first|last`) и
`tie_breaker`.

Client sort проходит правила:

1. список не длиннее 16 и не содержит duplicate columns;
2. каждая колонка существует в immutable `revision_column` и
   `sortable=true`;
3. direction/nulls принадлежат enums, а не свободному SQL;
4. из client prefix удаляются все колонки, помеченные `tie_breaker` в
   contract; порядок остальных client columns сохраняется;
5. после очищенного prefix всегда добавляется полная последовательность
   `tie_breaker` в contract order и с contract direction/nulls.

Если client просит сортировку непосредственно по key-column, запрос проходит
shape validation, но эта запись нормализуется к её позиции в обязательном
suffix; client direction/nulls для неё не меняют sealed contract. Если client
sort состоит только из key-columns, effective order равен полному
tie-breaker suffix. Таким образом stable key физически всегда находится после
пользовательских non-key sort columns и встречается в ORDER BY ровно один раз.

Пустой client sort использует весь default contract. Invalid sort возвращает
`invalid_parameter` с `name="sort"` и не достигает target. Уникальность key
columns была только эвристически проверена на preview; поэтому OFFSET между
разными запросами не даёт snapshot guarantee. `complete` относится к одной
странице. Keyset pagination остаётся v2.

## 6. Бюджеты и admission limits

### 6.1 Дефолты

Числа из `ACCEPTANCE.md` §7.7 перенесены без ослабления. KiB/MiB означают
степени 1024. `timeout_ms` — значение PostgreSQL `statement_timeout`.

| Ключ | view | preview | drill | export |
|---|---:|---:|---:|---:|
| `row_cap` | 500 | 200 | 500 | 200000 |
| `page_size` | 100 | 200 | 100 | — (client page отсутствует) |
| `byte_cap` | 8388608 | 2097152 | 8388608 | 67108864 |
| `cell_cap` | 65536 | 65536 | 65536 | 65536 |
| `timeout_ms` | 5000 | 5000 | 5000 | 60000 |
| `lock_timeout` | 1000 | 1000 | 1000 | 1000 |
| `idle_in_transaction_session_timeout` | 15000 | 15000 | 15000 | 65000 |
| `queue_timeout_ms` | 10000 | 10000 | 10000 | 10000 |
| `overall_timeout_ms` | 20000 | 20000 | 20000 | 120000 |
| `max_concurrency` per connection | 4 | 4 | 4 | 4 |
| `max_concurrent_runs` per user | 4 | 4 | 4 | 4 |

Cursor `fetch_size` — executor constant 500 строк во всех профилях, не budget
key и не SQL limit; последняя выборка уменьшается до остатка `query_limit`.
`page_size` view/drill приходит от AG Grid, default 100, preview использует
profile value 200; после resolution каждое значение не превышает effective
`row_cap`. У export нет `page_size`: он использует `result_cap = row_cap`, а
`fetch_size=500` задаёт только размер cursor fetch/CSV chunk.

`idle_in_transaction_session_timeout` и `overall_timeout_ms` добавлены здесь,
потому что ACCEPTANCE не задавал числа. Они не ослабляют его пороги:
statement, lock, queue, row, byte и cell defaults остались точными.

### 6.2 Разрешённые overrides и ceilings

Effective budget сохраняется целиком в `run.budget`. Resolution order:

1. profile defaults из таблицы;
2. более строгие значения `connection.default_budget`;
3. более строгие значения sealed `report_revision.budget` либо
   `export_budget`;
4. runtime `page_size` для view/drill, ограниченный effective `row_cap`, и
   optional `timeout_ms` для view, который может только уменьшить resolved
   `statement_timeout`; preview использует profile `page_size`, export эти
   runtime keys не использует.

«Более строгий» для всех числовых caps/timeouts означает меньшее положительное
значение. Каждый слой проверяется по своему потолку, а применяется к kind как
`min(profile, слой)`: значение выше профиля этого kind оставляет значение
профиля. Потолки слоёв:

- `connection.default_budget` действует на все kinds, поэтому его потолок —
  наибольшее значение профиля по каждому ключу, то есть export (200000 строк,
  64 MiB, 60000 ms и т. д.). Лимит 1000 строк ограничивает export, а view,
  drill и preview остаются на 500 и 200.
- report `budget` (view, drill, preview) — не выше профиля view; preview берёт
  из него `min(200, row_cap)` и `min(2 MiB, byte_cap)`. `export_budget` — не
  выше профиля export.
- runtime `page_size` и `timeout_ms` выше resolved значения, неизвестный
  ключ, не integer и значение вне потолка слоя — `400 invalid_request`.

Автор в draft может только понижать `row_cap`, `byte_cap`, `cell_cap`,
`timeout_ms` и `overall_timeout_ms`; остальные ключи меняет только admin.
Viewer не меняет budget, кроме `page_size` у view/drill и уменьшения
`timeout_ms` у view.

Hard ceilings v1 равны profile defaults для row/byte/cell/timeouts. Admin
может задать `connection.max_concurrency` от 1 до 32; default в
`DATA_MODEL.md` равен 4. Global `max_concurrent_runs` допускает admin config
1..16, default 4. В revision JSON сохраняются только report-level значения;
connection/user limits подмешиваются в `run.budget` для аудита.

`deadline_at` вычисляется один раз из времени создания run и
`overall_timeout_ms`. Queue wait получает минимум из `queue_timeout_ms` и
оставшегося overall time. Перед SQL `statement_timeout` также уменьшается до
оставшегося времени. Ни один retry не создаёт новый deadline внутри run.

## 7. Исполнение и ограничение памяти

На Windows launcher до создания asyncio loop устанавливает
`asyncio.WindowsSelectorEventLoopPolicy()` и проверяет, что runtime использует
`SelectorEventLoop`: psycopg 3.3 не поддерживает `ProactorEventLoop`. На macOS
используется стандартный loop. Эта настройка принадлежит process entry point,
а не request handler.

### 7.1 Pool и очередь

На каждый active `connection.id` создаётся lazy `psycopg_pool` с `min_size=0`
и `max_size=connection.max_concurrency`. Изменение connection generation или
секрета создаёт новый pool; старый перестаёт принимать leases и закрывается
после возврата текущих соединений. Lease не выдаётся на соединение, открытое
`POOL_MAX_LIFETIME_S` (час) назад или раньше: PostgreSQL не завершает
открытые sessions при NOLOGIN, REVOKE CONNECT или смене пароля, поэтому такое
соединение закрывается, и lease берёт другое или открывает новое в пределах
своего bound (S12-TARGET-03).

Pool reset — `DISCARD ALL` в reset callback `psycopg_pool` при каждом
возврате соединения. `ROLLBACK` снимает только transaction-local состояние:
session advisory locks, prepared statements и session settings, оставленные
run через target-side wrapper, иначе достались бы следующему lease. Соединения
`dblink` (named и unnamed) и кэш соединений `postgres_fdw` — память backend
этих extensions, `DISCARD ALL` их не закрывает: на PostgreSQL 16 они
переживают reset и отвечают следующему lease той же session до
`POOL_MAX_LIFETIME_S` (residual — `SECURITY.md`, срез S12-TARGET-02). Ошибка
reset закрывает соединение, а не возвращает его в pool (S12-TARGET-02).
Target connections не готовят statements автоматически
(`prepare_threshold=None`): psycopg замечает `DISCARD` только при первом
выполнении его текста, и statement, подготовленный позже, reset удалил бы на
сервере без ведома psycopg — следующее выполнение упало бы с
`InvalidSqlStatementName` (S12-TARGET-04).

До pool стоит bounded FIFO admission queue. Сначала request занимает user
slot, затем встаёт в FIFO конкретного connection; каждый request использует
ровно один target, поэтому этот порядок не образует lock cycle. Queue wait
входит в `duration_ms` и overall deadline. Ожидание user slot и connection
slot состязается с watcher disconnect/overall deadline, запущенным сразу после
commit run. Dequeue и выдача lease используют один atomic admission lock:
если disconnect выигрывает, waiter удаляется, user slot освобождается и target
connection не берётся; если lease уже выдан, включается target cancellation из
§9. Истечение отдельного queue budget первым даёт `queue_timeout`; истечение
overall deadline первым даёт `timeout`. В обоих случаях waiter и user slot
освобождаются без target lease.

### 7.2 Транзакция target

После выдачи connection backend выполняет одну target transaction:

```sql-example
BEGIN READ ONLY;
SET LOCAL statement_timeout = '<effective milliseconds>ms';
SET LOCAL lock_timeout = '<effective milliseconds>ms';
SET LOCAL idle_in_transaction_session_timeout = '<effective milliseconds>ms';
SET LOCAL timezone = 'UTC';
SET LOCAL standard_conforming_strings = on;
```

Значения генерирует backend из проверенных integers; author SQL их не задаёт.
`search_path` принадлежит конфигурации целевой роли и grant audit. После
descriptor query открывается named server-side cursor для data wrapper.

### 7.3 Rows, cells и bytes

Backend вызывает fetch не более чем по 500 строк, но сериализует по одной
строке и не собирает полную страницу. Для variable-width cell устойчивый
порядок такой:

1. отдельный descriptor уже зафиксировал исходный `pg_type`;
2. data wrapper применяет server-side mask, затем type-specific text projection
   из §5.1 и `left(..., cell_cap+1)` **до** передачи value в psycopg;
3. psycopg получает не более `cell_cap+1` PostgreSQL characters; worst case
   UTF-8 для одного входа — примерно `4 × (cell_cap+1)` bytes;
4. Python выполняет incremental UTF-8 encoding и точный byte check;
5. если encoded cell больше `cell_cap`, оставить prefix, который вместе с
   UTF-8 `…[truncated]` укладывается в cap и не разрезает code point;
6. сериализовать row в JSON/CSV и проверить remaining `byte_cap` до отправки.

Cell truncation ставит page completeness `truncated`. Для binary/нестрокового
значения marker становится строковым wire value, а обязательный массив
`row.truncated_cells` содержит zero-based position этой колонки. Массив для
каждой row отсортирован, не содержит повторов и пуст, если обрезки нет; header
остаётся неизменяемым descriptor и runtime-флагов не содержит. Нельзя сначала
получить raw variable-width value в driver и затем обрезать: S1b4 показал RSS
delta около 144 MiB для одной 50 MB cell против 0.9258 MiB Windows и
1.1445 MiB iMac при server bound.

Для NDJSON `byte_count` — число UTF-8 bytes header и успешно отправленных row
records, включая LF separators, но без trailer; serializer заранее резервирует
максимальный bounded trailer. CSV считает BOM/header/data records по §13 и не
имеет trailer. Row, который не помещается, не отправляется; после хотя бы одной
отправленной data row результат заканчивается `succeeded/truncated`.

Если source непуст, но при `row_count=0` первая bounded row не помещается,
успешный ответ не имел бы progress. Для NDJSON уже отправленный header
закрывается error trailer и run становится `failed/byte_cap`. Export до начала
CSV делает preflight bounded header + первой bounded data row по §13, поэтому
в той же ситуации не отправляет ни одного CSV byte и возвращает обычный JSON
422 `failed/byte_cap`. Если NDJSON header с минимальным error trailer либо
bounded CSV header сам по себе не помещается, ошибка также возвращается до
streaming header.

`row_count` считает только строки, отправленные клиенту. Строка `cap+1`, row,
не вошедший по byte cap, и частично сформированный row не считаются.

### 7.4 Completeness

| Значение | Условие |
|---|---|
| `complete_empty` | отправлено 0 rows, source исчерпан, caps не сработали |
| `complete` | source исчерпан в этой странице, ни row/cell/byte cap не сработал |
| `truncated` | обнаружена `cap+1`, сработал byte cap или хотя бы один cell cap |

Это page-level результат. `complete` при `offset>0` ничего не утверждает о
предыдущих страницах. Изменение target между OFFSET-запросами может дать
повторы или пропуски; snapshot между HTTP requests в v1 не удерживается.
Финальность определяется `truncation_reasons`, а не одним completeness:

- `row_cap` — terminal: клиент принимает rows, ставит
  `lastRow=offset+row_count` (на последовательной выдаче это effective
  `row_cap`) и больше не запрашивает этот result;
- `page_size` или `byte_cap` без `row_cap` — nonterminal при положительном
  progress; следующий request начинает с `offset+row_count`;
- один `cell_cap` без `page_size`, `row_cap` и `byte_cap` означает, что source
  исчерпан, поэтому block terminal с `lastRow=offset+row_count`; вместе с иной
  причиной он наследует её terminal/nonterminal смысл.

`page_size` и `row_cap` взаимоисключающие причины одной строки `cap+1`.
`truncated` с нулевым progress запрещён как protocol failure.

## 8. NDJSON streaming contract

Для view/preview/drill выбран NDJSON, потому что server может выдать header,
неограниченно добавлять bounded row records и завершить trailer без
материализации массива. AG Grid block datasource собирает не более
`page_size` rows и вызывает success callback только после валидного trailer.

Content type: `application/x-ndjson; charset=utf-8`. Каждая запись — один JSON
object без literal LF внутри и завершается байтом LF. Порядок строго такой:

```text
{"type":"header","trace_id":"...","columns":[...],"page":{"offset":0,"size":100}}
{"type":"row","index":0,"values":[...],"links":[...],"truncated_cells":[]}
{"type":"row","index":1,"values":[...,"…[truncated]"],"links":[],"truncated_cells":[2]}
{"type":"trailer","completeness":"truncated","stats":{"duration_ms":12,"row_count":2,"byte_count":301},"truncation_reasons":["cell_cap"],"error":null}
```

Header fields:

- `trace_id` совпадает с `run.trace_id`;
- `columns` идут по `revision_column.position` среди visible columns и имеют
  `name`, `label`, `pg_type`, `wire_type`, `format`, `masked`;
- `page.offset` — request offset, `page.size` — effective page size.

Row `values` позиционно соответствует header. `links` содержит только
разрешённые server-generated descriptors: `revision_link_id`, `trigger_column`,
`label`, `target_slug`, `params`. `trigger_column` — exact visible header name;
client группирует descriptors по нему, а не по label или порядку links.
PUT/seal требуют visible trigger и visible mapping sources, поэтому все
source values доступны в одной visible projection. Для каждого link отдельно
NULL/обрезанный trigger или обрезанная mapping source исключает descriptor;
другие links строки сохраняются. Masked sources запрещены metadata validation.
`truncated_cells` обязателен в каждой row и содержит отсортированные уникальные
zero-based индексы `columns`, где исходный wire value заменён строковым marker;
для необрезанной row это `[]`. Поэтому поздняя runtime-обрезка локально видна и
не требует изменения уже отправленного header.

Успешный trailer обязателен. `truncation_reasons` — subset
`["page_size","row_cap","byte_cap","cell_cap"]`. Обнаруженная служебная
строка `cap+1` даёт `page_size`, когда effective page меньше effective
`row_cap`, иначе `row_cap`; у export это всегда `row_cap`. Хотя бы один
непустой `row.truncated_cells` обязательно добавляет `cell_cap` и даёт
`completeness=truncated`. Сначала backend закрывает/очищает target transaction
и выигрывает conditional terminal UPDATE, затем отправляет успешный trailer.
Поэтому сразу после trailer
`GET /runs/{trace_id}` видит terminal state.

Datasource обрабатывает успешный trailer так:

- `complete` принимает rows и передаёт AG Grid конечный
  `lastRow=offset+row_count`;
- `complete_empty` передаёт `lastRow=offset` и завершает datasource;
- `truncated/row_cap` принимает rows, показывает terminal cap indicator и
  передаёт конечный `lastRow=offset+row_count`;
- `truncated` только из-за `cell_cap` также terminal: rows принимаются с cell
  indicator и конечным `lastRow`;
- `truncated/page_size` или `truncated/byte_cap` накапливает rows внутри
  текущего `getRows(startRow,endRow)` и показывает truncation indicator. До
  заполнения grid block adapter делает следующий bounded POST с
  `offset=startRow+accumulated_count` и оставшимся `page_size`. Только полный
  block передаётся success callback с unknown `lastRow`; EOF передаёт
  накопленный неполный block с конечным `lastRow`;
- ошибка отбрасывает весь текущий block. Нулевой progress при nonterminal
  truncated — protocol failure. Abort/sort change отменяет всю
  последовательность; старый AG Grid request получает `failCallback()`, а
  generation guard игнорирует его поздний completion.

Datasource останавливается на `complete`, `complete_empty`, terminal
`truncated/row_cap`, terminal cell-only truncation либо error. Причины
`page_size`/`byte_cap` сами по себе продолжают выдачу.

Если ошибка произошла после header, HTTP status уже остаётся 200, но последняя
валидная строка — error trailer:

```json
{"type":"trailer","completeness":null,"stats":{"duration_ms":91,"row_count":17,"byte_count":2401},"truncation_reasons":[],"error":{"error_class":"timeout","message_key":"run.timeout","retryable":true}}
```

AG Grid отбрасывает частичный block при error trailer. EOF без trailer —
transport failure `connection`; клиент не показывает частичные rows как
успешные. Ошибка до header возвращается обычным JSON error с HTTP status из
§12 и не меняет framing на NDJSON.

## 9. Cancellation и graceful shutdown

### 9.1 HTTP disconnect и deadline

Сразу после commit run backend запускает отдельную async task, которая следит
за ASGI disconnect и overall deadline на всём пути: до user slot, в connection
queue и во время target operation. Она не зависит от task, ожидающей admission
или занятой cursor fetch. Первое событие устанавливает единственную
cancellation cause.

Если target lease ещё не выдан, watcher под тем же admission lock удаляет
waiter, освобождает уже занятый user slot и выполняет conditional terminal
UPDATE: `cancelled/cancelled` для disconnect/shutdown либо `failed/timeout` для
overall deadline. Ни DNS/connect, ни pool reset в этой ветке нет. Гонку с
выдачей lease выигрывает ровно одна сторона; после выдачи connection watcher
вызывает `await connection.cancel_safe()` из отдельной asyncio task и выполняет
полный cleanup ниже.

Cleanup обязателен в следующем порядке:

1. отправить cancel;
2. дождаться завершения текущего psycopg operation;
3. выполнить `ROLLBACK`;
4. выполнить pool reset; при любой ошибке закрыть connection, а не возвращать;
5. освободить connection и user slots;
6. conditional UPDATE `running -> cancelled` с `error_class=cancelled` для
   disconnect/shutdown либо `running -> failed`/`timeout` для deadline.

Reaper может выиграть гонку; тогда terminal UPDATE вернёт 0 строк и его
`aborted/deadline_reaper` не перезаписывается.

Норматив M-CANCEL: не позднее 5 секунд после реального socket disconnect
одновременно истинны три условия: отменяемый statement больше не active,
backend не держит открытую transaction, и следующий короткий query того же
target pool успешен без restart API. `run.status=cancelled`. Pool backend
может остаться в `pg_stat_activity`, его `query` может быть непустым или
`ROLLBACK`; исчезновение pid и пустая query не требуются. `/health/ready`
проверяет assist pool и не является доказательством reuse target pool.

Named cursor получает уникальное имя, связанное с `trace_id`; test harness
запоминает это имя и backend PID. Во время fetch `pg_stat_activity.query`
может содержать `FETCH FORWARD ... FROM "<cursor>"`, поэтому сопоставление не
требует видимого исходного SELECT.

### 9.2 Graceful shutdown

Process launcher перехватывает SIGTERM/Windows equivalent и передаёт событие
приложению; стандартный signal handler uvicorn не начинает выход раньше
приложения. Admission gate атомарно переходит в `draining`; новые view,
preview, drill и export получают 503 и target connection не берётся. Уже
активным runs даётся 30 секунд. Завершившиеся штатно сохраняют outcome; после
30 секунд всем оставшимся посылается cancel с cause `shutdown`, они получают
`run.status=cancelled`. Только после drain/cancel и terminal updates launcher
ставит `server.should_exit=true`. Process должен завершиться не позднее 35
секунд от сигнала, если отмены укладываются в своё ожидание (замеры S14a —
30,4–31,4 с). Export и active extension asks подчиняются тем же правилам.

Launcher — console script `sqlplus serve`, который запускает развёртывание; на
Windows эквивалент SIGTERM — `CTRL_BREAK_EVENT` группе процессов, а не
`TerminateProcess` (его дают `taskkill /F` и `Popen.terminate`). Повторный
сигнал во время drain ничего не меняет, код выхода 0. Клиент run, отменённого
по `shutdown`, ещё подключён, поэтому после `cancel_safe()` body получает 2
секунды, чтобы закончить свой ответ: HTTP 499 `cancelled` до начала ответа
либо trailer `cancelled` после NDJSON header. Немедленная отмена задачи body,
которую `BaseHTTPMiddleware` запускает отдельно, давала HTTP 500 `internal`
(S14a). Body, не уложившийся в окно, отменяется; у disconnect окна нет. Если
cleanup после отмены дольше 4 секунд, выход не ждёт: run остаётся `running`,
и его завершает reaper (§11.3). После `should_exit` uvicorn закрывает
соединения не дольше `timeout_graceful_shutdown=4` секунд.

Жёсткий предел по таймаутам кода — 44 секунды: drain 30, ожидание отмены 4,
`timeout_graceful_shutdown` 4, затем teardown lifespan — `drain(0)` ждёт
отмену ещё 4, пулы целей закрываются за 1 (все сразу), пул `assist` — за 1.
Его достигает только отмена, не уложившаяся в ожидание; 35 секунд §7.5
`ACCEPTANCE.md` относятся к случаю, когда отмены укладываются. Шаги без
таймаута (тик uvicorn, teardown `asyncio.run`, выход интерпретатора) в 44
секунды не входят: systemd добивает группу SIGKILL через `TimeoutStopSec=60`
(`deploy/systemd/sqlplus.service`, тест сверяет его с суммой из исходников). Run,
оставшийся `running` после такого выхода, закрывает reaper.

## 10. Schema drift

### 10.1 Canonical descriptor

До NDJSON header/CSV header descriptor cursor возвращает ordered
`(name, type_oid, type_modifier)`. Canonical type берётся только из literal
table pg_catalog built-ins ниже; `type_modifier` в name не входит. Их OID fixed
между PostgreSQL versions, но OID никогда не входит в fingerprint:

| scalar OID | `pg_type` | array OID | array `pg_type` |
|---:|---|---:|---|
| 16 | `boolean` | 1000 | `boolean[]` |
| 17 | `bytea` | 1001 | `bytea[]` |
| 20 | `bigint` | 1016 | `bigint[]` |
| 21 | `smallint` | 1005 | `smallint[]` |
| 23 | `integer` | 1007 | `integer[]` |
| 25 | `text` | 1009 | `text[]` |
| 114 | `json` | 199 | `json[]` |
| 700 | `real` | 1021 | `real[]` |
| 701 | `double precision` | 1022 | `double precision[]` |
| 1043 | `varchar` | 1015 | `varchar[]` |
| 1082 | `date` | 1182 | `date[]` |
| 1114 | `timestamp` | 1115 | `timestamp[]` |
| 1184 | `timestamptz` | 1185 | `timestamptz[]` |
| 1700 | `numeric` | 1231 | `numeric[]` |
| 2950 | `uuid` | 2951 | `uuid[]` |
| 3802 | `jsonb` | 3807 | `jsonb[]` |

Domain над поддержанным базовым типом приходит в RowDescription с его OID и
получает его canonical `pg_type`. Domain над неподдержанным типом и массив над
domain остаются неподдержанными. Любой другой OID, включая enum,
composite/record, range/multirange, `name`, `bpchar`, `oid`,
interval/time/timetz/money, extension type либо array unsupported element
type, завершает run `failed/driver` с
`message_key=run.unsupported_output_type` до header. Ordered массив
`{name, pg_type}` NFC-normalizes names and type strings and проходит RFC
8785/JCS и SHA-256 алгоритм из `DATA_MODEL.md`; результат сравнивается с
`report_revision.schema_fingerprint`.

Имена, число, порядок или canonical types должны совпасть точно. Duplicate
aliases и `?column?` запрещаются ещё на preview/seal. OID сам в fingerprint не
входит, потому что extension/user type OID различается между databases.

При несовпадении до header:

- target transaction откатывается;
- run завершается `failed`, `error_class=schema_drift`;
- фактически увиденный hash пишется в `schema_fingerprint_seen`;
- клиент получает HTTP 409 без rows.

Preview не выдаёт drift error: он показывает новые columns и атомарно
обновляет draft metadata/fingerprint только в successful terminal transaction
§1.2 при совпадении expected version, увеличивая version на 1.
S4a controls: timeout после descriptor не создаёт seal-ready marker;
concurrent PUT/preview и проигрыш terminal CAS отмене/reaper не меняют metadata.
Два успешных preview одной expected version не могут оба захватить metadata.

### 10.2 Catalog flag

Новая колонка report не нужна. Catalog вычисляет `schema_drift=true`, если для
текущего `published_revision_id` существует более новый run с
`error_class=schema_drift`, чем последний succeeded run с совпавшим
`schema_fingerprint_seen`. Успешный run после восстановления target снимает
флаг. Для выборки используются `run_revision_started_idx` и
`run_error_started_idx`; admin journal показывает исходный drift run.

S1b4 подтвердил разделение descriptor и bounded data projection, но не полный
canonical OID-to-name mapping для built-ins, typmods, domains и массивов.
S3b обязан проверить одинаковые canonical `{name, pg_type}` на Windows и iMac;
OID в fingerprint не входит. Unsupported user/extension type отклоняется до
header как `failed/driver`.

## 11. Жизненный цикл `run` и fail-closed

### 11.1 Создание

Backend открывает assist transaction, проверяет session/CSRF и разрешения,
разрешает immutable target, ограничивает raw params, вычисляет `params_hash`
и effective budget. Затем вставляет и commit:

- `trace_id` — новый UUID;
- ровно один из `revision_id`/`draft_id` согласно kind;
- `connection_id`, кроме допустимого NULL у `ext`;
- `status=running`, `completeness=NULL`, `error_class=NULL`;
- `started_at` и стабильный `deadline_at`;
- effective `budget`, `params_hash`, `sql_hash`.

Валидация типов, queue и target execution происходят после commit run, но до
target connection для ошибок admission. Любой их исход фиксируется
conditional terminal UPDATE. Ошибка до того, как известен безопасный target
(например invalid session/CSRF), может не иметь run, но всё равно имеет
response `trace_id` в structured log.

Если assist недоступен либо INSERT/commit не подтверждён, backend возвращает
503 и не делает DNS/connect к target. Потерянное подтверждение commit
разрешается чтением run по `trace_id`; второй run не создаётся.

### 11.2 Terminal ownership

Допустимы только переходы из `DATA_MODEL.md`:

| Outcome | `status` | `completeness` | `error_class` |
|---|---|---|---|
| normal rows | `succeeded` | `complete` или `truncated` | NULL |
| normal zero rows | `succeeded` | `complete_empty` | NULL |
| validation/target error | `failed` | NULL | соответствующий class |
| disconnect/shutdown | `cancelled` | NULL | `cancelled` |
| abandoned after deadline | `aborted` | NULL | `deadline_reaper` |

Executor, cancellation и normal completion используют один `UPDATE ... WHERE
status='running' RETURNING`. Ноль строк означает проигранную гонку и не даёт
права переписать terminal outcome. `row_count`, `byte_count`, `duration_ms` и
`schema_fingerprint_seen` отражают только данные, наблюдённые победителем.

### 11.3 Reaper

Overall deadline watcher должен отменить живой target сразу по deadline.
Reaper страхует crashed worker. Каждая reaper-операция один раз вычисляет
stable cutoff `operation_now - reaper_grace` и передаёт его параметром в SQL
из `DATA_MODEL.md`; raw `clock_timestamp()` в predicate запрещён.

`reaper_grace_ms=5000`. S1b3 подтвердил запас: raw-socket cancel p95
27.3578 ms на Windows и 11.8627 ms на iMac, с закрытой transaction и успешным
reuse target pool. Reaper пишет `aborted/deadline_reaper`, а не `cancelled`.

В развёртывании reaper — `sqlplus maintenance reap` по таймеру (`API.md`
«Maintenance CLI», S14a2). Кроме crashed worker он завершает run, чей
cleanup пережил ожидание shutdown (§9.2).

## 12. Error classes

HTTP status применяется, если ошибка известна до streaming response start.
После NDJSON header сохраняется HTTP 200 и передаётся error trailer. После CSV
header trailer запрещён: partial file не считается успешным, а failed outcome
читается через status endpoint. При disconnect ответа нет. `retryable` —
подсказка клиенту, не автоматический бесконечный retry.

| `error_class` | HTTP до header | retryable | message key | Terminal status / примечание |
|---|---:|---|---|---|
| `invalid_parameter` | 400 | false | `run.invalid_parameter` | failed; `details.name` — parameter name, `"sort"` либо null для ошибки всего parameters object |
| `denied` | 403 | false | `run.denied` | failed либо pre-run guard |
| `sql_rejected` | 422 | false | `run.sql_rejected` | failed; author position |
| `timeout` | 504 | true | `run.timeout` | failed; statement/overall deadline |
| `byte_cap` | 422 | false | `run.byte_cap_too_small` | failed до header либо при zero-row progress; после хотя бы одной data row — succeeded/truncated |
| `queue_timeout` | 503 | true | `run.queue_timeout` | failed; target не взят |
| `schema_drift` | 409 | false | `run.schema_drift` | failed; требуется preview/seal или repair target |
| `draft_conflict` | 409 | false | `run.draft_conflict` | failed; preview version изменилась до header либо при terminal metadata commit; после header — error trailer при HTTP 200 |
| `connection` | 503 | true | `run.connection_unavailable` | failed; connect/reset/network |
| `driver` | 502 | false | `run.unsupported_output_type` до header; иначе `run.driver_error` | failed; неизвестный descriptor либо DB/adapter error |
| `cancelled` | 499 internal | false | `run.cancelled` | cancelled; при disconnect HTTP ответа нет; при shutdown клиент получает 499 до начала ответа, после header — trailer |
| `deadline_reaper` | 504 via status | true | `run.deadline_reaper` | aborted; только reaper |

`byte_cap` из списка ARCHITECTURE обычно не является ошибкой: если после header
отправлена хотя бы одна data row, cap завершает run как `succeeded/truncated`
без `run.error_class`; причина есть в NDJSON trailer либо в status экспорта.
Class нужен для невозможного framing и для nonempty source, у которого в
budget не помещается первая bounded row. NDJSON сообщает второй случай error
trailer после header; export обнаруживает его preflight-проверкой и возвращает
обычный JSON 422, не начиная CSV. Оба пути совместимы с
`run_error_state_ck`.

Classification priority при SQLSTATE 57014 зависит от причины cancel:
зафиксированный client/shutdown signal даёт `cancelled`; истёкший
statement/overall timeout даёт `timeout`. Неизвестная target SQL error после
валидированного SELECT даёт `driver`; loss of connection — `connection`.
Reaper никогда не переclassifies уже terminal run.

## 13. Отличия export и CSV

Export повторяет guard, parameter adaptation, AST validation, descriptor,
sort, masking, queue, deadline и cancellation обычного view. Отличия:

1. нужны `report_acl.can_view`, `can_export` и
   `report_revision.export_allowed=true`;
2. используется `export_budget`: `result_cap=effective row_cap` (default
   200000), `query_limit=result_cap+1`, cursor `fetch_size=500`;
3. Для начатого stream Content-Type — `text/csv; charset=utf-8`; trace всегда
   передаётся заголовком `X-SQLplus-Trace-Id`, включая preflight JSON error;
4. request flag `bom=true` добавляет UTF-8 BOM, default false;
5. CSV имеет одну header row и RFC 4180 quoting с CRLF record separator;
6. NDJSON trailer отсутствует, final outcome читается через
   `GET /runs/{trace_id}`;
7. до HTTP response start backend сериализует bounded header и получает не
   более одной bounded первой data row для byte-cap preflight.

Порядок преобразования каждого field, включая header: disclosure mask →
type-specific text → formula guard → cell cap → RFC 4180 quoting. Поэтому
защитный apostrophe входит в `cell_cap`, а quoting остаётся последним шагом.
Правила текста:

| Тип | CSV representation |
|---|---|
| NULL | пустое поле |
| пустая строка | `""` |
| `numeric` | fixed decimal без exponent и locale separators |
| `real`, `double precision` | кратчайшая десятичная запись, которая читается обратно в то же значение; exponent возможен (`1e+21`) |
| `date` | ISO 8601 `YYYY-MM-DD` |
| timestamp/timestamptz | ISO 8601; timestamptz normalizes to UTC с `Z` |
| array | PostgreSQL text representation |
| `bytea` | PostgreSQL hex form: `\x` и hex в нижнем регистре |
| boolean | `true` / `false` |
| masked | `***` |

Header cell — `revision_column.label` видимой колонки. Array и `bytea`
приводит к тексту data wrapper на target, до `cell_cap + 1` символов: array —
`::text`, `bytea` — `'\x' || encode(…, 'hex')`, поэтому hex-форма не зависит
от `bytea_output`. Элементы array выводятся по настройкам session target.
Non-finite `real`, `double precision` и `numeric` дают `driver`, как в view.

Field берётся в кавычки, только если содержит `"`, `,`, CR или LF. Record из
одного NULL-поля записывается как `""`, чтобы не стать пустой строкой файла.
Field длиннее `cell_cap` у `text`, `varchar`, `json`, `jsonb` обрезается до
prefix с маркером `…[truncated]`, у остальных типов заменяется маркером;
обрезанная header cell на completeness не влияет.

Если итоговое textual field начинается с `=`, `+`, `-` или `@`, перед ним
добавляется ASCII apostrophe. Так же apostrophe встаёт перед каждым из этих
символов внутри field, если перед ним `;`, TAB, CR или LF, между ними
допускаются только `"`: reader, который режет по одному из них (Excel — по
разделителю списка локали и TAB), начинает там ячейку, кавычки внутри неё не
учитывает и снимает одну ведущую. Это делается после numeric/date conversion, но
до `cell_cap` и CSV quoting. То же правило обязательно для каждой header cell:
sealed revision metadata задаёт author и она не является trust boundary. S9
проверяет каждый из четырёх prefixes отдельно в header и data, а также safe
control без префикса.

Export wrapper связывает `__sqlplus_limit=query_limit=effective row_cap+1` и
читает максимум столько строк независимо от `fetch_size=500`; при default он
читает максимум 200001, но отправляет не более 200000 data rows. Header не
входит в row count. `byte_cap` считает фактические UTF-8 bytes, включая
BOM/header/CRLF.

Preflight применяет тот же порядок field-преобразований к header и первой data
row, что и streaming path. Outcomes закрыты:

- bounded header не помещается либо source непуст и `header + first row`
  превышает `byte_cap`: CSV response не начинается, клиент получает
  `application/json` HTTP 422, run=`failed/byte_cap`, `row_count=0`;
- source пуст и bounded header помещается: отправляется header-only CSV, run
  становится `succeeded/complete_empty`;
- первая data row помещается: header и row отправляются, затем streaming
  продолжается по cursor; последующий byte/row/cell cap сохраняет валидный CSV
  и даёт `succeeded/truncated`.

CSV trailer никогда не добавляется. При mid-stream driver error файл неполон,
run становится failed; клиент не должен импортировать его как успешный. UI
после закрытия потока всегда читает status endpoint и явно показывает
truncation/error.

Rows уходят в response частями: serialized rows копятся до границы fetch или
до 64 KiB, поэтому память процесса не зависит от числа строк. У failed и
cancelled run `row_count` и `byte_count` считают только отправленные части;
строки, сериализованные после последней отправленной части, в счёт не входят.

## 14. Evidence S1b и обязательные product controls

Полная таблица «предположение → результат → изменение контракта» находится в
`EVIDENCE.md`. Пробы не импортируются продуктом; доказанные свойства повторяются
integration tests соответствующего слайса.

1. **Tokenizer, pglast и две SQL-формы — доказано.** 121 case и 233 tests PASS
   на Windows и iMac, включая states, Unicode positions, DML CTE, locks,
   multiple statements, deny-list, metadata mismatch и совпадение фактически
   отправленного psycopg SQL с `parse_sql`. S3a переносит корпус целиком.
2. **Psycopg `%` — доказано.** Авторский `%` удваивается только в `bind_sql`;
   обе ветки с author binds и без них получают service mapping. S3a сохраняет
   exact modulo/LIKE/string/comment controls.
3. **Function false-positive control — доказано с fixture.** S3a создаёт
   временную `reporting.pg_notify(text,text) IMMUTABLE` только privileged test
   setup, выдаёт минимальный `EXECUTE`, выполняет server `EXPLAIN` и проверяет
   teardown schema/function/grants даже после failure. Приложение fixture не
   создаёт; AST-only исключения нет.
4. **Canonical output types — частично доказано.** S1b4 подтвердил отдельный
   descriptor и type-specific bounded projection. Полный OID-to-name/wire
   corpus из §10.2, REF-1 и unsupported-type pre-header error остаются DoD S3b.
5. **READ ONLY, pool, cursor и Windows loop — доказано.** На обеих машинах
   прошли transaction GUC, named cursor и reuse. S2a ставит Selector policy до
   создания Windows loop; S3b проверяет абсолютный `row_cap`,
   `remaining_row_cap`, fetch ≤500 и export `row_cap+1`.
6. **ASGI disconnect — доказано.** Direct cancel и raw-socket cases PASS на
   обеих машинах. S3b использует `await cancel_safe()`, связывает run с cursor
   name и backend PID, допускает active `FETCH`, закрывает transaction и
   подтверждает reuse того же target pool по `M-CANCEL`.
7. **Cell/byte memory — доказано для алгоритма.** S1b4 подтвердил SQL bound до
   psycopg и точный Python UTF-8 cap: 50 MB cell дала RSS delta 0.9258 MiB на
   Windows и 1.1445 MiB на iMac. S3b повторяет text/json/jsonb, bytea и array
   expressions, descriptor fidelity, marker и `truncated_cells`; S9 повторяет
   три CSV boundary outcome.
8. **NDJSON browser adapter — доказано на Windows.** Шесть Playwright cases
   подтвердили framing, unknown/final `lastRow`, sort reset, abort/stale guard,
   terminal `row_cap` и клавиатуру. `page_size`/`byte_cap` продолжают выдачу при
   progress; `row_cap` и cell-only truncation завершают datasource. S6a
   повторяет это с product API и обязательным canonical JSON/base64url codec.
9. **SQL ordering и schema drift — не доказаны synthetic UI.** S3b проверяет
   validated identifiers, composite tie-breaker, absolute LIMIT/OFFSET и drift
   до header; S6a проверяет browser reset/abort поверх реального endpoint.
10. **Reaper grace — подтверждено.** `reaper_grace_ms=5000` имеет большой запас
    против cancel p95 27.3578 ms Windows / 11.8627 ms iMac. S3b всё равно
    проверяет гонку conditional terminal UPDATE с crashed-worker reaper.
11. **Shutdown ownership — доказано.** Application-owned admission drain,
    cancel после 30 s и только затем `server.should_exit` прошли на обеих
    машинах. S14a: процесс `sqlplus serve` из console script и сигнал ОС
    (SIGTERM на iMac, `CTRL_BREAK_EVENT` на Windows) — export 499 через 30 s,
    процесс исчез через 30.42 s на iMac и 30.53–30.66 s на Windows (§9.2).
    Active extension asks проверяет X1.

## Изменения DATA_MODEL

В `run_error_class_ck` добавлен `draft_conflict`: optimistic race preview
происходит после создания run, поэтому требует допустимого terminal
`failed/draft_conflict`. Новые колонки не нужны. Все выбранные profile keys
помещаются в существующие `report_draft.budget`, `report_revision.budget`,
`export_budget`, `connection.default_budget` и `run.budget`; catalog drift flag
выводится из `run`, поэтому новая mutable колонка не нужна. Seal-алгоритм также
теперь явно требует равенство tokenizer `ordered_names` и имён
`draft_parameter`; это application guard, а не изменение DDL shape.

## Сверка требований

- четыре пути и их различия заданы sequence diagrams;
- tokenizer определён state machine, включая E/U& strings, nested comments,
  dollar tags, casts, slices, repeats, Unicode adjacency, `%` и positions;
- AST walk рекурсивен и содержит обязательный deny-list с false-reject control;
- параметры имеют закрытый v1 type set, wire mapping и численные size limits;
- wrapper задаёт projection/masking/sort/tie-breaker/LIMIT/OFFSET без SQL
  interpolation;
- budget defaults не ослабляют ACCEPTANCE; очередь входит в общий deadline;
- NDJSON framing, mid-stream errors, cancellation, drift и run ownership
  определены до уровня реализации;
- export фиксирует CSV representation, formula guard и status lookup;
- результаты S1b и оставшиеся product integration controls разделены в §14 и
  `EVIDENCE.md`; недоказанные свойства не считаются завершёнными.
