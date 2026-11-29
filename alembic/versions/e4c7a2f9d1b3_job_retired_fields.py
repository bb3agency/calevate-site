"""a job's retired details: what a campaign or line stopped noting, kept by its definition

Revision ID: e4c7a2f9d1b3
Revises: d1f6a3c9e2b7
Create Date: 2026-11-29

`campaigns.retired_fields` and `inbound_lines.retired_fields` hold the definitions of the
details a job's "What it notes" list no longer has (`campaigns/notes.save_notes` moves a
removed field here). The calls and leads that noted them keep their values under the same
keys; the definition is what names those values and lists their choices on the call page, the
lead and the Leads columns once no current list holds the key. Without it a removed detail's
values were read back under their key ("Setup progress").

A column beside `extraction_fields` rather than a table: both rows carry FORCEd RLS already,
and the content is tenant-authored configuration (labels, choices, hints), not PII.

Reversible: `downgrade()` drops both columns; `extraction_fields` was never changed by this
revision, so an older release reads exactly what it read before.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e4c7a2f9d1b3"
down_revision: str | Sequence[str] | None = "d1f6a3c9e2b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("campaigns", "inbound_lines")


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    for table in TABLES:
        op.add_column(
            table,
            sa.Column(
                "retired_fields",
                postgresql.JSONB(astext_type=sa.Text()),
                server_default=sa.text("'[]'::jsonb"),
                nullable=False,
            ),
        )
        op.create_check_constraint(
            op.f(f"ck_{table}_retired_fields_shape"),
            table,
            "jsonb_typeof(retired_fields) = 'array'",
        )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    for table in TABLES:
        op.drop_constraint(op.f(f"ck_{table}_retired_fields_shape"), table, type_="check")
        op.drop_column(table, "retired_fields")
