"""business_profiles.facts: the business's own facts, beside the common sections

Revision ID: d4f7b2c9e816
Revises: c2e8f4a6b9d1
Create Date: 2026-11-29

The profile held one fixed set of sections (hours, addresses, offers, questions, team, how to
go ahead), the same for every kind of business, so a shop's delivery areas, a coaching
centre's batch timings or an app's download link had nowhere to go but a free-text note.
`facts` is a list of `{slot, label, value}`: the facts the business type asks for
(`calevate_shared/verticals.json` `facts`) and any the owner names. It is compiled into
every agent's [T0 FACTS] with the rest of the profile.

RLS: no new table. `business_profiles` keeps its FORCEd tenant policy, which covers the new
column. Every existing row gets `[]`, which compiles to exactly the lines it compiled before.

Downgrade drops the constraint and the column, and with it any facts written since.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d4f7b2c9e816"
down_revision: str | None = "c2e8f4a6b9d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CK_FACTS = "ck_business_profiles_facts"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.add_column(
        "business_profiles",
        sa.Column(
            "facts",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.create_check_constraint(CK_FACTS, "business_profiles", "jsonb_typeof(facts) = 'array'")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.drop_constraint(CK_FACTS, "business_profiles", type_="check")
    op.drop_column("business_profiles", "facts")
