"""Our own call loop's agents and calls (D-1097)

Revision ID: f7b1d9c3a5e8
Revises: d1f8a3c6e2b9
Create Date: 2026-12-02 22:30:00.000000

`ENGINE=pipecat` has no vendor holding its agents and calls, so they are held here.

* `pipecat_agents` becomes one record per HOLDER: an agent, an inbound line, a campaign, a
  test copy or an experiment arm. `holder` says which; `engine_agent_ref`, already unique, is
  derived from tenant, agent and holder, so making the same holder twice finds the same row.
  `agent_id` loses its foreign key because an arm names its variant there. `tools` is what the
  agent can do during a call (never the secret it presents), and `script_override` the words a
  stopped agent says instead of its own, cleared by the next publish. `resolved_config` now
  holds the whole config, its dump-excluded fields included. `agent_config_version_id` and
  `variant_id` belonged to the loop removed by D-763 and are no longer written.
* `voice_calls`: one row per call, whose `id` is the call's `calls.id`. Who was on the line,
  what the dial carried and the loop's report (transcript included) are sealed envelopes in
  `dial_sealed` and `report_sealed`; nothing about a person is in the clear.
* Two reads that know no tenant yet, each limited to the one row the session names, on the
  pattern of `whatsapp_accounts_waba_read` (b7d3e9a1c5f2): the number a caller rang, and a
  call by its own id or the phone company's. SELECT only.
* `voice_call_scan`: the calls of every account that are unsettled, recent or due for
  clearing, entering each account under its own `app.tenant_id`. Ids and times only.

REVERSIBILITY. `downgrade()` drops the table, the function and the policies, and deletes the
`pipecat_agents` rows this release wrote: they have no config version to point at, and a
publish makes each of them again.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f7b1d9c3a5e8"
down_revision: str | None = "d1f8a3c6e2b9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

AGENTS = "pipecat_agents"
CALLS = "voice_calls"
SCAN = "voice_call_scan"
_TENANT = "(tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)"
_DIALLED = "NULLIF(current_setting('app.dialled_number', true), '')"
_CALL_KEY = "NULLIF(current_setting('app.voice_call_key', true), '')"
_AGENT_FK = "fk_pipecat_agents_agent_id_agents"

#: FROZEN COPIES, not imports: a migration keeps meaning what it meant on the day it ran.
_STATUSES = (
    "queued",
    "ringing",
    "in_progress",
    "completed",
    "failed",
    "no_answer",
    "busy",
    "voicemail",
)

_SCAN_SQL = f"""
CREATE OR REPLACE FUNCTION {SCAN}(wanted text, since timestamptz, cap integer)
RETURNS TABLE (scanned_tenant_id uuid, call_id uuid, began timestamptz)
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
AS $$
DECLARE
    entry_tenant text := current_setting('app.tenant_id', true);
    tenants uuid[];
    t uuid;
    room integer := cap;
    found_now integer;
BEGIN
    SELECT array_agg(o.id ORDER BY random()) INTO tenants FROM organizations o;
    FOREACH t IN ARRAY coalesce(tenants, ARRAY[]::uuid[]) LOOP
        EXIT WHEN room <= 0;
        PERFORM set_config('app.tenant_id', t::text, true);
        RETURN QUERY
            SELECT v.tenant_id, v.id, v.created_at FROM {CALLS} v
             WHERE v.tenant_id = t AND CASE wanted
                     WHEN 'unsettled' THEN v.settled_at IS NULL
                     WHEN 'recent' THEN v.created_at >= since
                     WHEN 'clearable' THEN v.settled_at < since
                          AND (v.dial_sealed IS NOT NULL OR v.report_sealed IS NOT NULL)
                     WHEN 'expired' THEN v.settled_at < since
                     ELSE false END
             ORDER BY v.created_at, v.id LIMIT room;
        GET DIAGNOSTICS found_now = ROW_COUNT;
        room := room - found_now;
    END LOOP;
    PERFORM set_config('app.tenant_id', coalesce(entry_tenant, ''), true);
