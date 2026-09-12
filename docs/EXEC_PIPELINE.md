# SQLplus v1 — governed execution pipeline

Статус: контракт S1a2 для реализации S3a/S3b, S6a, S8 и S9. Документ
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

Это правило provisional до psycopg-spike: S1b должен доказать, что оператор
`%`, LIKE-pattern, quoted text и comments доходят до PostgreSQL без изменения
через service mapping как при непустом, так и при пустом author mapping.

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
| `pg_sleep`, `pg_sleep_for`, `pg_sleep_until` | allow | timeout/deadline — измеряемая граница; нужен cancellation corpus |

Qualified `pg_catalog.pg_notify(...)` и unqualified `pg_notify(...)`
отклоняются. Явно qualified `reporting.pg_notify(...)` не отклоняется только
по имени: права `EXECUTE`, grant audit и READ ONLY отвечают за реальную
возможность side effect. Такое различие является false-reject control для
безопасных пользовательских функций с совпавшим leaf-name и не применяется к
schema-independent family `dblink`.

### 3.3 Ошибка и позиция

До обращения к target любая lexical, parse или AST ошибка возвращает:

```json
{
  "error_class": "sql_rejected",
  "message": "one_select_statement_required",
  "position": {"byte": 17, "line": 2, "column": 5}
}
```

`byte` — 0-based offset в исходном UTF-8 `sql_text`; line/column — 1-based
Unicode coordinates. Message — стабильный machine-readable key, не сырая
ошибка parser. Для запрета без точной AST location position указывает начало
запрещённого node; если pglast не дал location, поле равно `null`, но это
должен отдельно зафиксировать S1b.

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

Любой descriptor type вне таблицы — в том числе domain, enum, composite,
range/multirange, extension или иной user-defined type — отклоняется после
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
Идентификаторы создаются только через `psycopg.sql.Identifier`;
direction/nulls выбираются из enum, а limits — bind values. Строковая
конкатенация клиентских имён запрещена.

```sql-example
SELECT
    q."visible_column" AS "visible_column",
    CASE WHEN false THEN q."masked_column" ELSE NULL END AS "masked_column"
FROM (
    <bind_sql>
) AS q
ORDER BY
    q."requested_sort" ASC NULLS LAST,
    q."stable_key" ASC NULLS LAST
LIMIT %(__sqlplus_limit)s
OFFSET %(__sqlplus_offset)s;
```

`__sqlplus_limit` связывается с `query_limit`, а не с cursor batch size. Для
view/preview/drill `result_cap = min(effective_page_size, effective_row_cap)` и
`query_limit = result_cap + 1`. Для export client page отсутствует:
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
Маскирование происходит до `cell_cap`, JSON/CSV serialization и `byte_cap`.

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
значение. Повышение выше profile default запрещено. Автор в draft может только
понижать `row_cap`, `byte_cap`, `cell_cap`, `timeout_ms` и
`overall_timeout_ms`; остальные ключи меняет только admin. Viewer не меняет
budget, кроме `page_size` у view/drill и уменьшения `timeout_ms` у view.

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

### 7.1 Pool и очередь

