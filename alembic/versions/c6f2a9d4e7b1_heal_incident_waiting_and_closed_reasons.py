"""heal_incidents: what an open problem waits for, why a closed one closed, how often it was seen

Revision ID: c6f2a9d4e7b1
Revises: c4a9e2d7f1b6
Create Date: 2026-12-19

D-1135. Four columns on `heal_incidents`:

- `waiting_for`: what outside the healer an open problem waits on. NULL while the healer is
  working on it, or while it is a person's.
- `closed_reason`: why a problem closed without being repaired. NULL on one that was
  repaired, and on every one closed before this migration.
- `seen_count`, `last_seen_at`: a repeat joins the open problem instead of opening another.
  `last_seen_at` is NULL on problems opened before this migration.

Existing rows are not touched: the healer's own ticks close the open ones that no longer
matter (`apps/workers/healer.py`).

DOWNGRADE drops the four columns; what they held is lost.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c6f2a9d4e7b1"
down_revision: str | None = "c4a9e2d7f1b6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "heal_incidents"
WAITING_FOR = ("agent_not_live", "engine_keys", "owner_draft", "client_allowance", "carrier_keys")
CLOSED_REASONS = (
    "retired_engine",
    "agent_gone",
    "client_closed",
    "cause_gone",
    "not_in_script",
    "duplicate",
    "by_person",
)
CHECKS = {
    "waiting_for_enum": "waiting_for IS NULL OR waiting_for IN ("
    + ", ".join(f"'{v}'" for v in WAITING_FOR)
    + ")",
    "closed_reason_enum": "closed_reason IS NULL OR closed_reason IN ("
    + ", ".join(f"'{v}'" for v in CLOSED_REASONS)
    + ")",
    "closed_reason_resolved": "closed_reason IS NULL OR resolved_at IS NOT NULL",
    "seen_count_positive": "seen_count >= 1",
}


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.add_column(TABLE, sa.Column("waiting_for", sa.Text(), nullable=True))
    op.add_column(TABLE, sa.Column("closed_reason", sa.Text(), nullable=True))
    op.add_column(
        TABLE, sa.Column("seen_count", sa.Integer(), server_default="1", nullable=False)
    )
    op.add_column(TABLE, sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True))
    for name, condition in CHECKS.items():
        op.create_check_constraint(op.f(f"ck_{TABLE}_{name}"), TABLE, condition)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    for name in reversed(CHECKS):
        op.drop_constraint(op.f(f"ck_{TABLE}_{name}"), TABLE, type_="check")
    for column in ("last_seen_at", "seen_count", "closed_reason", "waiting_for"):
        op.drop_column(TABLE, column)
