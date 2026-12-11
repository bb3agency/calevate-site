"""complaints the phone company forwards about calls from a client's number (TRAI's UCC process)

Revision ID: d49804666cb1
Revises: d4e8b1c6a2f9
Create Date: 2026-12-11 12:00:00.000000

`carrier_complaints` is one row per complaint the carrier forwards (Plivo's `PUCC-…`
reference): whose number made the call, who complained, the proof window, where the
complaint stands and when proof was sent. Tenant data, so `tenant_id` and the FORCEd
`tenant_isolation` policy (hard rule 1); a second `FOR SELECT` policy for a session with NO
`app.tenant_id` lets the operator's complaints queue, the daily carrier sweep and the
deadline check read every client's complaints, the shape `payment_disputes_ops_read` has. The
cross-tenant zero-rows proof is `tests/carrier_complaints_test.py`.

`UNIQUE (carrier, reference_id)`: a complaint is one row however often it is delivered.

Downgrade drops the table and its policies. The suppressions the complaints caused stay on
`dnc_list`, as they must.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d49804666cb1"
down_revision: str | None = "d4e8b1c6a2f9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "carrier_complaints"
_GUC = "NULLIF(current_setting('app.tenant_id', true), '')"
_OWN_TENANT = f"(tenant_id = ({_GUC})::uuid)"
_UNTENANTED = f"({_GUC} IS NULL)"

#: FROZEN COPIES of `engine/carrier_complaints.COMPLAINT_STATUSES` and the carriers that
#: forward complaints: a migration keeps meaning what it meant on the day it ran.
_STATUSES = ("open", "proof_submitted", "accepted", "rejected")
_CARRIERS = "'plivo'"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.create_table(
        TABLE,
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("carrier", sa.Text(), nullable=False),
        sa.Column("reference_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("from_e164", sa.Text(), nullable=False),
        sa.Column("to_e164", sa.Text(), nullable=False),
        sa.Column("call_id", sa.UUID(), nullable=True),
        sa.Column("carrier_call_id", sa.Text(), nullable=True),
        sa.Column("call_date", sa.Date(), nullable=True),
        sa.Column("category", sa.Text(), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("registered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("proof_due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("proof_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("proof_sent_by", sa.UUID(), nullable=True),
        sa.Column("owner_told_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint(f"status IN {_STATUSES!r}", name=op.f(f"ck_{TABLE}_status_enum")),
        sa.CheckConstraint(f"carrier IN ({_CARRIERS})", name=op.f(f"ck_{TABLE}_carrier_enum")),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{TABLE}")),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["organizations.id"],
            name=op.f(f"fk_{TABLE}_tenant_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("carrier", "reference_id", name="uq_carrier_complaints_reference"),
    )
    op.create_index("ix_carrier_complaints_tenant_registered", TABLE, ["tenant_id", "registered_at"])
    op.create_index(
        "ix_carrier_complaints_awaiting_proof",
        TABLE,
        ["proof_due_at"],
        postgresql_where=sa.text("status IN ('open', 'rejected')"),
    )
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON {TABLE} FOR ALL "
        f"USING {_OWN_TENANT} WITH CHECK {_OWN_TENANT}"
    )
    op.execute(f"CREATE POLICY {TABLE}_ops_read ON {TABLE} FOR SELECT USING {_UNTENANTED}")


def downgrade() -> None:
    op.execute(f"DROP POLICY IF EXISTS {TABLE}_ops_read ON {TABLE}")
    op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {TABLE}")
    op.drop_index("ix_carrier_complaints_awaiting_proof", table_name=TABLE)
    op.drop_index("ix_carrier_complaints_tenant_registered", table_name=TABLE)
    op.drop_table(TABLE)