На каждый active `connection.id` создаётся lazy `psycopg_pool` с `min_size=0`
и `max_size=connection.max_concurrency`. Изменение connection generation или
секрета создаёт новый pool; старый перестаёт принимать leases и закрывается
после возврата текущих соединений.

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
```

Значения генерирует backend из проверенных integers; author SQL их не задаёт.
`search_path` принадлежит конфигурации целевой роли и grant audit. После
descriptor query открывается named server-side cursor для data wrapper.

### 7.3 Rows, cells и bytes

Backend вызывает fetch не более чем по 500 строк, но сериализует по одной
строке и не собирает полную страницу. Порядок обработки каждой ячейки:

1. psycopg adaptation из target type;
2. server-side mask bitmap (`***` уже не содержит raw value);
3. incremental UTF-8 encoding;
4. если encoded cell больше `cell_cap`, оставить prefix, который вместе с
   UTF-8 `…[truncated]` укладывается в cap и не разрезает code point;
5. сериализовать row в JSON/CSV и проверить remaining `byte_cap` до отправки.

Cell truncation ставит page completeness `truncated`. Для binary/нестрокового
значения marker становится строковым wire value, а обязательный массив
`row.truncated_cells` содержит zero-based position этой колонки. Массив для
каждой row отсортирован, не содержит повторов и пуст, если обрезки нет; header
остаётся неизменяемым descriptor и runtime-флагов не содержит. Driver всё же
может один раз материализовать огромную ячейку; S1b обязан доказать предел RSS
на `repeat('x', 50e6)`.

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
`truncated` — успешный, но non-final datasource block: он не утверждает, что
source исчерпан. Даже если причиной был только `cell_cap` на физически последнем
block, клиент оставляет row count неизвестным; следующий пустой block даст
`complete_empty` и установит точную границу.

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
- `truncated` накапливает rows внутри текущего `getRows(startRow,endRow)`
  и показывает truncation indicator. До заполнения всего grid block adapter
  делает следующий bounded POST с `offset=startRow+accumulated_count`,
  `page_size=endRow-startRow-accumulated_count`. Только полный grid block
  передаётся success callback с unknown lastRow; EOF передаёт накопленный
  неполный block с конечным lastRow. Ошибка отбрасывает весь текущий block.
  Нулевой progress при truncated — protocol failure, без повторного запроса.
  Abort/sort change отменяет всю последовательность запросов этого getRows.

Следовательно, `truncated` сам по себе никогда не останавливает datasource и
не вызывает fail callback. Остановка происходит только когда source исчерпан
(`complete`/`complete_empty`) либо при error trailer/transport failure.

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
вызывает `connection.cancel()` из отдельного execution context и выполняет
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

### 9.2 Graceful shutdown

После SIGTERM admission gate атомарно переходит в `draining`; новые view,
preview, drill и export получают 503 и target connection не берётся. Уже
активным runs даётся 30 секунд. Завершившиеся штатно сохраняют outcome; после
30 секунд всем оставшимся посылается cancel с cause `shutdown`, они получают
`run.status=cancelled`. Process должен завершиться не позднее 35 секунд от
сигнала. Export подчиняется тем же правилам.

## 10. Schema drift

### 10.1 Canonical descriptor

До NDJSON header/CSV header descriptor cursor возвращает ordered
`(name, type_oid, type_modifier)`. Для каждого OID backend получает canonical
type name в том же target database тем же алгоритмом, что preview. Ordered
массив `{name, pg_type}` проходит NFC + RFC 8785/JCS и SHA-256 алгоритм из
`DATA_MODEL.md`; результат сравнивается с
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

Canonical OID-to-name mapping остаётся обязательной пробой S1b: результат
должен совпасть на Windows и iMac, включая built-ins и массив output. При
refutation S1c меняет алгоритм fingerprint, а не молча принимает OID.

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

Provisional `reaper_grace_ms=5000`. S1b должен подтвердить, что этого хватает
для cancel + rollback + pool reset на обеих dev-машинах; S1c меняет число по
измерению. Reaper пишет `aborted/deadline_reaper`, а не `cancelled`.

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
| `cancelled` | 499 internal | false | `run.cancelled` | cancelled; при disconnect HTTP ответа нет |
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
| `numeric` | fixed decimal без exponent и locale separators |
| `date` | ISO 8601 `YYYY-MM-DD` |
| timestamp/timestamptz | ISO 8601; timestamptz normalizes to UTC с `Z` |
| array | PostgreSQL text representation |
| `bytea` | PostgreSQL hex form `\\x...` |
| boolean | `true` / `false` |
| masked | `***` |

Если итоговое textual field начинается с `=`, `+`, `-` или `@`, перед ним
добавляется ASCII apostrophe. Это делается после numeric/date conversion, но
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

## 14. Вопросы к пробам S1b

Каждый вопрос имеет наблюдаемый pass criterion; «не упало» без проверки
результата не считается доказательством.

1. **Tokenizer + pglast corpus.** Не менее 40 positive/negative cases покрывают
   все states, nested block comments, dollar tags, casts, Unicode adjacency,
   repeated names, `arr[:n]`, `arr[(:n)]`, terminal `;`/EOF comment, DML CTE,
   INTO, locks, multiple statements, missing/unused parameter metadata и
   forbidden left adjacency `x:p`/`1:p`/`é:p`, а также author `$1`/`$2`.
   Positive controls содержат `SELECT 1 AS x$1` и `$n` внутри standard/E
   strings, line/block comments и dollar quotes. Pass: каждая positive форма
   принята, terminal trivia не попадает в embeddable forms, каждая negative
   отклонена с ожидаемым исходным byte offset/message key; standalone native
   placeholder, adjacency и metadata mismatch не создают исполняемый bind.
2. **Psycopg `%`.** Выполнить SELECT с author parameters и без них: modulo,
   LIKE, `%` внутри standard/E/dollar strings и comments; обе ветки проходят
   через wrapper service mapping. Pass: PostgreSQL видит ровно исходный `%`,
   mapping связывает author/service values, ни один valid control не получает
   false reject.
3. **Две SQL-формы.** Для каждого corpus case сравнить token spans bind/parse,
   ordinals и server behavior. Pass: `parse_sql` имеет тот же AST shape, что
   statement после psycopg binding, а Unicode position map возвращает исходный
   colon/node.
4. **Function names.** Проверить unqualified и `pg_catalog` deny names,
   schema-qualified `public.dblink_exec`/`extensions.dblink`, quoted
   identifiers и safe `reporting.pg_notify` с совпавшим leaf-name. Pass: все
   `dblink` family cases отклонены независимо от schema, остальные deny cases
   отклонены рекурсивно, safe qualified control принят.
5. **Canonical pg_type и output wire.** Снять cursor description built-ins,
   typmods, user/extension types и output arrays на Windows и iMac. Тем же
   normalizer выполнить exact controls `date(1996, 7, 1)` и
   `Decimal("1.25")`, затем реальный REF-1 с колонками `month date` и
   `sales_amount numeric`. Pass: одинаковые `{name, pg_type}` дают одинаковый
   fingerprint; OID различия не влияют; header REF-1 содержит соответственно
   `wire_type=date` и `wire_type=decimal-string`, а exact row tokens равны
   `"1996-07-01"` и `"1.25"`. Instrumented input JSON encoder в обоих местах —
   `str`, не `date`/`Decimal`; negative control
   `json.dumps(Decimal("1.25"))` падает с `TypeError`, но pipeline control
   выдаёт строку. Каждый type из таблицы §4.1 имеет control, допустимый array
   сохраняет shape/NULL, а user-defined type даёт JSON 502
   `failed/driver/run.unsupported_output_type` до header.
6. **READ ONLY/pool/cursor.** На Northwind выполнить `BEGIN READ ONLY`, все
   `SET LOCAL`, named cursor и fetch batches. Отдельно снять bind values для
   view/preview/drill и export. Pass: первые используют
   `query_limit=min(page_size,row_cap)+1`, export — `row_cap+1`, при этом cursor
   во всех режимах fetch-ит не более 500 строк; SELECT успешен, DML/DDL
   rejected, после COMMIT/ROLLBACK тот же pool выполняет короткий query без
   leaked transaction settings.
7. **ASGI disconnect (M-CANCEL).** Реальный socket client рвёт долгий request;
   отдельный case рвёт request во время ожидания user/connection slot. Pass за
   ≤5 с: statement не active, transaction закрыта, тот же target pool
   обслуживает короткий query, run cancelled; queued case не получает lease и
   не запускает SQL, pid/query могут сохраниться.
8. **Cell/byte memory.** `repeat('x', 50e6)` проходит serializer. Pass:
   cell marker корректен, UTF-8 не повреждён, page truncated, peak RSS не выше
   baseline +150 MiB, полная page не материализуется. NDJSON control впервые
   обрезает non-string ячейку с индексом `k` не в первой row. Pass: статический
   header не имеет runtime-флага, предыдущие rows содержат
   `truncated_cells=[]`, поздняя row — `truncated_cells=[k]` и marker в
   `values[k]`, trailer содержит `cell_cap` и `completeness=truncated`.
   Отдельные export controls задают caps: (a) header помещается, первая bounded
   row вместе с ним — нет; (b) source пуст и header помещается; (c) header и
   первая row помещаются, следующая row — нет. Pass для (a): ни одного CSV byte,
   JSON 422, `failed/byte_cap`, `row_count=0`; для (b): ровно header-only CSV и
   `succeeded/complete_empty`; для (c): валидный CSV с одной data row и
   `succeeded/truncated`. S9 повторяет эти три outcome как integration tests
   endpoint и сверяет terminal state через `GET /runs/{trace_id}`.
9. **NDJSON + AG Grid.** Mini-app использует unknown row count, block size 100,
   reset при sort, stale-request cancellation и error trailer. Pass: partial
   block без trailer не принимается, `cap+1` не уезжает в browser; успешный
   `truncated` block принимается с truncation indicator и unknown `lastRow`,
   после него запрашивается следующий offset. Datasource останавливается только
   после `complete`/`complete_empty` либо error trailer.
10. **Schema drift до header.** Изменить name/type target output после seal.
    Pass: header/rows не отправлены, run=`failed/schema_drift`, seen hash
    сохранён; после восстановления успешный run снимает derived catalog flag.
11. **Deadline и reaper grace.** Отдельно истечь queue, statement и overall
    deadlines, затем имитировать crashed worker. Pass: классы не смешиваются,
    conditional UPDATE имеет одного победителя, измеренный cleanup помещается
    в provisional grace 5 с либо S1c фиксирует большее доказанное число.
12. **Large-page sort.** REF-3 на ×100k: wrapper использует validated identifiers,
    `LIMIT cap+1`, OFFSET и обязательный composite tie-breaker; отдельный case
    просит sort непосредственно по key-column. Pass: key всегда один раз и в
    полном contract suffix, клиент получает ровно 500 rows и truncated при
    `row_cap=500`, 501-я не сериализована; смена sort сбрасывает stale block.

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
- все недоказанные runtime assumptions вынесены в S1b с pass criteria.
