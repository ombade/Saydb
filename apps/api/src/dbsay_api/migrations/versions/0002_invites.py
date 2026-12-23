"""Invites: how a second person joins a workspace (LLD 14.2, ADR 0007).

Only a hash of the invite's secret is stored. The token handed out is `<tenant_id>.<secret>`,
so accepting opens the transaction in that tenant and the usual policy applies: no exception
for people outside the tenant is needed.
"""

from alembic import op

revision = "0002"
down_revision = "0001"

UPGRADE = """
create table invites (
  id uuid primary key,
  tenant_id uuid not null references tenants on delete cascade,
  secret_hash bytea not null,
  role text not null check (role in ('admin', 'analyst')),
  created_by uuid not null references users,
  created_at timestamptz not null default now(),
  expires_at timestamptz not null,
  accepted_by uuid references users,
  accepted_at timestamptz
);
create unique index invites_by_secret on invites (tenant_id, secret_hash);
alter table invites enable row level security;
alter table invites force row level security;
create policy tenant_isolation on invites
  using (tenant_id = app_tenant()) with check (tenant_id = app_tenant());
grant select, insert, update, delete on invites to dbsay_app;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute("drop table if exists invites;")
