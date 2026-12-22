"""Platform tables, row-level security and grants (LLD 14.2).

Every key and unique index of a store table starts with tenant_id: the SDK's ids are only
unique within one tenant, and a collision would also tell one tenant that another's id exists.
Store tables keep the SDK's own record as jsonb next to the columns that are queried, like the
SQLite store, so the Postgres store converts nothing. Their ids and connection ids are text, as
the SDK treats them: opaque strings it makes itself. Removing a connection removes its store
rows in code, since there is no foreign key to follow.
"""

from alembic import op

revision = "0001"
down_revision = None

TABLES = """
create function app_tenant() returns uuid language sql stable
  as $$ select nullif(current_setting('app.tenant_id', true), '')::uuid $$;
create function app_user() returns uuid language sql stable
  as $$ select nullif(current_setting('app.user_id', true), '')::uuid $$;

create table tenants (
  id uuid primary key,
  name text not null,
  wrapped_data_key bytea not null,
  created_at timestamptz not null default now()
);
create table users (
  id uuid primary key,
  github_id text unique not null,
  email text,
  name text,
  created_at timestamptz not null default now()
);
create table memberships (
  tenant_id uuid not null references tenants on delete cascade,
  user_id uuid not null references users on delete cascade,
  role text not null check (role in ('admin', 'analyst')),
  created_at timestamptz not null default now(),
  primary key (tenant_id, user_id)
);
create table connections (
  id uuid primary key,
  tenant_id uuid not null references tenants on delete cascade,
  name text not null,
  dialect text not null check (dialect in ('postgres', 'mysql')),
  read_dsn_enc bytea not null,
  write_dsn_enc bytea,
  privilege_report jsonb,
  status text not null,
  write_policy text not null default 'self_confirmation'
    check (write_policy in ('self_confirmation', 'second_person')),
  created_by uuid references users,
  created_at timestamptz not null default now()
);
create index connections_by_tenant on connections (tenant_id);

create table schema_versions (
  id text primary key,
  seq bigint generated always as identity,  -- creation order; the clock can repeat in tests
  tenant_id uuid not null,
  connection_id text not null,
  status text not null check (status in ('building', 'active', 'partial', 'retired', 'failed')),
  created_at timestamptz not null default now(),
  activated_at timestamptz
);
create unique index one_active_version on schema_versions (tenant_id, connection_id)
  where status = 'active';
create table db_tables (
  tenant_id uuid not null,
  schema_version_id text not null references schema_versions on delete cascade,
  ref text not null,
  struct_hash text not null,
  record jsonb not null,
  primary key (schema_version_id, ref)
);
create table relationships (
  id bigint generated always as identity primary key,
  tenant_id uuid not null,
  schema_version_id text not null references schema_versions on delete cascade,
  record jsonb not null,
  confirmed boolean
);
create index relationships_by_version on relationships (schema_version_id);
create table chunks (
  tenant_id uuid not null,
  schema_version_id text not null references schema_versions on delete cascade,
  id text not null,
  kind text not null,
  ref text not null,
  text text not null,
  model text not null,
  embedding vector not null,  -- no fixed size: the embedding model is a setting
  tsv tsvector generated always as (to_tsvector('simple', text)) stored,
  primary key (schema_version_id, id)
);
create index chunks_by_version on chunks (schema_version_id, kind);
create index chunks_by_text on chunks (text, model);
create index chunks_tsv on chunks using gin (tsv);
-- no ANN index on purpose: exact search filtered by connection (PRD section 6)

create table ingestion_jobs (
  id text not null,
  tenant_id uuid not null,
  connection_id text not null,
  record jsonb not null,
  created_at timestamptz not null default now(),
  primary key (tenant_id, id)
);
create index ingestion_jobs_by_connection on ingestion_jobs (tenant_id, connection_id, created_at);

create table glossary_terms (
  tenant_id uuid not null,
  connection_id text not null,
  name text not null,  -- the term in lower case, so it can't be added twice
  record jsonb not null,
  primary key (tenant_id, connection_id, name)
);
create table verified_queries (
  id text not null,
  tenant_id uuid not null,
  connection_id text not null,
  record jsonb not null,
  primary key (tenant_id, connection_id, id)
);
create table table_permissions (
  tenant_id uuid not null,
  connection_id uuid not null references connections on delete cascade,
  user_id uuid not null references users on delete cascade,
  table_ref text not null,
  primary key (connection_id, user_id, table_ref)
);

create table conversations (
  id uuid primary key,
  tenant_id uuid not null,
  connection_id uuid not null references connections on delete cascade,
  user_id uuid not null references users,
  created_at timestamptz not null default now()
);
create table messages (
  id bigint generated always as identity primary key,
  tenant_id uuid not null,
  connection_id text not null,
  conversation_id text not null,
  record jsonb not null,
  created_at timestamptz not null default now()
);
create index messages_by_conversation on messages (tenant_id, connection_id, conversation_id, id);

create table write_requests (
  id text not null,
  tenant_id uuid not null,
  connection_id text not null,
  requested_by text not null,
  approved_by text,
  approval_kind text,
  state text not null,
  sql text not null,
  sql_hash text not null,
  preview jsonb not null,
  ids_hash text not null,
  idempotency_key text not null,
  expires_at timestamptz not null,
  outcome jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (tenant_id, id),
  unique (tenant_id, idempotency_key)
);
create table audit_log (
  id bigint generated always as identity primary key,
  tenant_id uuid not null,
  at timestamptz not null default now(),
  actor text not null,
  action text not null,
  subject text,  -- the write request id for write events
  details jsonb not null
);
create index audit_log_by_subject on audit_log (tenant_id, subject, id);
create table traces (
  id text not null,
  tenant_id uuid not null,
  connection_id text not null,
  created_at timestamptz not null default now(),
  record jsonb not null,
  primary key (tenant_id, id)
);
create index traces_by_time on traces (tenant_id, connection_id, created_at);
create table usage_daily (
  tenant_id uuid not null,
  day date not null,
  questions int not null default 0,
  llm_calls int not null default 0,
  tokens bigint not null default 0,
  primary key (tenant_id, day)
);
"""

