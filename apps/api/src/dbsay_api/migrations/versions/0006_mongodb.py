"""Connections can be MongoDB (PRD 11.1).

Numbered 0006 because the dashboard branch has 0003 to 0005. Whichever branch is merged second
points `down_revision` at the other's last migration.
"""

from alembic import op

revision = "0006"
down_revision = "0002"

UPGRADE = """
alter table connections drop constraint connections_dialect_check;
alter table connections add constraint connections_dialect_check
  check (dialect in ('postgres', 'mysql', 'mongodb'));
"""
# Fails while MongoDB connections exist: deleting them is for a person to decide.
DOWNGRADE = """
alter table connections drop constraint connections_dialect_check;
alter table connections add constraint connections_dialect_check
  check (dialect in ('postgres', 'mysql'));
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
