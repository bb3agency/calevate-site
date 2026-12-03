"""One ledger row per backup provider, per unit, per call (D-1097)

Revision ID: d4a7e1c9b2f6
Revises: c8e2a5f7d1b4
Create Date: 2026-12-03 14:00:00.000000

What a backup provider served on a call is an `other` row (`meta.kind = 'backup_provider'`,
`pipeline.BACKUP_USAGE_META_KIND`). `other` is outside the metering keys because hard rule 4's
corrections are `other` rows too and a call may have several, so a backup gets a key of its own:
the call, the backup's place in the call's list and the unit. No row is of this kind yet.

REVERSIBILITY. `downgrade()` drops the index and no row.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "d4a7e1c9b2f6"
down_revision: str | None = "c8e2a5f7d1b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "ux_usage_events_tenant_call_backup"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(
        f"CREATE UNIQUE INDEX {_INDEX} ON usage_events "
        "(tenant_id, call_id, (meta->>'backup'), (meta->>'unit')) "
        "WHERE call_id IS NOT NULL AND unit_type = 'other' "
        "AND meta->>'kind' = 'backup_provider'"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(f"DROP INDEX IF EXISTS {_INDEX}")
