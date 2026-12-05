"""The healer fixes an agent's speech habits in its call rules (D-1089)

Revision ID: d1f8a3c6e2b9
Revises: b8e3d1f7a4c2
Create Date: 2026-12-02 12:00:00.000000

* `agent_speech_heals`: one row per block of rules the healer wrote into one agent's call
  rules from its own real calls (`agents/speech_heal`): the kinds it covers, the block, the
  words it was built from, its state (watching, fixed, rolled_back), why a block was put
  back, the baseline and watched tallies, and the block it followed. The newest row watching
  or fixed is the block in force, so the rows are the rollback history. Tenant data, so
  FORCEd RLS in this migration (hard rule 1). At most one block per agent is watched at a
  time (`uq_agent_speech_heals_watching`).
* `agent_speech_heal_scan(since)`: the operator's board across clients, entering each client
  under its own `app.tenant_id` as `agent_mistake_fix_scan` (c4e8a2f6d1b9) does. Kinds,
  states and counts only, never the block's words.

REVERSIBILITY. `downgrade()` drops the function and the table. An agent's call rules lose
the block on its next publish; the steps are also recorded in `heal_actions`.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d1f8a3c6e2b9"
down_revision: str | None = "b8e3d1f7a4c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HEALS = "agent_speech_heals"
FUNCTION = "agent_speech_heal_scan"
POLICY = "tenant_isolation"
_GUC = "NULLIF(current_setting('app.tenant_id', true), '')"
_OWN_TENANT = f"(tenant_id = ({_GUC})::uuid)"

#: FROZEN COPIES, not imports: a migration keeps meaning what it meant on the day it ran.
_STATES = ("watching", "fixed", "rolled_back")
_ENDINGS = ("came_back", "worse")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


_FUNCTION_SQL = f"""
CREATE OR REPLACE FUNCTION {FUNCTION}(since timestamptz)
RETURNS TABLE (
    scanned_tenant_id uuid,
    heal_id uuid,
    agent_id uuid,
    agent_name text,
    kinds text[],
    state text,
    ended_because text,
    block_chars integer,
    calls_watched integer,
    applied_at timestamptz,
    settled_at timestamptz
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
            SELECT t, h.id, h.agent_id, a.name::text, h.kinds, h.state, h.ended_because,
                   length(h.block)::integer, COALESCE((h.outcome->>'calls')::integer, 0),
                   h.applied_at, h.settled_at
              FROM {HEALS} h JOIN agents a ON a.id = h.agent_id
             WHERE h.applied_at >= since OR h.state IN ('watching', 'fixed');
    END LOOP;
    PERFORM set_config('app.tenant_id', coalesce(entry_tenant, ''), true);
END;
$$
"""


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.create_table(
        HEALS,
        sa.Column("id", sa.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "agent_id",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("agents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kinds", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("block", sa.Text(), nullable=False),
        sa.Column("habits", postgresql.JSONB(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False, server_default="watching"),
        sa.Column("ended_because", sa.Text(), nullable=True),
        sa.Column("baseline", postgresql.JSONB(), nullable=False),
        sa.Column("outcome", postgresql.JSONB(), nullable=True),
        sa.Column(
            "previous_id",
            sa.UUID(as_uuid=True),
            sa.ForeignKey(f"{HEALS}.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("live_apply_run_id", sa.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "applied_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.CheckConstraint(_in("state", _STATES), name=op.f(f"ck_{HEALS}_state_enum")),
        sa.CheckConstraint(
            f"ended_because IS NULL OR {_in('ended_because', _ENDINGS)}",
            name=op.f(f"ck_{HEALS}_ended_because_enum"),
        ),
        sa.CheckConstraint(
            "(state IN ('fixed', 'rolled_back')) = (settled_at IS NOT NULL)",
            name=op.f(f"ck_{HEALS}_settled_iff"),
        ),
        sa.CheckConstraint(
            "(state = 'rolled_back') = (ended_because IS NOT NULL)",
            name=op.f(f"ck_{HEALS}_ended_iff_rolled_back"),
        ),
        sa.CheckConstraint("block <> ''", name=op.f(f"ck_{HEALS}_block_not_blank")),
    )
    op.create_index(
        "uq_agent_speech_heals_watching",
        HEALS,
        ["agent_id"],
        unique=True,
        postgresql_where=sa.text("state = 'watching'"),
    )
    op.create_index(
        "ix_agent_speech_heals_agent",
        HEALS,
        ["tenant_id", "agent_id", sa.text("applied_at DESC")],
    )
    op.create_index("ix_agent_speech_heals_previous", HEALS, ["previous_id"])
    op.execute(f"ALTER TABLE {HEALS} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {HEALS} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {POLICY} ON {HEALS} FOR ALL USING {_OWN_TENANT} WITH CHECK {_OWN_TENANT}"
    )
    op.execute(_FUNCTION_SQL)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}(timestamptz)")
    op.execute(f"DROP POLICY IF EXISTS {POLICY} ON {HEALS}")
    op.drop_index("ix_agent_speech_heals_previous", table_name=HEALS)
    op.drop_index("ix_agent_speech_heals_agent", table_name=HEALS)
    op.drop_index("uq_agent_speech_heals_watching", table_name=HEALS)
    op.drop_table(HEALS)
