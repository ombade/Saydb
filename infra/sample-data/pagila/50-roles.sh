#!/usr/bin/env bash
# dbsay_read can only select. dbsay_write can change rows in the sandbox schema and nothing else.
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v read_password="$DBSAY_READ_PASSWORD" -v write_password="$DBSAY_WRITE_PASSWORD" <<'SQL'
create role dbsay_read login password :'read_password' nosuperuser nocreatedb nocreaterole noinherit;
create role dbsay_write login password :'write_password' nosuperuser nocreatedb nocreaterole noinherit;

-- Pagila grants ALL on public to everyone, and every database lets PUBLIC create temp tables.
revoke all on schema public from public;
select format('revoke all on database %I from public', current_database()) \gexec
select format('grant connect on database %I to dbsay_read, dbsay_write', current_database()) \gexec

-- A SECURITY DEFINER function runs as its owner, which would let the read role write.
select format('revoke execute on function %s from public', p.oid::regprocedure)
from pg_proc p join pg_namespace n on n.oid = p.pronamespace
where p.prosecdef and n.nspname !~ '^pg_' \gexec

-- Every schema the sample has: public and sandbox in pagila, public plus the generated ones in scale.
select format('grant usage on schema %1$I to dbsay_read; grant select on all tables in schema %1$I to dbsay_read', nspname)
from pg_namespace
where nspname !~ '^pg_' and nspname <> 'information_schema' \gexec

-- scale has no sandbox, so dbsay_write can log in there but has no tables.
select format('grant usage on schema %1$I to dbsay_write; grant select, insert, update, delete on all tables in schema %1$I to dbsay_write; grant usage on all sequences in schema %1$I to dbsay_write', nspname)
from pg_namespace
where nspname = 'sandbox' \gexec

analyze;
SQL
