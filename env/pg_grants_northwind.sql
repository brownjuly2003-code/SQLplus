-- Re-runnable grants for ANY northwind-like database (S0c re-runs after load
-- and for x100k / x1M variants). Connect to the target database first:
--   psql -d northwind -f env/pg_grants_northwind.sql
-- Role northwind_ro must already exist (env/pg_init.sql).

\set ON_ERROR_STOP on

SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database())
\gexec

SELECT format('GRANT CONNECT ON DATABASE %I TO northwind_ro', current_database())
\gexec

SELECT format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC', current_database())
\gexec

SELECT format('REVOKE TEMPORARY ON DATABASE %I FROM northwind_ro', current_database())
\gexec

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO northwind_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO northwind_ro;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;

ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT ON TABLES TO northwind_ro;

-- Default EXECUTE for PUBLIC is global (acldefault). IN SCHEMA cannot revoke it.
SELECT format(
  'ALTER DEFAULT PRIVILEGES FOR ROLE %I REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC',
  current_user
)
\gexec
