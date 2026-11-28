"""a holder's last script request, kept with its saved script (D-1059 follow-up)

Revision ID: d1f6a3c9e2b7
Revises: c2d8e4a1f6b9
Create Date: 2026-11-28

`campaigns.script_request` and `inbound_lines.script_request` hold the words of the owner's
request the saved script was written from (`script_proposal->'ask'->>'instruction'`), copied
when a script is saved while that draft is open. The draft itself is cleared once it is kept,
and with it the only copy of the request, so every check of the saved script read the
screens and places the owner named there as invented (Rytu Khata, 28 Nov 2026: "Profile",
"Select Language", "Save" flagged as names the owner never wrote). Read by
`agents/script_heal.holder_lint_context` as the owner's own words.

A column on each holder rather than a table: both rows already carry FORCEd RLS, and the
text is tenant-authored configuration like `main_task` beside it (no PII, D-127 G-2).

Reversible: `downgrade()` drops both columns.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d1f6a3c9e2b7"
down_revision: str | Sequence[str] | None = "c2d8e4a1f6b9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("campaigns", "inbound_lines")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("script_request", sa.Text(), nullable=True))


def downgrade() -> None:
    for table in TABLES:
        op.drop_column(table, "script_request")
