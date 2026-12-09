"""A campaign contact says why it was not rung yet

Revision ID: a9c4e2d7b318
Revises: e7b2c9d4f1a6
Create Date: 2026-12-09 12:00:00.000000

* `campaign_contacts.waiting_rule` / `waiting_reason`: the refusal that last put this person
  back to wait without ringing them (the calling hours, "reached recently", per-person pacing,
  busy lines...), as the rule and the sentence the campaign's people list shows. Cleared by the
  claim that dials them.

Additive; the table's row-level security covers the new columns. `downgrade()` drops both.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a9c4e2d7b318"
down_revision: str | None = "e7b2c9d4f1a6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.add_column("campaign_contacts", sa.Column("waiting_rule", sa.Text(), nullable=True))
    op.add_column("campaign_contacts", sa.Column("waiting_reason", sa.Text(), nullable=True))


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.drop_column("campaign_contacts", "waiting_reason")
    op.drop_column("campaign_contacts", "waiting_rule")
