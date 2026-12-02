"""A voice platform that can only be asked in writing to erase a call (D-1097)

Revision ID: b6d9f2e4a7c1
Revises: e7b2d4f9a1c6
Create Date: 2026-12-02 23:00:00.000000

`processor_erasure_tasks.processor` admits `voice_engine_manual`: a platform whose API deletes
no single call, so a person writes to it and records its answer. A role of its own rather than
another `voice_engine` row, because one erasure may reach calls on two platforms after an engine
switch, the table holds one task per (erasure, processor), and the `voice_engine` task is
confirmed by code once the platform that does delete per call has answered.

REVERSIBILITY. `downgrade()` deletes the tasks of that role, which the narrower CHECK could not
hold, bracketed because FORCEd RLS hides every row from the owner on an unset tenant
(e3a7c05b91d4 carries the argument).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "b6d9f2e4a7c1"
down_revision: str | None = "e7b2d4f9a1c6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "processor_erasure_tasks"
#: The bare name: `alembic/env.py`'s naming convention renders it (e3a7c05b91d4).
_NAME = "processor_is_known"
_OLD = "processor IN ('voice_engine', 'speech', 'llm', 'telephony')"
_NEW = "processor IN ('voice_engine', 'voice_engine_manual', 'speech', 'llm', 'telephony')"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.drop_constraint(_NAME, TABLE, type_="check")
    op.create_check_constraint(_NAME, TABLE, _NEW)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(f"ALTER TABLE {TABLE} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM {TABLE} WHERE processor = 'voice_engine_manual'")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    op.drop_constraint(_NAME, TABLE, type_="check")
    op.create_check_constraint(_NAME, TABLE, _OLD)
