-- SQLplus S0b: idempotent roles and databases.
-- Run as superuser:
--   psql -h localhost -p <port> -U postgres -d postgres -v assist_pw=... -v ro_pw=... -f env/pg_init.sql
-- Passwords are psql variables only; never hard-code them.

\set ON_ERROR_STOP on

\if :{?assist_pw}
\else
\echo 'psql variable assist_pw is required (-v assist_pw=...)'
DO $sqlplus_missing_assist_pw$
BEGIN
  RAISE EXCEPTION 'psql variable assist_pw is required (-v assist_pw=...)';
END
$sqlplus_missing_assist_pw$;
\endif

\if :{?ro_pw}
\else
\echo 'psql variable ro_pw is required (-v ro_pw=...)'
DO $sqlplus_missing_ro_pw$
BEGIN
  RAISE EXCEPTION 'psql variable ro_pw is required (-v ro_pw=...)';
END
$sqlplus_missing_ro_pw$;
\endif

SELECT format(
  'CREATE ROLE assist_app LOGIN PASSWORD %L',
  :'assist_pw'
)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'assist_app')
\gexec

ALTER ROLE assist_app WITH LOGIN PASSWORD :'assist_pw';

SELECT format(
  'CREATE ROLE northwind_ro LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION PASSWORD %L',
  :'ro_pw'
)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'northwind_ro')
\gexec

ALTER ROLE northwind_ro WITH
  LOGIN
  NOSUPERUSER
  NOCREATEDB
  NOCREATEROLE
  NOINHERIT
  NOREPLICATION
  PASSWORD :'ro_pw';

SELECT format(
  'CREATE DATABASE assist OWNER assist_app ENCODING %L LOCALE_PROVIDER icu ICU_LOCALE %L LOCALE %L TEMPLATE template0',
  'UTF8',
  'und',
  'C'
)
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'assist')
\gexec

ALTER DATABASE assist OWNER TO assist_app;

SELECT format(
  'CREATE DATABASE northwind ENCODING %L LOCALE %L TEMPLATE template0',
  'UTF8',
  'C'
)
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'northwind')
\gexec

GRANT ALL ON DATABASE assist TO assist_app;
GRANT CONNECT ON DATABASE northwind TO northwind_ro;
