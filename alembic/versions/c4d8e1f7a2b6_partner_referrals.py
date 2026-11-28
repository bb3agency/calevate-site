"""partner codes and signup attribution (D-1055)

Revision ID: c4d8e1f7a2b6
Revises: b2f7c4e9a1d3
Create Date: 2026-11-28 12:00:00.000000

Two columns on `organizations`, the tenant root, so no new table and no new policy: the
existing `tenant_isolation` policy already scopes both to the account's own row.

- `partner_code`: the code in the account's partner link, minted when the owner asks for
  one (`billing/referrals.ensure_partner_code`). Unique, so a code names one account.
- `referred_by_tenant_id`: the account whose code was given at signup, written once in the
  birth transaction (`tenancy/signup.create_self_serve_tenant`). `ON DELETE SET NULL`: the
  referred account outlives a referrer that is removed, and a reward already credited stays
  on the ledger where it is evidence.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c4d8e1f7a2b6"
down_revision: str | None = "b2f7c4e9a1d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


#: Every name spelled in full, as `tenancy.models.Organization` produces them under
#: `db.base.NAMING_CONVENTION`, so the model and the schema agree (`check_metadata_columns`).
_UQ = "uq_organizations_partner_code"
_FK = "fk_organizations_referred_by_tenant_id_organizations"
_CK_SHAPE = "ck_organizations_partner_code_shape"
_CK_SELF = "ck_organizations_not_self_referred"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.add_column("organizations", sa.Column("partner_code", sa.Text(), nullable=True))
    op.add_column(
        "organizations", sa.Column("referred_by_tenant_id", sa.Uuid(), nullable=True)
    )
    op.execute(
        f"ALTER TABLE organizations ADD CONSTRAINT {_FK} FOREIGN KEY (referred_by_tenant_id) "
        "REFERENCES organizations (id) ON DELETE SET NULL"
    )
    op.execute(f"ALTER TABLE organizations ADD CONSTRAINT {_UQ} UNIQUE (partner_code)")
    op.execute(
        f"ALTER TABLE organizations ADD CONSTRAINT {_CK_SHAPE} "
        "CHECK (partner_code IS NULL OR partner_code ~ '^[a-z2-9]{10}$')"
    )
    op.execute(
        f"ALTER TABLE organizations ADD CONSTRAINT {_CK_SELF} "
        "CHECK (referred_by_tenant_id IS NULL OR referred_by_tenant_id <> id)"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    for name in (_CK_SELF, _CK_SHAPE, _UQ, _FK):
        op.execute(f"ALTER TABLE organizations DROP CONSTRAINT IF EXISTS {name}")
    op.drop_column("organizations", "referred_by_tenant_id")
    op.drop_column("organizations", "partner_code")
