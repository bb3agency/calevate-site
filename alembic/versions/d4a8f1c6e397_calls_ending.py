"""How a call of our own loop ended and why, per call

Revision ID: d4a8f1c6e397
Revises: c6e2a8d4f071
Create Date: 2026-12-19

`calls.ending`: `whyb_shared.events.CallEnding` as JSON (the end reason, the part whose provider
failed and its class, what of our own broke, whether the agent spoke, why a stand-in voice did).
Closed words and class names, never words of the call (hard rule 6). The loop's report that holds
them is cleared three days after a call, and `voice_calls` a month after. On `calls`, whose tenant
policy covers it; NULL on every call before this.

REVERSIBILITY. `downgrade()` drops the column. Calls settled since keep only `voice_calls.cause`.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d4a8f1c6e397"
down_revision: str | None = "c6e2a8d4f071"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.add_column("calls", sa.Column("ending", postgresql.JSONB(), nullable=True))
    # Nothing is stored yet, so there is nothing to validate and no scan to hold the table for.
    op.execute(
        "ALTER TABLE calls ADD CONSTRAINT ck_calls_ending_is_an_object "
        "CHECK (ending IS NULL OR jsonb_typeof(ending) = 'object') NOT VALID"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.drop_constraint(op.f("ck_calls_ending_is_an_object"), "calls", type_="check")
    op.drop_column("calls", "ending")
