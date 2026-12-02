"""Switching the voice engine and moving every agent across (D-1097)

Revision ID: e7b2d4f9a1c6
Revises: f7b1d9c3a5e8
Create Date: 2026-12-02 18:00:00.000000

* `engine_switch_runs`: one switch from one engine to another and the walk that moves each
  agent: how many, how many moved, which failed and why. No tenant_id, admin realm only, like
  `live_apply_runs`: the walk crosses every client. At most one is open at a time
  (`uq_engine_switch_runs_open`).
* `agent_voice_moves`: which voice stands in for which, per agent, when an agent moves to an
  engine that cannot speak the one it had. Moving back reads it to give the agent its own
  voice again. Tenant data, so FORCEd RLS here (hard rule 1).
* `engine_agent_routes.left_at`: this engine agent's holder has moved to another engine and it
  stays only to answer numbers that engine holds, until they are given up.
* `phone_numbers.provider` admits `bolna` and `pipecat`: a number held by the engine that
  answers on it.
* `outbound_lines_on_engine(...)`: outbound calls running on one engine, across clients, so
  calls still finishing on the old engine take no line from the new one. SECURITY INVOKER,
  walking clients under their own `app.tenant_id`, as `dispatch_scan` (a8d4f21c9b06) does.

REVERSIBILITY. `downgrade()` drops all of it and refuses while a number is recorded under one
of the two new providers, which the narrower CHECK could not hold.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from apps.api.db.migration_offline import probe_skipped_offline

revision: str = "e7b2d4f9a1c6"
down_revision: str | None = "f7b1d9c3a5e8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RUNS = "engine_switch_runs"
VOICES = "agent_voice_moves"
FUNCTION = "outbound_lines_on_engine"
POLICY = "tenant_isolation"
_GUC = "NULLIF(current_setting('app.tenant_id', true), '')"
_OWN_TENANT = f"(tenant_id = ({_GUC})::uuid)"

#: FROZEN COPIES, not imports: a migration keeps meaning what it meant on the day it ran.
_STATUSES = ("running", "paused", "done", "cancelled")
_CHECK = "ck_phone_numbers_provider_carrier"
_WIDENED = "provider IS NULL OR provider IN ('plivo', 'thinnest', 'bolna', 'pipecat')"
_ORIGINAL = "provider IS NULL OR provider IN ('plivo', 'thinnest')"


def _ts(name: str) -> sa.Column[object]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


_FUNCTION_SQL = f"""
CREATE FUNCTION {FUNCTION}(p_handles text, p_horizon interval)
RETURNS integer
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
AS $$
DECLARE
    entry_tenant text := current_setting('app.tenant_id', true);
    t uuid;
    in_use integer := 0;
    here integer;
BEGIN
    FOR t IN SELECT DISTINCT r.tenant_id FROM engine_agent_routes r ORDER BY 1 LOOP
        PERFORM set_config('app.tenant_id', t::text, true);
        SELECT count(*) INTO here
          FROM calls c
         WHERE c.tenant_id = t
           AND c.direction = 'outbound'
           AND c.status IN ('queued', 'ringing', 'in_progress')
           AND c.created_at > now() - p_horizon
           AND coalesce(c.engine_agent_ref, '') ~ p_handles;
        in_use := in_use + here;
    END LOOP;
    PERFORM set_config('app.tenant_id', coalesce(entry_tenant, ''), true);
    RETURN in_use;
