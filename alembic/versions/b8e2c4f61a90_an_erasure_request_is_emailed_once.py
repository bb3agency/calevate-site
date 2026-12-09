"""A voice platform's written erasure request is emailed by the erasure job, once (D-1098)

Revision ID: b8e2c4f61a90
Revises: a6d1f8b3e5c7
Create Date: 2026-12-07 12:00:00.000000

`email_claimed_at` is taken, and committed, before the email is handed to the transport, and
`emailed_at` after the transport accepted it, so a retry never sends a second request: a task with
the first and not the second is one whose send cannot be known, and an operator is told rather
than the platform written to twice. `emailed_to` is the platform's support address, never a
person's.

REVERSIBILITY. `downgrade()` drops the three columns; a task already emailed keeps its
`status = 'requested'` and `requested_at`. The table keeps its tenant RLS; no policy changes.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "b8e2c4f61a90"
down_revision: str | None = "a6d1f8b3e5c7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(
        "ALTER TABLE processor_erasure_tasks "
        "ADD COLUMN email_claimed_at timestamptz, "
        "ADD COLUMN emailed_at timestamptz, "
        "ADD COLUMN emailed_to text, "
        "ADD CONSTRAINT emailed_after_claim CHECK (emailed_at IS NULL OR email_claimed_at "
        "IS NOT NULL)"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(
        "ALTER TABLE processor_erasure_tasks DROP CONSTRAINT emailed_after_claim, "
        "DROP COLUMN emailed_to, DROP COLUMN emailed_at, DROP COLUMN email_claimed_at"
    )
