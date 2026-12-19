"""What our call loop stopped before the caller heard it, per call

Revision ID: a9c3e7f1b5d2
Revises: c6f2a9d4e7b1
Create Date: 2026-12-19

* `calls.speech_stops`: `[{"kind", "action", "count"}]` as the loop reported it, NULL on every
  call that reported none. Counts and names of kinds, never words (hard rule 6), so it outlives
  the transcript as `engine_quality` does. On `calls`, whose tenant policy covers it.
* `speech_stop_scan(since)`: the admin roll-up across clients, entering each under its own
  `app.tenant_id` as `call_mistake_scan` (e7b3c9d1a4f2) does, never a `BYPASSRLS` owner.

REVERSIBILITY. `downgrade()` drops both. The counts are in each call's sealed report too.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a9c3e7f1b5d2"
down_revision: str | None = "c6f2a9d4e7b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FUNCTION = "speech_stop_scan"

_FUNCTION_SQL = f"""
CREATE OR REPLACE FUNCTION {FUNCTION}(since timestamptz)
RETURNS TABLE (
    scanned_tenant_id uuid,
    call_id uuid,
    kind text,
    action text,
    stopped bigint
)
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
AS $$
DECLARE
    entry_tenant text := current_setting('app.tenant_id', true);
    t uuid;
BEGIN
    FOR t IN SELECT o.id FROM organizations o WHERE o.deleted_at IS NULL ORDER BY 1 LOOP
        PERFORM set_config('app.tenant_id', t::text, true);
        RETURN QUERY
            SELECT t, c.id, s.kind, s.action, s.count
              FROM calls c
             CROSS JOIN LATERAL jsonb_to_recordset(c.speech_stops)
                   AS s(kind text, action text, count bigint)
             WHERE c.speech_stops IS NOT NULL AND c.started_at >= since;
    END LOOP;
    PERFORM set_config('app.tenant_id', coalesce(entry_tenant, ''), true);
END;
$$
"""


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.add_column("calls", sa.Column("speech_stops", postgresql.JSONB(), nullable=True))
    op.create_check_constraint(
        "speech_stops_is_a_list",
        "calls",
        "speech_stops IS NULL OR jsonb_typeof(speech_stops) = 'array'",
    )
    op.execute(_FUNCTION_SQL)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}(timestamptz)")
    op.drop_constraint("speech_stops_is_a_list", "calls", type_="check")
    op.drop_column("calls", "speech_stops")
