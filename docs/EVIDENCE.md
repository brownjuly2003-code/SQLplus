# S1c — evidence gate

Дата решения: 2026-09-12. Источники: README пяти одноразовых проб S1b.
Цифры ниже относятся только к указанным машинам и сценариям; код проб не
переходит в продукт.

## Предположения, результаты и изменения контрактов

| ID | Предположение (документ §) | Проба | Результат | Изменение контракта (владелец §) |
|---|---|---|---|---|
| S1b1-1 | Backend ставится wheel-only на Python 3.13 и Intel macOS без отдельного pin транзитивной зависимости (ADR-001 «Стек») | [toolchain](../spikes/toolchain/README.md) | **Опровергнуто частично:** `argon2-cffi-bindings` 26.1.0 не имеет подходящего wheel; с 25.1.0 backend PASS, по 5 pytest на Windows/iMac | ADR-001 фиксирует `argon2-cffi-bindings==25.1.0`; S2a переносит pin в lock |
| S1b1-2 | TypeScript 7 либо 6 одинаково пригоден, выбор открыт (ADR-001 «Стек») | [toolchain](../spikes/toolchain/README.md) | Обе сборки PASS на двух машинах; TS 7.0.2 не содержит `tsserver`, TS 6.0.3 содержит | Выбран TypeScript **6.0.3**; ADR-001 и plan S5a обновлены |
| S1b1-3 | Заявленный backend/frontend stack совместим на Windows и Intel iMac (ARCHITECTURE §12) | [toolchain](../spikes/toolchain/README.md) | **PASS:** wheel-only backend, Vite 8.3.0 build и строгая типизация на обеих машинах; закреплённые версии записаны в README | ADR-001 заменяет непроверенные диапазоны проверенным snapshot; иных контрактных изменений нет |
| S1b2-1 | Каждый accepted SQL control можно подтвердить server `EXPLAIN` на чистой Northwind (EXEC_PIPELINE §§3.2, 14.4) | [sql_validation](../spikes/sql_validation/README.md) | **Опровергнуто для одного control:** `reporting.pg_notify(text,text)` отсутствует; временная `IMMUTABLE` fixture с минимальным `EXECUTE` проходит и полностью удаляется | EXEC_PIPELINE §3.2/§14 и SECURITY SEC-S3A-03 требуют временную безопасную fixture и проверку cleanup |
| S1b2-2 | pglast всегда даёт позицию запрещённого AST node (EXEC_PIPELINE §3.3) | [sql_validation](../spikes/sql_validation/README.md) | **Опровергнуто:** pglast 8.4 возвращает location `null` для writable DML nodes, `LockingClause` и syntax error в EOF; остальные позиции и UTF-8 map совпали | API error schema и EXEC_PIPELINE §3.3 явно разрешают `position=null` для этих классов |
| S1b2-3 | Авторский `%` надо удваивать только в `bind_sql`, когда всегда передаётся service mapping (EXEC_PIPELINE §2.5) | [sql_validation](../spikes/sql_validation/README.md) | **PASS без изменения:** 121 SQL case, 233 tests; pipeline p95 0.2319 ms Windows / 0.5076 ms iMac | Provisional снят; правило §2.5 стало окончательным |
| S1b3-1 | Стандартный asyncio loop Windows совместим с async psycopg (EXEC_PIPELINE §7) | [exec_runtime](../spikes/exec_runtime/README.md) | **Опровергнуто:** Proactor отвергнут psycopg 3.3; `SelectorEventLoop` PASS | EXEC_PIPELINE §7 и plan S2a требуют Windows Selector policy до создания loop |
| S1b3-2 | В `pg_stat_activity.query` виден исходный SELECT named cursor (ACCEPTANCE M-CANCEL) | [exec_runtime](../spikes/exec_runtime/README.md) | **Опровергнуто:** active query имеет вид `FETCH ... FROM "<cursor>"` | M-CANCEL сопоставляет run по уникальному cursor name и PID; текст SELECT не требуется |
| S1b3-3 | Cancellation task вызывает синхронный `connection.cancel()` (EXEC_PIPELINE §9) | [exec_runtime](../spikes/exec_runtime/README.md) | **Опровергнуто:** рабочая async форма psycopg 3.3 — `await cancel_safe()` | EXEC_PIPELINE §9 фиксирует вызов и cleanup; API outcome не меняется |
| S1b3-4 | `NOTIFY` доказывает SQLSTATE 25006 в read-only transaction (SECURITY SEC-S3B-02) | [exec_runtime](../spikes/exec_runtime/README.md) | **Опровергнуто:** PostgreSQL разрешает `NOTIFY` в read-only; `CREATE TABLE` даёт 25006 до schema ACL и ничего не создаёт | SECURITY использует нижнеуровневый DDL control, минуя AST только в тестовом harness |
| S1b3-5 | Uvicorn сам владеет SIGTERM/drain (EXEC_PIPELINE §9.2) | [exec_runtime](../spikes/exec_runtime/README.md) | **Опровергнуто:** app-owned admission drain, затем `server.should_exit` PASS; 30.2362 s Windows / 30.2758 s iMac | EXEC_PIPELINE §9.2 и EXTENSIONS §6 закрепляют ownership; S14a повышен до L |
| S1b4-1 | Достаточно обрезать cell после psycopg adaptation (EXEC_PIPELINE §7.3) | [byte_cap](../spikes/byte_cap/README.md) | **Опровергнуто:** raw 50 MB дал RSS delta 143.7812/143.8984 MiB и лишь ~6 MiB запаса; server-bound — 0.9258/1.1445 MiB | EXEC_PIPELINE §§5.1, 7.3 и SECURITY SI-07 ставят server wire bound до psycopg; descriptor выполняется отдельно |
| S1b4-2 | `left(value, cell_cap)` точно реализует UTF-8 byte cap (EXEC_PIPELINE §7.3) | [byte_cap](../spikes/byte_cap/README.md) | **Опровергнуто:** `left` считает символы; bounded input `cell_cap+1` chars, затем Python даёт точные ≤65 536 UTF-8 bytes и marker | EXEC_PIPELINE §7.3 фиксирует двухступенчатое ограничение и максимум ~256 KiB до Python |
| S1b4-3 | Одна projection подходит всем variable-width types (EXEC_PIPELINE §4.1/§5.1) | [byte_cap](../spikes/byte_cap/README.md) | **Опровергнуто:** нужны text для text/json/jsonb, base64 без LF для bytea, `to_json(array)::text` для arrays; wide stream RSS delta 63.9922/67.4531 MiB, naive — 287.6914/370.7461 MiB | EXEC_PIPELINE задаёт type-specific expressions и восстановление complete arrays; S3b получает integration controls |
| S1b5-1 | Любой `truncated` остаётся nonterminal для grid datasource (EXEC_PIPELINE §§7.4, 8; SCREENS §5) | [aggrid_infinite](../spikes/aggrid_infinite/README.md) | **Опровергнуто:** `page_size` продолжает выдачу, но `row_cap` terminal; при cap=150 `lastRow=150`, запросов offset≥150 нет | API/EXEC_PIPELINE/SCREENS различают причины: `row_cap` terminal, `page_size` nonterminal; byte/cell semantics заданы отдельно |
| S1b5-2 | Spike проверяет production URL codec (SCREENS §1.1) | [aggrid_infinite](../spikes/aggrid_infinite/README.md) | **Не доказано:** spike использует `column:direction`; доказан только reload `sort=value:desc&offset=320` | Canonical JSON/base64url и `nulls` остаются обязательными product tests S6a |
| S1b5-3 | Synthetic datasource доказывает SQL ordering и server cancellation (EXEC_PIPELINE §§5.2, 9) | [aggrid_infinite](../spikes/aggrid_infinite/README.md) | **Не доказано этой пробой:** она проверяет browser adapter; server cancellation доказана S1b3, SQL ordering остаётся S3b | Границы доказательства закреплены в SCREENS §5, EXEC_PIPELINE §14 и plan S3b/S6a |

