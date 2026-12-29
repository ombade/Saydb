"""Dashboards (LLD 14.2, 15.3).

The policy shows a person their own dashboards and the ones shared in the workspace. Who may
change a shared one is checked in the API, because it depends on the role. The foreign key to
memberships deletes a person's dashboards when they leave the workspace.
"""

from alembic import op

revision = "0005"
down_revision = "0004"

TABLES = """
create table dashboards (
  id uuid primary key,
  tenant_id uuid not null,
  owner_id uuid not null,
  connection_id uuid not null references connections on delete cascade,
  title text not null,
  request text not null default '',
  shared boolean not null default false,
  range jsonb not null,
  charts jsonb not null,
  version int not null default 1,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  foreign key (tenant_id, owner_id) references memberships on delete cascade
);
create index dashboards_by_owner on dashboards (tenant_id, owner_id, connection_id);
create index dashboards_shared on dashboards (tenant_id) where shared;
"""

SECURITY = """
alter table dashboards enable row level security;
alter table dashboards force row level security;
create policy own_or_shared on dashboards
  using (tenant_id = app_tenant() and (owner_id = app_user() or shared))
  with check (tenant_id = app_tenant() and (owner_id = app_user() or shared));
grant select, insert, update, delete on dashboards to dbsay_app;
"""


def upgrade() -> None:
    op.execute(TABLES)
    op.execute(SECURITY)


def downgrade() -> None:
    op.execute("drop table if exists dashboards;")
