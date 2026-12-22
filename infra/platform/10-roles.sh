#!/usr/bin/env bash
# dbsay_owner owns the platform tables and runs the migrations. dbsay_app is what the API and
# workers log in as: not the owner and without BYPASSRLS, so row-level security applies to it.
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v owner_password="$DBSAY_PLATFORM_OWNER_PASSWORD" -v app_password="$DBSAY_PLATFORM_APP_PASSWORD" <<'SQL'
create role dbsay_owner login password :'owner_password' nosuperuser nocreatedb nocreaterole nobypassrls;
create role dbsay_app login password :'app_password' nosuperuser nocreatedb nocreaterole nobypassrls noinherit;

-- pgvector needs a superuser to install, so it is created here and not in a migration.
create extension if not exists vector;

revoke all on schema public from public;
select format('revoke all on database %I from public', current_database()) \gexec
select format('grant connect on database %I to dbsay_owner, dbsay_app', current_database()) \gexec
grant usage, create on schema public to dbsay_owner;
grant usage on schema public to dbsay_app;
SQL
