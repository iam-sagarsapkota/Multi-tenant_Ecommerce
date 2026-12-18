-- Runs once when the dev Postgres volume is created.
-- The app connects as saas_app: not superuser, not table owner, no BYPASSRLS, so RLS applies.
-- Migrations (and later platform jobs) use the owner role `saas`.
CREATE ROLE saas_app LOGIN PASSWORD 'saas_app' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
GRANT CONNECT ON DATABASE saas TO saas_app;
GRANT USAGE ON SCHEMA public TO saas_app;
ALTER DEFAULT PRIVILEGES FOR ROLE saas IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO saas_app;
ALTER DEFAULT PRIVILEGES FOR ROLE saas IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO saas_app;
