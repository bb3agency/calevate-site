"""A client's number purchase names the engine it was bought on (D-1097)

Revision ID: e4b7c2a19d63
Revises: b8e2c4f61a90
Create Date: 2026-12-08 10:00:00.000000

A client now buys its own number on Bolna as well as in its ThinnestAI workspace. A purchase
that did not finish is resumed on the engine that started it, never on the one selected
since, so the row says which: `engine`, `thinnest` for every row written before. A Bolna
number is bought into our one Bolna account, so `workspace_id` is only required of a
ThinnestAI purchase.

REVERSIBILITY. `downgrade()` deletes the Bolna purchase requests (their numbers stay recorded
in `phone_numbers`, and an unfinished one is found again by the reconciliation sweep), then
makes `workspace_id` required again and drops `engine`. The table keeps its tenant RLS; no
policy changes.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "e4b7c2a19d63"
down_revision: str | None = "b8e2c4f61a90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(
        "ALTER TABLE engine_number_purchases "
        "ADD COLUMN engine text NOT NULL DEFAULT 'thinnest', "
        "ADD CONSTRAINT ck_engine_number_purchases_engine_enum "
        "CHECK (engine IN ('thinnest', 'bolna')), "
        "ALTER COLUMN workspace_id DROP NOT NULL, "
        "ADD CONSTRAINT ck_engine_number_purchases_workspace_on_thinnest "
        "CHECK (engine <> 'thinnest' OR workspace_id IS NOT NULL)"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    # The owner is subject to FORCEd RLS, so without the bracket this matches no rows (see
    # d3b71c9a5e08); DDL is transactional, so FORCE is back before the downgrade commits.
    op.execute("ALTER TABLE engine_number_purchases NO FORCE ROW LEVEL SECURITY")
    op.execute("DELETE FROM engine_number_purchases WHERE engine <> 'thinnest'")
    op.execute("ALTER TABLE engine_number_purchases FORCE ROW LEVEL SECURITY")
    op.execute(
        "ALTER TABLE engine_number_purchases "
        "DROP CONSTRAINT ck_engine_number_purchases_workspace_on_thinnest, "
        "ALTER COLUMN workspace_id SET NOT NULL, "
        "DROP CONSTRAINT ck_engine_number_purchases_engine_enum, "
        "DROP COLUMN engine"
    )
