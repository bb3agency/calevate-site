"""Call mistakes are judged from the calls on the engine in use

Revision ID: c3f7a1e9d5b4
Revises: b7d3e1f5a9c2
Create Date: 2026-12-19 12:00:00.000000

`checked_call_scan(since, handles)`: what the operator's board and the hourly watch read to say
whether a mistake still reaches callers. It enters each client under its own `app.tenant_id`,
the way `call_mistake_scan` (e7b3c9d1a4f2) does, never a `BYPASSRLS` owner, and returns ids,
kinds, turn indexes and times only (hard rule 6).

A call counts once it has a transcript, because only then was it checked (one that showed a
mistake was checked too, even after its transcript is gone), and only when its handle matches
`handles`, so an engine that no longer carries calls never counts as today's.
`seq` numbers a client's checked calls in order, so the calls between two sightings are a
subtraction. Only the first, the last and the calls that showed a mistake are returned: a busy
client's clean calls are counted in the database instead of sent.

REVERSIBILITY. `downgrade()` drops the function; it holds no data.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "c3f7a1e9d5b4"
down_revision: str | None = "b7d3e1f5a9c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FUNCTION = "checked_call_scan"

_FUNCTION_SQL = f"""
CREATE FUNCTION {FUNCTION}(since timestamptz, handles text)
RETURNS TABLE (
    scanned_tenant_id uuid,
    agent_id uuid,
    call_id uuid,
    call_started_at timestamptz,
    seq bigint,
    kinds text[],
    turn_idxs integer[]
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
            WITH checked AS (
                SELECT c.id, c.agent_id AS agent, c.started_at,
                       row_number() OVER (ORDER BY c.started_at, c.id) AS n,
                       count(*) OVER () AS total
                  FROM calls c
                 WHERE c.started_at >= since AND c.engine_call_id ~ handles
                   AND (EXISTS (SELECT 1 FROM transcript_turns tt WHERE tt.call_id = c.id)
                        OR EXISTS (SELECT 1 FROM call_mistakes x WHERE x.call_id = c.id))
            )
            SELECT t, k.agent, k.id, k.started_at, k.n,
                   COALESCE(m.found, '{{}}'::text[]), COALESCE(m.turns, '{{}}'::integer[])
              FROM checked k
              LEFT JOIN LATERAL (
                    SELECT array_agg(cm.kind ORDER BY cm.kind) AS found,
                           array_agg(cm.turn_idx ORDER BY cm.kind) AS turns
                      FROM call_mistakes cm WHERE cm.call_id = k.id
                   ) m ON true
             WHERE m.found IS NOT NULL OR k.n IN (1, k.total)
             ORDER BY k.n;
    END LOOP;
    PERFORM set_config('app.tenant_id', coalesce(entry_tenant, ''), true);
END;
$$
"""


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(_FUNCTION_SQL)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}(timestamptz, text)")
