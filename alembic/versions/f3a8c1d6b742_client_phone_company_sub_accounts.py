"""Each client business gets its own sub-account at the phone company (D-1126)

Revision ID: f3a8c1d6b742
Revises: d4e8b1c6a2f9
Create Date: 2026-12-11 12:00:00.000000

* `carrier_accounts`: one client's sub-account at a phone company (Plivo): the id the phone
  company gave it, the opaque name we gave it, and whether it is in use. Never its token: every
  request is made with our main account's credentials.
* `number_applications.carrier_account_ref`: the sub-account an application was filed for, and so
  the one its numbers are bought into. NULL for one filed on the account itself, which is every
  application filed before this.

REVERSIBILITY. `downgrade()` drops the column and the table. The sub-accounts already made stay at
the phone company, with whatever was filed or bought in them; their ids are printed nowhere, so
read them from the phone company's console (named `calevate-<tenant id>`) before downgrading.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f3a8c1d6b742"
down_revision: str | None = "d4e8b1c6a2f9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_POLICY = (
    "CREATE POLICY tenant_isolation ON carrier_accounts USING ("
    "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)"
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.create_table(
        "carrier_accounts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("carrier", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("vendor_ref", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint("carrier IN ('plivo')", name=op.f("ck_carrier_accounts_carrier_enum")),
        sa.CheckConstraint(
            "status IN ('active', 'missing', 'closed')",
            name=op.f("ck_carrier_accounts_status_enum"),
        ),
        sa.CheckConstraint(
            "vendor_ref ~ '^[A-Z0-9]{10,40}$'", name=op.f("ck_carrier_accounts_vendor_ref_shape")
        ),
        sa.CheckConstraint(
            "char_length(name) BETWEEN 1 AND 100", name=op.f("ck_carrier_accounts_name_bounded")
        ),
        sa.CheckConstraint(
            "(status = 'closed') = (closed_at IS NOT NULL)",
            name=op.f("ck_carrier_accounts_closed_at_set"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["organizations.id"],
            name=op.f("fk_carrier_accounts_tenant_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_carrier_accounts")),
        sa.UniqueConstraint(
            "tenant_id", "carrier", name=op.f("uq_carrier_accounts_tenant_id_carrier")
        ),
        sa.UniqueConstraint(
            "carrier", "vendor_ref", name=op.f("uq_carrier_accounts_carrier_vendor_ref")
        ),
    )
    op.execute("ALTER TABLE carrier_accounts ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE carrier_accounts FORCE ROW LEVEL SECURITY")
    op.execute(_POLICY)
    op.add_column("number_applications", sa.Column("carrier_account_ref", sa.Text(), nullable=True))
    op.execute(
        "ALTER TABLE number_applications ADD CONSTRAINT "
        "ck_number_applications_carrier_account_ref_shape CHECK (carrier_account_ref IS NULL OR "
        "carrier_account_ref ~ '^[A-Z0-9]{10,40}$')"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(
        "ALTER TABLE number_applications DROP CONSTRAINT "
        "ck_number_applications_carrier_account_ref_shape"
    )
    op.drop_column("number_applications", "carrier_account_ref")
    op.drop_table("carrier_accounts")
