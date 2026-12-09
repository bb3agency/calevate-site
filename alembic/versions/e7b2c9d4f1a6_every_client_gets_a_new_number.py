"""Every client gets a new number: its papers, its place in line, and one rent (D-1117)

Revision ID: e7b2c9d4f1a6
Revises: a6d1f8b3e5c7
Create Date: 2026-12-03 23:00:00.000000

* `number_applications`: one business's documents at one account a number is rented from. One row
  per (tenant, account), moved on by the account's answer; who did what is in `audit_log`.
* `new_number_tasks`: one client on its way to its new number: the platform it is got on, what we
  asked it for and when, and when its callers were told. Everything else about the journey is read
  from the rows that already hold it (KYC, numbers, the declaration, the forwarded lines).
* `kyc_documents` takes the slot `business_second`: an account may ask for a second certificate,
  which a verified business can add without opening its verification again.
* `phone_numbers.replaces_number_id`: the number a new one was given for. The client pays one rent
  while it has both.

REVERSIBILITY. `downgrade()` drops both tables, the column and the second slot's rows, whose
encrypted files stay under `kyc-documents/{tenant}/` until the account is erased. The applications
already filed stay filed at the phone company.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e7b2c9d4f1a6"
down_revision: str | None = "a6d1f8b3e5c7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_POLICY = (
    "CREATE POLICY tenant_isolation ON {table} USING ("
    "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)"
)
_SLOTS = (
    "(slot IN ({business}) AND kind IN ('gst', 'incorporation', 'udyam')) OR "
    "(slot = 'owner_id' AND kind IN ('aadhaar', 'pan_card'))"
)
_REPLACES = "fk_phone_numbers_replaces_number_id_phone_numbers"


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
    ]


def _secured(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(_POLICY.format(table=table))


def _slots(business: str) -> None:
    op.execute("ALTER TABLE kyc_documents DROP CONSTRAINT ck_kyc_documents_slot_and_kind")
    op.execute(
        "ALTER TABLE kyc_documents ADD CONSTRAINT ck_kyc_documents_slot_and_kind "
        f"CHECK ({_SLOTS.format(business=business)})"
    )


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.create_table(
        "number_applications",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("account", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("vendor_ref", sa.Text(), nullable=True),
        sa.Column("filed_by", sa.Text(), nullable=False),
        sa.Column("attempt", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "account IN ('plivo', 'bolna', 'exotel', 'other')",
            name=op.f("ck_number_applications_account_enum"),
        ),
        sa.CheckConstraint(
            "status IN ('sending', 'submitted', 'accepted', 'rejected', 'suspended', 'expired', "
            "'unknown')",
            name=op.f("ck_number_applications_status_enum"),
        ),
        sa.CheckConstraint(
            "filed_by IN ('request', 'hand')", name=op.f("ck_number_applications_filed_by_enum")
        ),
        sa.CheckConstraint(
            "vendor_ref IS NULL OR vendor_ref ~ '^[A-Za-z0-9._:/-]{1,128}$'",
            name=op.f("ck_number_applications_vendor_ref_shape"),
        ),
        sa.CheckConstraint(
            "note IS NULL OR char_length(note) <= 1000",
            name=op.f("ck_number_applications_note_bounded"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["organizations.id"],
            name=op.f("fk_number_applications_tenant_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_number_applications")),
        sa.UniqueConstraint(
            "tenant_id", "account", name=op.f("uq_number_applications_tenant_id_account")
        ),
    )
    _secured("number_applications")

    op.create_table(
        "new_number_tasks",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("engine", sa.Text(), nullable=True),
        sa.Column("certificate_wanted", sa.Text(), nullable=True),
        sa.Column("certificate_asked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ask_note", sa.Text(), nullable=True),
        sa.Column("told_step", sa.Text(), nullable=True),
        sa.Column("told_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("callers_told_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "engine IS NULL OR engine IN ('bolna', 'pipecat')",
            name=op.f("ck_new_number_tasks_engine_enum"),
        ),
        sa.CheckConstraint(
            "certificate_wanted IS NULL OR certificate_wanted IN ('registration', 'gst')",
            name=op.f("ck_new_number_tasks_certificate_enum"),
        ),
        sa.CheckConstraint(
            "(certificate_wanted IS NULL) = (certificate_asked_at IS NULL)",
            name=op.f("ck_new_number_tasks_certificate_asked"),
        ),
        sa.CheckConstraint(
            "ask_note IS NULL OR char_length(ask_note) <= 500",
            name=op.f("ck_new_number_tasks_ask_note_bounded"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["organizations.id"],
            name=op.f("fk_new_number_tasks_tenant_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_new_number_tasks")),
        sa.UniqueConstraint("tenant_id", name=op.f("uq_new_number_tasks_tenant_id")),
    )
    _secured("new_number_tasks")

    _slots("'business', 'business_second'")
    op.add_column("phone_numbers", sa.Column("replaces_number_id", sa.UUID(), nullable=True))
    op.execute(
        f"ALTER TABLE phone_numbers ADD CONSTRAINT {_REPLACES} FOREIGN KEY (replaces_number_id) "
        "REFERENCES phone_numbers (id) ON DELETE SET NULL NOT VALID"
    )
    op.execute(f"ALTER TABLE phone_numbers VALIDATE CONSTRAINT {_REPLACES}")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.drop_constraint(_REPLACES, "phone_numbers", type_="foreignkey")
    op.drop_column("phone_numbers", "replaces_number_id")
    # FORCEd RLS hides every row from the table's owner, which is who runs this.
    op.execute("ALTER TABLE kyc_documents NO FORCE ROW LEVEL SECURITY")
    op.execute("DELETE FROM kyc_documents WHERE slot = 'business_second'")
    op.execute("ALTER TABLE kyc_documents FORCE ROW LEVEL SECURITY")
    _slots("'business'")
    op.drop_table("new_number_tasks")
    op.drop_table("number_applications")
