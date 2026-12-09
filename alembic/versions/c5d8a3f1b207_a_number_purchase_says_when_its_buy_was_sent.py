"""A Bolna number purchase records when its buy was sent

Revision ID: c5d8a3f1b207
Revises: e4b7c2a19d63
Create Date: 2026-12-09 12:00:00.000000

One Bolna account holds every client's numbers, so an unfinished purchase may take a number
the account holds as its own only if it asked Bolna to buy it. `buy_sent_at` is committed
just before the buy request; a purchase without it never asked, and a number held then is
somebody else's.

REVERSIBILITY. `downgrade()` drops the column. An unfinished purchase then resumes as before
this revision, taking a held number as its own. The table keeps its tenant RLS; no policy
changes.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "c5d8a3f1b207"
down_revision: str | None = "e4b7c2a19d63"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("ALTER TABLE engine_number_purchases ADD COLUMN buy_sent_at timestamptz")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("ALTER TABLE engine_number_purchases DROP COLUMN buy_sent_at")
