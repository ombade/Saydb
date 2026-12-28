"""Threads a person can list, rename and delete (LLD 14.2, 15).

`messages` stays what the model reads: the SDK writes it, answers only. `conversation_turns` is
what the person sees, so it also keeps clarifications, refusals and write proposals. Two tables,
because a turn added for the person must not change how the next question is rewritten.

Threads from before this migration get the turns `messages` holds. Their original wording and
trace ids were never kept with the thread, so the standalone question stands in for both
questions and the trace id stays empty.
"""

from alembic import op

revision = "0003"
down_revision = "0002"

UPGRADE = """
alter table conversations
  add column title text not null default 'Untitled conversation',
  add column last_active_at timestamptz not null default now();
create index conversations_by_activity on conversations
  (tenant_id, connection_id, user_id, last_active_at desc, id desc);

create table conversation_turns (
  id bigint generated always as identity primary key,
  tenant_id uuid not null,
  conversation_id uuid not null references conversations on delete cascade,
  record jsonb not null,  -- never result rows
  created_at timestamptz not null default now()
);
create index conversation_turns_by_conversation on conversation_turns
  (tenant_id, conversation_id, id);
"""

# The owner is subject to the policies too (FORCE) and has no tenant here, so it would see no
# rows. Lifted for the copy only; the migration is one transaction, so nobody else sees it off.
BACKFILL = """
alter table conversations no force row level security;
alter table messages no force row level security;

insert into conversation_turns (tenant_id, conversation_id, record, created_at)
select c.tenant_id, c.id,
  jsonb_build_object('question', m.record->>'question',
                     'standalone_question', m.record->>'question',
                     'outcome', 'answer', 'sql', m.record->>'sql'),
  m.created_at
from messages m
join conversations c on c.tenant_id = m.tenant_id and c.id::text = m.conversation_id
order by m.id;

update conversations c set last_active_at = coalesce(
  (select max(t.created_at) from conversation_turns t where t.conversation_id = c.id),
  c.created_at);
update conversations c set title = case when length(first.question) > 80
    then rtrim(left(first.question, 79)) || '…' else first.question end
from (select distinct on (conversation_id) conversation_id,
        btrim(regexp_replace(record->>'question', '\\s+', ' ', 'g')) as question
      from conversation_turns order by conversation_id, id) first
where first.conversation_id = c.id and first.question <> '';

alter table conversations force row level security;
alter table messages force row level security;
"""

SECURITY = """
alter table conversation_turns enable row level security;
alter table conversation_turns force row level security;
create policy tenant_isolation on conversation_turns
  using (tenant_id = app_tenant()) with check (tenant_id = app_tenant());
grant select, insert, update, delete on conversation_turns to dbsay_app;
grant usage on sequence conversation_turns_id_seq to dbsay_app;
"""


def upgrade() -> None:
    op.execute(UPGRADE)
    op.execute(BACKFILL)
    op.execute(SECURITY)


def downgrade() -> None:
    op.execute("drop table if exists conversation_turns;")
    op.execute("drop index if exists conversations_by_activity;")
    op.execute("alter table conversations drop column title, drop column last_active_at;")
