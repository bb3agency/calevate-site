"""issued invoices, numbered in one consecutive series per financial year (D-1131)

Revision ID: b7d3e1f5a9c2
Revises: b2d7f4c91e38
Create Date: 2026-12-18

Rule 46(b) and Rule 49(b) of the CGST Rules 2017 want "a consecutive serial number not
exceeding sixteen characters ... unique for a financial year" (read at
taxinformation.cbic.gov.in, 18 Dec 2026). A derived statement cannot carry one, so a month's
invoice is now ISSUED once (`billing/invoice_series.py`) and kept:

1. `invoice_serial_counters` — one row per financial year holding the last serial issued.
   Platform-wide (one supplier issues every invoice), so no tenant column and no policy.
   A trigger allows only `last_serial + 1` and refuses DELETE and TRUNCATE.
2. `issued_invoices` — one row per client-month: number, date, and the document as issued.
   FORCEd tenant policy (hard rule 1) and append-only triggers (hard rule 4).

Nothing existing is touched. Months before the series starts keep the numbers they were
shown with (`invoice_series.SERIES_START_MONTH`).

DOWNGRADE refuses while any invoice has been issued: dropping the table would destroy the
record of documents clients hold.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from apps.api.db.migration_offline import probe_skipped_offline
from sqlalchemy.dialects import postgresql

revision: str = "b7d3e1f5a9c2"
down_revision: str | None = "b2d7f4c91e38"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COUNTERS = "invoice_serial_counters"
ISSUED = "issued_invoices"

_GUC = "NULLIF(current_setting('app.tenant_id', true), '')"
_OWN_TENANT = f"(tenant_id = ({_GUC})::uuid)"

_COUNTER_GUARD = f"""
CREATE FUNCTION {COUNTERS}_only_advance() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF NEW.financial_year = OLD.financial_year
           AND NEW.last_serial = OLD.last_serial + 1 THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION '{COUNTERS} only advances by one'
            USING ERRCODE = 'restrict_violation';
    END IF;
    RAISE EXCEPTION '{COUNTERS} rows are never removed'
        USING ERRCODE = 'restrict_violation';
END;
$$
"""


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")

    op.create_table(
        COUNTERS,
        sa.Column("financial_year", sa.Text(), nullable=False),
        sa.Column("last_serial", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint(
            "financial_year ~ '^[0-9]{2}-[0-9]{2}$'", name=op.f(f"ck_{COUNTERS}_fy_shape")
        ),
        sa.CheckConstraint("last_serial > 0", name=op.f(f"ck_{COUNTERS}_serial_positive")),
        sa.PrimaryKeyConstraint("financial_year", name=op.f(f"pk_{COUNTERS}")),
    )
    op.execute(_COUNTER_GUARD)
    op.execute(
        f"CREATE TRIGGER {COUNTERS}_only_advance BEFORE UPDATE OR DELETE ON {COUNTERS} "
        f"FOR EACH ROW EXECUTE FUNCTION {COUNTERS}_only_advance()"
    )
    op.execute(
        f"CREATE TRIGGER {COUNTERS}_forbid_truncate BEFORE TRUNCATE ON {COUNTERS} "
        "FOR EACH STATEMENT EXECUTE FUNCTION whyb_forbid_truncate()"
    )
    op.execute(f"ALTER TABLE {COUNTERS} ENABLE ALWAYS TRIGGER {COUNTERS}_only_advance")
    op.execute(f"ALTER TABLE {COUNTERS} ENABLE ALWAYS TRIGGER {COUNTERS}_forbid_truncate")

    op.create_table(
        ISSUED,
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("month", sa.Text(), nullable=False),
        sa.Column("financial_year", sa.Text(), nullable=False),
        sa.Column("serial_no", sa.Integer(), nullable=False),
        sa.Column("invoice_number", sa.Text(), nullable=False),
        sa.Column("document_type", sa.Text(), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("document", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint(
            "month ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'", name=op.f(f"ck_{ISSUED}_month_shape")
        ),
        sa.CheckConstraint(
            "financial_year ~ '^[0-9]{2}-[0-9]{2}$'", name=op.f(f"ck_{ISSUED}_fy_shape")
        ),
        sa.CheckConstraint("serial_no > 0", name=op.f(f"ck_{ISSUED}_serial_positive")),
        sa.CheckConstraint(
            "invoice_number ~ '^[A-Za-z0-9/-]{1,16}$'", name=op.f(f"ck_{ISSUED}_number_shape")
        ),
        sa.CheckConstraint(
            "document_type IN ('invoice', 'tax_invoice')",
            name=op.f(f"ck_{ISSUED}_document_type_enum"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{ISSUED}")),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["organizations.id"],
            name=op.f(f"fk_{ISSUED}_tenant_id_organizations"),
            ondelete="RESTRICT",
        ),
    )
    op.create_index("ux_issued_invoices_tenant_month", ISSUED, ["tenant_id", "month"], unique=True)
    op.create_index(
        "ux_issued_invoices_fy_serial", ISSUED, ["financial_year", "serial_no"], unique=True
    )
    op.create_index("ux_issued_invoices_number", ISSUED, ["invoice_number"], unique=True)
    op.execute(f"ALTER TABLE {ISSUED} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {ISSUED} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON {ISSUED} FOR ALL "
        f"USING {_OWN_TENANT} WITH CHECK {_OWN_TENANT}"
    )
    op.execute(
        f"CREATE TRIGGER {ISSUED}_append_only BEFORE UPDATE OR DELETE ON {ISSUED} "
        "FOR EACH ROW EXECUTE FUNCTION whyb_forbid_mutation()"
    )
    op.execute(
        f"CREATE TRIGGER {ISSUED}_forbid_truncate BEFORE TRUNCATE ON {ISSUED} "
        "FOR EACH STATEMENT EXECUTE FUNCTION whyb_forbid_truncate()"
    )
    op.execute(f"ALTER TABLE {ISSUED} ENABLE ALWAYS TRIGGER {ISSUED}_append_only")
    op.execute(f"ALTER TABLE {ISSUED} ENABLE ALWAYS TRIGGER {ISSUED}_forbid_truncate")


def downgrade() -> None:
    if not probe_skipped_offline(
        f"offline `--sql`: the pre-flight that refuses to drop {ISSUED} while any invoice\n"
        "has been issued was NOT run, and nothing in this script re-checks it. Check first:\n"
        f"SELECT count(*) FROM {ISSUED};"
    ):
        # FORCEd RLS is fail-closed on an unset tenant even for the owner, so the count is
        # taken with it lifted, or it would read zero and drop every client's invoices.
        op.execute(f"ALTER TABLE {ISSUED} NO FORCE ROW LEVEL SECURITY")
        try:
            issued = op.get_bind().execute(sa.text(f"SELECT count(*) FROM {ISSUED}")).scalar_one()
        finally:
            op.execute(f"ALTER TABLE {ISSUED} FORCE ROW LEVEL SECURITY")
        if issued:
            raise RuntimeError(
                f"refusing to downgrade: {issued} invoice(s) have been issued and dropping "
                f"{ISSUED} would destroy the record of documents clients hold"
            )
    op.drop_table(ISSUED)
    op.drop_table(COUNTERS)
    op.execute(f"DROP FUNCTION {COUNTERS}_only_advance()")
