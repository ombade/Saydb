"""The SQL editor's history and saved queries (LLD 14.2).

Private to one person, so the policy checks the person as well as the tenant. The foreign key to
memberships deletes a person's rows when they leave the workspace.
"""

from alembic import op

revision = "0004"
# 0003 (conversation threads) is written on another branch. Point this at it when they merge.
down_revision = "0002"

TABLES = """
create table sql_history (
  id bigint generated always as identity primary key,
  tenant_id uuid not null,
  user_id uuid not null,
  connection_id uuid not null references connections on delete cascade,
  sql text not null,
  outcome text not null,
  row_count int,
  elapsed_ms int,
  ran_at timestamptz not null default now(),
  foreign key (tenant_id, user_id) references memberships on delete cascade
);
create index sql_history_by_person on sql_history (tenant_id, user_id, connection_id, id);
create table saved_queries (
  id uuid primary key,
  tenant_id uuid not null,
  user_id uuid not null,
  connection_id uuid not null references connections on delete cascade,
  name text not null,
  sql text not null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  foreign key (tenant_id, user_id) references memberships on delete cascade
);
create unique index saved_queries_by_name
  on saved_queries (tenant_id, user_id, connection_id, lower(name));
"""

SECURITY = """
alter table {table} enable row level security;
alter table {table} force row level security;
create policy tenant_isolation on {table}
  using (tenant_id = app_tenant() and user_id = app_user())
  with check (tenant_id = app_tenant() and user_id = app_user());
grant select, insert, update, delete on {table} to dbsay_app;
"""


def upgrade() -> None:
    op.execute(TABLES)
    for table in ("sql_history", "saved_queries"):
        op.execute(SECURITY.format(table=table))
    op.execute("grant usage on all sequences in schema public to dbsay_app;")


def downgrade() -> None:
    op.execute("drop table if exists sql_history, saved_queries;")
