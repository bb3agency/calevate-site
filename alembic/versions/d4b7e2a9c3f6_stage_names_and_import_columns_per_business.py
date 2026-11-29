"""organizations: each business's own stage names and its saved contact-file columns

Revision ID: d4b7e2a9c3f6
Revises: d6f2b8a4c1e7
Create Date: 2026-11-29

`lead_stage_labels` maps a lead stage key (`crm.schemas.LeadStatus`: new, contacted,
interested, hot, won, lost) to the name this business reads it by ("App installed" for the
`hot` stage of an app that calls its users). The key is what every rule, count and filter
reads; only the shown name is the business's. `{}` shows the platform's names.

`contact_import_columns` pairs a contact file's header, folded (`crm.import_columns.fold`),
with what the owner said that column holds: `phone`, `name`, `detail` or `skip`, newest last.
The next file with the same headers opens with the same choices. An array, because `jsonb`
does not keep an object's key order.

`organizations` already carries FORCEd row-level security; columns add no policy. Each CHECK
is added NOT VALID and then validated, so the brief ACCESS EXCLUSIVE does not wait on a scan.
DOWNGRADE drops both columns; they are display and convenience only, nothing captured is lost.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d4b7e2a9c3f6"
down_revision: str | None = "d6f2b8a4c1e7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Each column and the JSON type it holds.
_COLUMNS = (("lead_stage_labels", "object"), ("contact_import_columns", "array"))


def _ck(column: str, kind: str) -> str:
    return f"ck_organizations_{column}_is_{kind}"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    for column, kind in _COLUMNS:
        empty = "'{}'::jsonb" if kind == "object" else "'[]'::jsonb"
        op.add_column(
            "organizations",
            sa.Column(
                column,
                postgresql.JSONB(astext_type=sa.Text()),
                server_default=sa.text(empty),
                nullable=False,
            ),
        )
        op.execute(
            f"ALTER TABLE organizations ADD CONSTRAINT {_ck(column, kind)} "
            f"CHECK (jsonb_typeof({column}) = '{kind}') NOT VALID"
        )
        op.execute(f"ALTER TABLE organizations VALIDATE CONSTRAINT {_ck(column, kind)}")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    for column, kind in reversed(_COLUMNS):
        op.execute(f"ALTER TABLE organizations DROP CONSTRAINT IF EXISTS {_ck(column, kind)}")
        op.drop_column("organizations", column)
