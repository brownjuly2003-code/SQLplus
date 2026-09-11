-- Amplify Northwind orders / order_details by integer factor N (clones include
-- the original). Run after the dump is loaded and order_id has been widened to
-- integer:
--   psql -d <db> -v ON_ERROR_STOP=1 -v factor=N -f env/northwind_amplify.sql
--
-- Clone scheme (deterministic, no random, no clock):
--   originals: rows with order_id < 100000 (pinned dump: 10248..11077)
--   clone k = 1 .. factor-1:
--     new_order_id = original_order_id + k * 100000
--     order_date / required_date / shipped_date += k * 21 days
--     NULL dates stay NULL
--   customers, products, employees, shippers and other dimension tables are
--   not cloned. All dates must stay <= 2026-06-30.
--
-- factor=1 is a no-op insert (generate_series 1..0) and still prints counts
-- plus the coverage / date-cap checks.

\set ON_ERROR_STOP on

\if :{?factor}
\else
\echo 'psql variable factor is required (-v factor=N)'
DO $sqlplus_missing_factor$
BEGIN
  RAISE EXCEPTION 'psql variable factor is required (-v factor=N)';
END
$sqlplus_missing_factor$;
\endif

-- :factor is interpolated by psql only outside dollar-quoted bodies.
SELECT set_config('sqlplus.nw_factor', (:factor)::int::text, false);

DO $sqlplus_factor_range$
DECLARE
  n int := current_setting('sqlplus.nw_factor')::int;
BEGIN
  IF n < 1 OR n > 1000 THEN
    RAISE EXCEPTION 'factor must be between 1 and 1000, got %', n;
  END IF;
  RAISE NOTICE 'northwind amplify: factor=%, order_id += k * 100000, dates += k * 21 days, k=1..factor-1, originals order_id < 100000',
    n;
END
$sqlplus_factor_range$;

BEGIN;

ALTER TABLE order_details DROP CONSTRAINT IF EXISTS fk_order_details_orders;

INSERT INTO orders (
    order_id,
    customer_id,
    employee_id,
    order_date,
    required_date,
    shipped_date,
    ship_via,
    freight,
    ship_name,
    ship_address,
    ship_city,
    ship_region,
    ship_postal_code,
    ship_country
)
SELECT
    o.order_id + k * 100000,
    o.customer_id,
    o.employee_id,
    o.order_date + (k * 21),
    o.required_date + (k * 21),
    o.shipped_date + (k * 21),
    o.ship_via,
    o.freight,
    o.ship_name,
    o.ship_address,
    o.ship_city,
    o.ship_region,
    o.ship_postal_code,
    o.ship_country
FROM orders AS o
CROSS JOIN generate_series(1, (:factor)::int - 1) AS k
WHERE o.order_id < 100000;

INSERT INTO order_details (
    order_id,
    product_id,
    unit_price,
    quantity,
    discount
)
SELECT
    od.order_id + k * 100000,
    od.product_id,
    od.unit_price,
    od.quantity,
    od.discount
FROM order_details AS od
CROSS JOIN generate_series(1, (:factor)::int - 1) AS k
WHERE od.order_id < 100000;

ALTER TABLE ONLY order_details
  ADD CONSTRAINT fk_order_details_orders FOREIGN KEY (order_id) REFERENCES orders;

DO $sqlplus_date_cap$
DECLARE
  d date;
BEGIN
  SELECT GREATEST(
    (SELECT max(order_date) FROM orders),
    (SELECT max(required_date) FROM orders),
    (SELECT max(shipped_date) FROM orders)
  ) INTO d;
  IF d IS NULL THEN
    RAISE EXCEPTION 'no dates in orders after amplify';
  END IF;
  IF d > DATE '2026-06-30' THEN
    RAISE EXCEPTION 'max date % exceeds 2026-06-30', d;
  END IF;
END
$sqlplus_date_cap$;

DO $sqlplus_month_coverage$
DECLARE
  missing int;
BEGIN
  -- Covered window of the reference report
  -- «Продажи по месяцам и категориям»
  -- (orders ⋈ order_details ⋈ products ⋈ categories).
  WITH sales_months AS (
    SELECT DISTINCT date_trunc('month', o.order_date)::date AS month
    FROM orders AS o
    JOIN order_details AS od ON od.order_id = o.order_id
    JOIN products AS p ON p.product_id = od.product_id
    JOIN categories AS c ON c.category_id = p.category_id
  ),
  bounds AS (
    SELECT min(month) AS lo, max(month) AS hi FROM sales_months
  ),
  span AS (
    SELECT generate_series(
      lo::timestamp,
      hi::timestamp,
      interval '1 month'
    )::date AS month
    FROM bounds
  )
  SELECT COUNT(*) INTO missing
  FROM span AS s
  LEFT JOIN sales_months AS m ON m.month = s.month
  WHERE m.month IS NULL;

  IF missing IS NULL THEN
    RAISE EXCEPTION 'month coverage query returned NULL';
  END IF;
  IF missing > 0 THEN
    RAISE EXCEPTION
      'empty months inside the sales-by-month-and-category covered window: %',
      missing;
  END IF;
END
$sqlplus_month_coverage$;

COMMIT;

SELECT 'orders'::text AS rel, COUNT(*)::bigint AS n FROM orders
UNION ALL
SELECT 'order_details', COUNT(*) FROM order_details
UNION ALL
SELECT 'customers', COUNT(*) FROM customers
UNION ALL
SELECT 'products', COUNT(*) FROM products
UNION ALL
SELECT 'categories', COUNT(*) FROM categories
ORDER BY 1;