END;
$$
"""


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.create_table(
        RUNS,
        sa.Column("id", sa.UUID(as_uuid=True), primary_key=True),
        sa.Column("from_engine", sa.Text(), nullable=False),
        sa.Column("to_engine", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="running"),
        sa.Column("total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("moved", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "failures", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        sa.Column("cursor_tenant_id", sa.UUID(as_uuid=True), nullable=True),
        sa.Column("cursor_agent_id", sa.UUID(as_uuid=True), nullable=True),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("requested_by", sa.UUID(as_uuid=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.CheckConstraint(
            f"status IN ({', '.join(repr(s) for s in _STATUSES)})",
            name=op.f(f"ck_{RUNS}_status_enum"),
        ),
        sa.CheckConstraint("from_engine <> to_engine", name=op.f(f"ck_{RUNS}_moves")),
        sa.CheckConstraint("total >= 0 AND moved >= 0", name=op.f(f"ck_{RUNS}_counts_nonnegative")),
        sa.CheckConstraint(
            "(status IN ('done', 'cancelled')) = (finished_at IS NOT NULL)",
            name=op.f(f"ck_{RUNS}_finished_iff"),
        ),
    )
    op.create_index(
        "uq_engine_switch_runs_open",
        RUNS,
        [sa.text("(status IN ('running', 'paused'))")],
        unique=True,
        postgresql_where=sa.text("status IN ('running', 'paused')"),
    )
    op.create_index("ix_engine_switch_runs_created", RUNS, [sa.text("created_at DESC")])

    op.create_table(
        VOICES,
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
        sa.Column("from_voice", sa.Text(), nullable=False),
        sa.Column("to_voice", sa.Text(), nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.CheckConstraint("from_voice <> to_voice", name=op.f(f"ck_{VOICES}_moves")),
        sa.UniqueConstraint("agent_id", "from_voice", "to_voice", name=f"uq_{VOICES}_pair"),
    )
    op.create_index(f"ix_{VOICES}_tenant_id", VOICES, ["tenant_id"])
    op.execute(f"ALTER TABLE {VOICES} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {VOICES} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {POLICY} ON {VOICES} FOR ALL USING {_OWN_TENANT} WITH CHECK {_OWN_TENANT}"
    )

    op.add_column(
        "engine_agent_routes", sa.Column("left_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.execute(f"ALTER TABLE phone_numbers DROP CONSTRAINT IF EXISTS {_CHECK}")
    op.execute(f"ALTER TABLE phone_numbers ADD CONSTRAINT {_CHECK} CHECK ({_WIDENED})")
    op.execute(_FUNCTION_SQL)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    if not probe_skipped_offline(
        "offline `--sql`: the pre-flight that refuses to narrow ck_phone_numbers_provider_carrier\n"
        "while a Bolna or own-loop number is recorded was NOT run. Check first with:\n"
        "SELECT count(*) FROM phone_numbers WHERE provider IN ('bolna', 'pipecat');"
    ):
        # FORCEd RLS is fail-closed for the owner on an unset tenant, so an unbracketed
        # count reads zero (a3d9e6f1c204's bracket, for its reason).
        op.execute("ALTER TABLE phone_numbers NO FORCE ROW LEVEL SECURITY")
        held = (
            op.get_bind()
            .execute(
                sa.text(
                    "SELECT count(*) FROM phone_numbers WHERE provider IN ('bolna', 'pipecat')"
                )
            )
            .scalar_one()
        )
        op.execute("ALTER TABLE phone_numbers FORCE ROW LEVEL SECURITY")
        if held:
            raise RuntimeError(
                f"{held} phone number(s) are held by Bolna or our own loop. Release or re-record "
                "them first; there is no other holder to rewrite them to."
            )
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}(text, interval)")
    op.execute(f"ALTER TABLE phone_numbers DROP CONSTRAINT IF EXISTS {_CHECK}")
    op.execute(f"ALTER TABLE phone_numbers ADD CONSTRAINT {_CHECK} CHECK ({_ORIGINAL})")
    op.drop_column("engine_agent_routes", "left_at")
    op.execute(f"DROP POLICY IF EXISTS {POLICY} ON {VOICES}")
    op.drop_index(f"ix_{VOICES}_tenant_id", table_name=VOICES)
    op.drop_table(VOICES)
    op.drop_index("ix_engine_switch_runs_created", table_name=RUNS)
    op.drop_index("uq_engine_switch_runs_open", table_name=RUNS)
    op.drop_table(RUNS)
