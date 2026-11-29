"""agents/organizations: the quiet before a filler line, per agent and per account (D-1064)

Revision ID: d4a8c2e6f1b3
Revises: c2e8f4a6b9d1
Create Date: 2026-11-29 22:00:00.000000

`agents.thinking_delay_ms` and `organizations.default_thinking_delay_ms`: how long a slow reply
waits before the agent says a short filler line, sent as ThinnestAI's `voice.thinkingDelayMs`
(200 to 5,000; thinnest-findings/mirror/snapshots/2026-11-12 update-agent.md:1424-1433). On the
D-751 pattern: NULL on `agents` inherits the account's value, NULL on `organizations` follows the
console's `thinnest_thinking_delay_ms`, which every agent is already sent, so no row is
backfilled and nothing changes on the wire.

Both tables already carry FORCEd row-level security; a column adds no policy. ADD COLUMN without
a default is a catalog change; each CHECK is added NOT VALID and then validated, and
`lock_timeout` bounds the wait. Downgrade drops the constraints and the columns.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4a8c2e6f1b3"
down_revision: str | None = "c2e8f4a6b9d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Spelled out rather than imported from the models: a migration is a snapshot.
_CHECK = "{c} IS NULL OR ({c} >= 200 AND {c} <= 5000)"
_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("agents", "thinking_delay_ms", "ck_agents_thinking_delay_range"),
    (
        "organizations",
        "default_thinking_delay_ms",
        "ck_organizations_default_thinking_delay_range",
    ),
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    for table, column, _name in _COLUMNS:
        op.add_column(table, sa.Column(column, sa.Integer(), nullable=True))
    for table, column, name in _COLUMNS:
        check = _CHECK.format(c=column)
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({check}) NOT VALID")
        op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    for table, column, name in reversed(_COLUMNS):
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")
        op.drop_column(table, column)
