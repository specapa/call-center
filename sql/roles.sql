-- Роли и права ColdCall CRM.
-- Скрипт выполняет суперпользователь (docker/initdb/01-init.sh) в каждой базе:
-- coldcall, coldcall_test, coldcall_migtest.
-- Пароли приходят как psql-переменные migrator_password и app_password.
--
-- Прикладной код подключается только как coldcall_app.
-- DDL выполняет только coldcall_migrator (не суперпользователь).
-- GRANT на таблицы выдаёт миграция 001: к моменту этого скрипта таблиц ещё нет.
-- Здесь задаются роли, расширения и DEFAULT PRIVILEGES для будущих объектов migrator.

SELECT format('CREATE ROLE coldcall_migrator LOGIN PASSWORD %L', :'migrator_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'coldcall_migrator')
\gexec

SELECT format('ALTER ROLE coldcall_migrator LOGIN PASSWORD %L', :'migrator_password')
WHERE EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'coldcall_migrator')
\gexec

SELECT format('CREATE ROLE coldcall_app LOGIN PASSWORD %L', :'app_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'coldcall_app')
\gexec

SELECT format('ALTER ROLE coldcall_app LOGIN PASSWORD %L', :'app_password')
WHERE EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'coldcall_app')
\gexec

-- Никаких суперпользовательских атрибутов.
ALTER ROLE coldcall_migrator NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
ALTER ROLE coldcall_app NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;

SELECT format('GRANT CONNECT ON DATABASE %I TO coldcall_migrator, coldcall_app', current_database())
\gexec

-- btree_gist нужен ограничению EXCLUDE по пересечению звонков оператора.
-- pg_trgm нужен GIN-индексам бенчмарка (поиск по подстроке).
CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

ALTER SCHEMA public OWNER TO coldcall_migrator;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO coldcall_migrator;
GRANT USAGE ON SCHEMA public TO coldcall_app;

-- Объекты, которые создаст coldcall_migrator, по умолчанию доступны приложению на DML.
ALTER DEFAULT PRIVILEGES FOR ROLE coldcall_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO coldcall_app;
ALTER DEFAULT PRIVILEGES FOR ROLE coldcall_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO coldcall_app;
ALTER DEFAULT PRIVILEGES FOR ROLE coldcall_migrator IN SCHEMA public
    GRANT EXECUTE ON FUNCTIONS TO coldcall_app;
ALTER DEFAULT PRIVILEGES FOR ROLE coldcall_migrator IN SCHEMA public
    REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