Порог `M-MEM-VIEW` остаётся `baseline + 150 MiB`, `M-CANCEL` — 5 s,
`reaper_grace_ms` — 5000, drain — 30 s и `M-SHUTDOWN` — 35 s: пробы дали
запас и не опровергли эти числа. Пороги `M-FIRST` не пересчитывались по
synthetic frontend: он не содержит product API/SQL, поэтому сохраняются
1000/300 ms для Windows и 2000/600 ms для iMac до измерения S6b.

## Kill-criteria ADR

| Критерий | Было | Стало | Основание |
|---|---:|---:|---|
| ADR-C2 axis B | 2 | **4** | AG Grid Community 36.1.0: все четыре обязательных свойства PASS на Windows; IRM на iMac не повторён, поэтому не 5 |
| ADR-C5 axis B | 2 | **5** | READ ONLY/cursor, socket cancellation и 50 MB cell PASS на обеих машинах; tokenizer/pglast: 121 cases и 233 tests |

Custom axis B: `89 - 2×5 - 2×5 + 4×5 + 5×5 = 114`. Оба балла не ниже
4, поэтому kill-criteria не сработал; пересмотр ADR-001 не требуется.

## Решение go/no-go

**GO на S2a и код продукта.** Владелец делегировал решения оркестратору;
решение принято по измеренным результатам выше. Pins и новые runtime правила
обязательны для соответствующих слайсов S2a/S3a/S3b/S5a/S6a/S14a и должны
быть повторены product integration tests. Unix/macOS проверки выполняются на
iMac; WSL и Docker на Windows не нужны.

R1b выполнен как целевой self-review корневым Codex по рубрике accuracy,
coverage, evidence, plan consistency и format. Независимый запуск
`gpt-5.6-sol` не выполнялся из-за действующего ограничения на sub-agents;
это граница независимости ревью, а не пробелов в evidence.
