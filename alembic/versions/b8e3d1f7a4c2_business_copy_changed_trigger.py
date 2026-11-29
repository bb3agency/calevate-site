"""business copy runs when what it is written from changes

`business_copies.last_trigger` and `generated_trigger` gain `changed`: a run queued by a
change to the business's own details (its type, profile, facts, overview or knowledge), so the
examples and the capability profile follow the business instead of waiting up to 15 days
(`tenancy/business_copy.queue_on_change`).

Downgrade rewrites `changed` to `refresh` on both columns (the nearest older meaning: a run
somebody on the account caused) and restores the older list.

Revision ID: b8e3d1f7a4c2
Revises: d4a8c2e6f1b3
Create Date: 2026-11-29 12:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "b8e3d1f7a4c2"
down_revision: str | None = "d4a8c2e6f1b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "business_copies"
#: Spelled out rather than imported: a migration is a snapshot.
BEFORE = ("signup", "refresh", "scheduled", "operator", "first_run")
AFTER = (*BEFORE, "changed")
COLUMNS = ("last_trigger", "generated_trigger")


def _replace(column: str, allowed: tuple[str, ...]) -> None:
    name = op.f(f"ck_{TABLE}_{column}_enum")
    op.drop_constraint(name, TABLE, type_="check")
    op.create_check_constraint(name, TABLE, f"{column} IS NULL OR {column} IN {allowed!r}")


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    for column in COLUMNS:
        _replace(column, AFTER)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    for column in COLUMNS:
        op.execute(f"UPDATE {TABLE} SET {column} = 'refresh' WHERE {column} = 'changed'")
        _replace(column, BEFORE)
