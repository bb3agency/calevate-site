"""how every agent of a client says the business's names

Revision ID: d4b7f1a9c3e6
Revises: c6e2a8d4f071
Create Date: 2026-12-19 18:00:00.000000

One column on `company_trainings`, which holds one row per client and is already tenant data with
FORCEd RLS, so its policy covers it. A list of `{"word", "say_as"}`, empty for every client today,
which composes every agent exactly as before.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "d4b7f1a9c3e6"
down_revision: str | None = "c6e2a8d4f071"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "company_trainings"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.add_column(
        TABLE,
        sa.Column("said_names", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.drop_column(TABLE, "said_names")
