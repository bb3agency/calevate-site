"""How long the phone line of one of our own calls ran (D-1097)

Revision ID: c8e2a5f7d1b4
Revises: b6d9f2e4a7c1
Create Date: 2026-12-03 10:00:00.000000

`voice_calls.carrier_s`: the phone company's own count of the caller's leg. On a call put
through to a person it runs on after our loop has left, and it is what the client is billed for
and what the line costs us. NULL on every call written before, and until the phone company says.

REVERSIBILITY. `downgrade()` drops the column; `duration_s` keeps what each settled call was
metered at.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c8e2a5f7d1b4"
down_revision: str | None = "b6d9f2e4a7c1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.add_column("voice_calls", sa.Column("carrier_s", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.drop_column("voice_calls", "carrier_s")
