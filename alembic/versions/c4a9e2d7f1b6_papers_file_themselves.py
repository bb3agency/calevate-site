"""Clients' papers file themselves, and clients buy their own number on our own loop (D-1134)

Revision ID: c4a9e2d7f1b6
Revises: b7d3e1f5a9c2
Create Date: 2026-12-19

* `number_applications.filed_by` takes `itself`: an application the platform sent with nobody
  pressing, told apart from one an operator sent (`request`) or filed elsewhere (`hand`).
* `engine_number_purchases.engine` takes `pipecat`: a client buys on our own loop's phone company
  as it does on Bolna.

REVERSIBILITY. `downgrade()` first puts the rows the old checks refuse into words they know: an
application that filed itself becomes `request`, which every older reader treats the same. A
purchase on our own loop has no older word, so a downgrade is refused while one is recorded: its
row is what lets the client give its number up.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from apps.api.db.migration_offline import probe_skipped_offline

revision: str = "c4a9e2d7f1b6"
down_revision: str | None = "b7d3e1f5a9c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FILED_BY = "ck_number_applications_filed_by_enum"
_ENGINE = "ck_engine_number_purchases_engine_enum"


def _recheck(table: str, name: str, predicate: str) -> None:
    op.drop_constraint(op.f(name), table, type_="check")
    op.create_check_constraint(op.f(name), table, predicate)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    _recheck("number_applications", _FILED_BY, "filed_by IN ('request', 'itself', 'hand')")
    _recheck("engine_number_purchases", _ENGINE, "engine IN ('thinnest', 'bolna', 'pipecat')")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    # FORCEd RLS hides every client's rows from the owner, so the count would read zero and the
    # rewrite would touch nothing.
    op.execute("ALTER TABLE number_applications NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE engine_number_purchases NO FORCE ROW LEVEL SECURITY")
    if not probe_skipped_offline(
        "offline `--sql`: whether a client bought a number on our own loop was NOT checked; the\n"
        "narrower CHECK below refuses the downgrade if one did."
    ):
        bought = op.get_bind().scalar(
            sa.text("SELECT count(*) FROM engine_number_purchases WHERE engine = 'pipecat'")
        )
        if bought:
            raise RuntimeError(
                f"refusing to downgrade: {bought} client purchase(s) on our own loop are "
                "recorded, and their rows are what lets those clients give their numbers up"
            )
    op.execute("UPDATE number_applications SET filed_by = 'request' WHERE filed_by = 'itself'")
    _recheck("number_applications", _FILED_BY, "filed_by IN ('request', 'hand')")
    _recheck("engine_number_purchases", _ENGINE, "engine IN ('thinnest', 'bolna')")
    op.execute("ALTER TABLE number_applications FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE engine_number_purchases FORCE ROW LEVEL SECURITY")
