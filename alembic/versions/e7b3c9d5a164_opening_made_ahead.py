"""an agent's opening kept as sound on its own record (D-1145)

Revision ID: e7b3c9d5a164
Revises: d4b7f1a9c3e6
Create Date: 2026-12-19 18:00:00.000000

`pipecat_agents` gains the opening as phone-line sound (at most a minute, 480 kB, held out of
line by Postgres) and the digest of the words and voice it was made of. On the agent's own row, so
the FORCEd tenant policy that guards the row guards the sound, and deleting the agent or erasing
the account takes it along (`voice_records.forget_agent`, `workers/retention`).

DOWNGRADE drops both: the sound is made again from the agent whenever it is missing.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e7b3c9d5a164"
down_revision: str | None = "d4b7f1a9c3e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_AGENTS = "pipecat_agents"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.add_column(_AGENTS, sa.Column("opening_sound", sa.LargeBinary(), nullable=True))
    op.add_column(_AGENTS, sa.Column("opening_sound_key", sa.Text(), nullable=True))


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.drop_column(_AGENTS, "opening_sound_key")
    op.drop_column(_AGENTS, "opening_sound")
