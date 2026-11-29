"""a campaign's calling days, and the business's call-back grace and default day

Revision ID: d6f2b8a4c1e7
Revises: c2e8f4a6b9d1
Create Date: 2026-11-29

`campaigns.calling_days` is the weekdays a campaign calls on; NULL follows the business's
calling days (`lead_call_policies.days`, every day when the business never saved them), so
every existing campaign keeps calling on the days it does today unless its business set
days off. Same CHECK shape as `lead_call_policies.days`.

`lead_call_policies.callback_grace_minutes` is how long past its promised time a call-back
is still tried before it is settled missed (120, the fixed `GRACE` it replaces), at most six
hours so a call-back promised at 20:00 can never survive into the next morning's calling
hours. `callback_default_days` is how many days later a caller who asked to talk again
without naming a time is rung (1, today's "the next day").

Existing tables, existing RLS policies: nothing new to scope. Reversible: `downgrade()`
drops the constraints and the columns.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d6f2b8a4c1e7"
down_revision: str | Sequence[str] | None = "c2e8f4a6b9d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DAYS_CHECK = "ck_campaigns_calling_days"
_GRACE_CHECK = "ck_lead_call_policies_callback_grace"
_DEFAULT_DAYS_CHECK = "ck_lead_call_policies_callback_default_days"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.add_column("campaigns", sa.Column("calling_days", sa.ARRAY(sa.Text()), nullable=True))
    op.execute(
        f"ALTER TABLE campaigns ADD CONSTRAINT {_DAYS_CHECK} CHECK (calling_days IS NULL OR "
        "(cardinality(calling_days) BETWEEN 1 AND 7 AND calling_days <@ "
        "ARRAY['mon','tue','wed','thu','fri','sat','sun']))"
    )
    op.add_column(
        "lead_call_policies",
        sa.Column(
            "callback_grace_minutes", sa.Integer(), server_default="120", nullable=False
        ),
    )
    op.add_column(
        "lead_call_policies",
        sa.Column(
            "callback_default_days", sa.SmallInteger(), server_default="1", nullable=False
        ),
    )
    op.execute(
        f"ALTER TABLE lead_call_policies ADD CONSTRAINT {_GRACE_CHECK} "
        "CHECK (callback_grace_minutes BETWEEN 30 AND 360)"
    )
    op.execute(
        f"ALTER TABLE lead_call_policies ADD CONSTRAINT {_DEFAULT_DAYS_CHECK} "
        "CHECK (callback_default_days BETWEEN 1 AND 7)"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(f"ALTER TABLE lead_call_policies DROP CONSTRAINT IF EXISTS {_DEFAULT_DAYS_CHECK}")
    op.execute(f"ALTER TABLE lead_call_policies DROP CONSTRAINT IF EXISTS {_GRACE_CHECK}")
    op.drop_column("lead_call_policies", "callback_default_days")
    op.drop_column("lead_call_policies", "callback_grace_minutes")
    op.execute(f"ALTER TABLE campaigns DROP CONSTRAINT IF EXISTS {_DAYS_CHECK}")
    op.drop_column("campaigns", "calling_days")
