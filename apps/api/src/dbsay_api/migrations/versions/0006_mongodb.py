"""Connections can be MongoDB (PRD 11.1)."""

from alembic import op

revision = "0006"
down_revision = "0005"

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
