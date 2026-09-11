# Northwind — происхождение, лицензия, локальные изменения

Данные Northwind **скачиваются локально** в `env/data/` (каталог в `.gitignore`) и **не входят в репозиторий**, не распространяются вместе с ним (not distributed with this repository) и не коммитятся.

## Цепочка происхождения

1. Исходная учебная база **Microsoft Northwind**. Лицензия Microsoft на исходник: <http://northwinddatabase.codeplex.com/license>.
2. Порт для PostgreSQL: репозиторий [`pthom/northwind_psql`](https://github.com/pthom/northwind_psql), закреплённый коммит `cd0ef28d66369fbe177778e604e4be0f153c9e5c`.
3. Файл дампа (единственный допустимый источник для S0c):

   - URL: `https://raw.githubusercontent.com/pthom/northwind_psql/cd0ef28d66369fbe177778e604e4be0f153c9e5c/northwind.sql`
   - размер: 349 810 байт
   - SHA-256: `0ee30c01ba282f7194f38bf7f99cd6be0470b7ee5f67d0f7ca41fb058d735e0c`

   Скрипт `env/northwind_fetch.py` отказывается загружать файл, если SHA-256 не совпал.

LICENSE того коммита: <https://github.com/pthom/northwind_psql/blob/cd0ef28d66369fbe177778e604e4be0f153c9e5c/LICENSE>.

## Microsoft Public License (Ms-PL)

Текст ниже — лицензия из `LICENSE` закреплённого коммита `pthom/northwind_psql` (Ms-PL) вместе с пометкой автора порта о происхождении от Microsoft.

```
(The northwind database originates from microsoft : http://northwinddatabase.codeplex.com/license)

# Microsoft Public License (Ms-PL)
Microsoft Public License (Ms-PL)

This license governs use of the accompanying software. If you use the software, you accept this license.
If you do not accept the license, do not use the software.

1. Definitions

The terms "reproduce," "reproduction," "derivative works," and "distribution" have the same meaning
here as under U.S. copyright law.

A "contribution" is the original software, or any additions or changes to the software.

A "contributor" is any person that distributes its contribution under this license.

"Licensed patents" are a contributor's patent claims that read directly on its contribution.

2. Grant of Rights

(A) Copyright Grant- Subject to the terms of this license, including the license conditions and limitations in section 3,
each contributor grants you a non-exclusive, worldwide, royalty-free copyright license to reproduce its contribution,
prepare derivative works of its contribution, and distribute its contribution or any derivative works that you create.

(B) Patent Grant- Subject to the terms of this license, including the license conditions and limitations in section 3, each
contributor grants you a non-exclusive, worldwide, royalty-free license under its licensed patents to make, have made, use,
sell, offer for sale, import, and/or otherwise dispose of its contribution in the software or derivative works of the
contribution in the software.

3. Conditions and Limitations

(A) No Trademark License- This license does not grant you rights to use any contributors' name, logo, or trademarks.

(B) If you bring a patent claim against any contributor over patents that you claim are infringed by the software, your
patent license from such contributor to the software ends automatically.

(C) If you distribute any portion of the software, you must retain all copyright, patent, trademark, and attribution notices
that are present in the software.

(D) If you distribute any portion of the software in source code form, you may do so only under this license by including a
complete copy of this license with your distribution. If you distribute any portion of the software in compiled or object
code form, you may only do so under a license that complies with this license.

(E) The software is licensed "as-is." You bear the risk of using it. The contributors give no express warranties, guarantees
or conditions. You may have additional consumer rights under your local laws which this license cannot change. To the extent
permitted under your local laws, the contributors exclude the implied warranties of merchantability, fitness for a
particular purpose and non-infringement.
```

## Локальные изменения (не в git, только в кластере)

Файл `env/data/northwind.sql` на диске — **байты закреплённого дампа** (тот же SHA-256). Меняется не файл, а то, что попадает в PostgreSQL 16.

1. **Совместимость с PG16 при загрузке.** Дамп содержит `SET default_with_oids = false;` — этот GUC снят в PostgreSQL ≥ 12. `northwind_fetch.py` на время `psql -f` отбрасывает только такие строки; остальной SQL не меняется.
2. **Расширение ключа `order_id`.** Сразу после загрузки в **каждой** из трёх баз (`northwind`, `northwind_100k`, `northwind_1m`) `orders.order_id` и `order_details.order_id` приводятся к `integer` (исходный тип дампа — `smallint`, максимум 32 767; вариант ×1M даёт 830 × 465 = 385 950 заказов). Внешний ключ `order_details.order_id → orders.order_id` снимается, затем создаётся заново. Типы колонок результата — и отпечаток схемы эталонных отчётов — одинаковы на трёх подключениях.
3. **Размножение заказов** (`env/northwind_amplify.sql`, `-v factor=N`). N включает оригинал: `northwind` N = 1, `northwind_100k` N = 47 (ровно 101 285 строк `order_details`), `northwind_1m` N = 465 (ровно 1 002 075). Клон k = 1 .. N−1 копирует только `orders` и `order_details` с оригиналов (`order_id < 100000`):
   - `order_id' = order_id + k * 100000`
   - `order_date`, `required_date`, `shipped_date` сдвигаются на `k * 21` дней; `NULL` остаётся `NULL`
   - `customers`, `products`, `employees`, `shippers` и прочие справочники не клонируются
   - PK `(order_id, product_id)` остаётся уникальным, FK валидны
   - все даты ≤ `2026-06-30`
   - в покрытом окне эталонного отчёта «Продажи по месяцам и категориям» (`orders ⋈ order_details ⋈ products ⋈ categories`) нет пустых месяцев
4. После каждой загрузки/размножения на эту базу повторно применяется `env/pg_grants_northwind.sql`, затем `ANALYZE`.

Сдвиг 21 день выбран так, чтобы при N = 465 максимум `required_date` исходника (1998-06-11) + 464 × 21 оставался не позже 2026-06-30, а скользящее окно исходных 23 месяцев не оставляло дыр в месячном ряде.