END;
$$
"""


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.add_column(AGENTS, sa.Column("holder", sa.Text(), nullable=False, server_default=""))
    op.add_column(
        AGENTS,
        sa.Column(
            "tools", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
    )
    op.add_column(AGENTS, sa.Column("script_override", postgresql.JSONB(), nullable=True))
    op.alter_column(AGENTS, "agent_config_version_id", nullable=True)
    op.execute("DROP INDEX IF EXISTS ux_pipecat_agents_agent_variant")
    op.drop_constraint(_AGENT_FK, AGENTS, type_="foreignkey")
    op.create_index("ix_pipecat_agents_agent_id", AGENTS, ["agent_id"])

    op.create_table(
        CALLS,
        sa.Column("id", sa.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("engine_agent_ref", sa.Text(), nullable=False),
        sa.Column("direction", sa.Text(), nullable=False),
        sa.Column("carrier", sa.Text(), nullable=False),
        sa.Column("carrier_call_id", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False, server_default="queued"),
        sa.Column("cause", sa.Text(), nullable=False, server_default=""),
        sa.Column("time_limit_s", sa.Integer(), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_s", sa.Integer(), nullable=True),
        sa.Column("prompt_sha256", sa.Text(), nullable=True),
        sa.Column("recorded", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("handed_over_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("hand_over_status", sa.Text(), nullable=True),
        sa.Column("hand_over_s", sa.Integer(), nullable=True),
        sa.Column("reported_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("carrier_over_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dial_sealed", postgresql.JSONB(), nullable=True),
        sa.Column("report_sealed", postgresql.JSONB(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.CheckConstraint(
            "direction IN ('inbound', 'outbound')", name=op.f(f"ck_{CALLS}_direction_enum")
        ),
        sa.CheckConstraint("carrier IN ('plivo', 'exotel')", name=op.f(f"ck_{CALLS}_carrier_enum")),
        sa.CheckConstraint(f"status IN {_STATUSES!r}", name=op.f(f"ck_{CALLS}_status_enum")),
        sa.CheckConstraint(
            "settled_at IS NULL OR status NOT IN ('queued', 'ringing', 'in_progress')",
            name=op.f(f"ck_{CALLS}_settled_is_over"),
        ),
    )
    op.create_index("ix_voice_calls_tenant_created", CALLS, ["tenant_id", "created_at"])
    op.create_index(
        "ix_voice_calls_unsettled",
        CALLS,
        ["tenant_id", "engine_agent_ref"],
        postgresql_where=sa.text("settled_at IS NULL"),
    )
    op.create_index(
        "uq_voice_calls_carrier_call",
        CALLS,
        ["carrier_call_id", "carrier"],
        unique=True,
        postgresql_where=sa.text("carrier_call_id IS NOT NULL"),
    )
    op.execute(f"ALTER TABLE {CALLS} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {CALLS} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON {CALLS} FOR ALL USING {_TENANT} WITH CHECK {_TENANT}"
    )
    op.execute(
        f"CREATE POLICY voice_calls_key_read ON {CALLS} FOR SELECT "
        f"USING ({_TENANT} OR id::text = {_CALL_KEY} OR carrier_call_id = {_CALL_KEY})"
    )
    op.execute(
        "CREATE POLICY phone_numbers_dialled_read ON phone_numbers FOR SELECT "
        f"USING ({_TENANT} OR (released_at IS NULL AND e164 = {_DIALLED}))"
    )
    op.execute(_SCAN_SQL)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(f"DROP FUNCTION IF EXISTS {SCAN}(text, timestamptz, integer)")
    op.execute("DROP POLICY IF EXISTS phone_numbers_dialled_read ON phone_numbers")
    op.execute(f"DROP POLICY IF EXISTS voice_calls_key_read ON {CALLS}")
    op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {CALLS}")
    op.drop_table(CALLS)
    op.drop_index("ix_pipecat_agents_agent_id", table_name=AGENTS)
    # FORCE is off for this one statement: the owner's own delete would otherwise see no row.
    op.execute(f"ALTER TABLE {AGENTS} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM {AGENTS} WHERE agent_config_version_id IS NULL")
    op.execute(f"ALTER TABLE {AGENTS} FORCE ROW LEVEL SECURITY")
    op.create_foreign_key(_AGENT_FK, AGENTS, "agents", ["agent_id"], ["id"], ondelete="RESTRICT")
    op.execute(
        "CREATE UNIQUE INDEX ux_pipecat_agents_agent_variant ON pipecat_agents "
        "(agent_id, variant_id) NULLS NOT DISTINCT"
    )
    op.alter_column(AGENTS, "agent_config_version_id", nullable=False)
    for column in ("script_override", "tools", "holder"):
        op.drop_column(AGENTS, column)