# Every table that holds a tenant's data. `users` is not here: a person exists before any
# tenant, and signing in has to find them by GitHub id.
TENANT_TABLES = (
    "tenants",
    "memberships",
    "connections",
    "schema_versions",
    "db_tables",
    "relationships",
    "chunks",
    "ingestion_jobs",
    "glossary_terms",
    "verified_queries",
    "table_permissions",
    "conversations",
    "messages",
    "write_requests",
    "audit_log",
    "traces",
    "usage_daily",
)
# A person sees their own memberships in every tenant, to pick one after signing in.
SPECIAL_POLICIES = {
    "tenants": ("id = app_tenant()", "id = app_tenant()"),
    "memberships": ("tenant_id = app_tenant() or user_id = app_user()", "tenant_id = app_tenant()"),
}
DEFAULT_POLICY = ("tenant_id = app_tenant()", "tenant_id = app_tenant()")


def _security() -> str:
    statements = []
    for table in TENANT_TABLES:
        using, check = SPECIAL_POLICIES.get(table, DEFAULT_POLICY)
        statements += [
            f"alter table {table} enable row level security;",
            # Without FORCE the owner skips the policies, and a mistake in a grant would go unseen.
            f"alter table {table} force row level security;",
            f"create policy tenant_isolation on {table} using ({using}) with check ({check});",
        ]
    writable = [table for table in TENANT_TABLES if table != "audit_log"]
    statements += [
        f"grant select, insert, update, delete on {', '.join(writable)} to dbsay_app;",
        "grant select, insert, update on users to dbsay_app;",
        # Append-only: no update or delete, so an approval or execution can't be rewritten.
        "grant select, insert on audit_log to dbsay_app;",
        "grant usage on all sequences in schema public to dbsay_app;",
        "grant execute on function app_tenant(), app_user() to dbsay_app;",
    ]
    return "\n".join(statements)


def upgrade() -> None:
    op.execute(TABLES)
    op.execute(_security())


def downgrade() -> None:
    tables = ", ".join(("users", *TENANT_TABLES))
    op.execute(f"drop table if exists {tables} cascade;")
    op.execute("drop function if exists app_tenant(), app_user();")
