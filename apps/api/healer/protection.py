"""Protecting a client's line while their agent is broken, and giving it back (D-701).

INBOUND: callers are handed to the client's own fallback phone where the voice platform
can do it, otherwise the line answers with the neutral can't-take-your-call sentence the
empty-wallet path already uses. On Bolna a number of our own Plivo account is pointed at the
phone by Plivo (`healer/carrier_forwards`) and every other number reaches the agent, told to
hand each caller over; on our own loop the phone company is asked to move each call as it
opens (`agents/service.ForwardsLine`), where the carrier can move one. The restore gives each
back.

THE CALL-BACK LIST IS THE INCIDENT'S OWN LIST OF CALLS, NOT `scheduled_callbacks`. That
table is dialled automatically by the agent at the booked time, and these callers never
asked to be rung back; an unrequested automated call is exactly what the dial gate exists
to refuse. The client sees how many callers reached the broken line and opens those calls
from the incident to ring them back themselves.

OUTBOUND: the agent's running campaigns are paused and marked with the incident
(`campaigns.paused_by_heal_id`), so the restore resumes only its own pauses; on restore,
contacts whose last attempt during the incident was a broken call get the attempt back,
the same refund `_refuse_contact` gives a dial blocked on our side.

Every function here but `outage_covers` runs inside the caller's `tenant_session` (RLS is
the scoping); that one reads the platform's open outages first and opens its own.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.engine_scope import engine_of_handle

from apps.api.agents.service import (
    CAMPAIGN_HOLDING_STATUSES,
    INBOUND_SILENCE_HEALER,
    HealerHold,
    apply_healer_silence,
    lift_healer_silence,
)
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import get_engine
from apps.api.healer import incidents
from apps.api.healer.health import SHORT_CALL_S
from apps.api.integrations import events as integration_events

ClientIncidentKind = Literal[
    "agent_unwell",
    "line_protected",
    "platform_outage",
    "script_fixed",
    "script_fix_waiting",
    "script_check_fixed",
    "script_check_waiting",
    "voice_switched",
    "script_fix_proposed",
]


async def fallback_phone(session: AsyncSession) -> str | None:
    """The tenant's own fallback phone, or None."""
    row = (await session.execute(text("SELECT phone_e164 FROM heal_fallback_phones"))).first()
    return str(row[0]) if row else None


async def set_fallback_phone(
    session: AsyncSession, *, tenant_id: UUID, user_id: UUID | None, phone_e164: str
) -> None:
    """Save the phone a held line's callers are passed to. `PUT /v1/healer/fallback-phone`
    and Pip's `line_protection_phone_set` both call this; the number is validated by the
    caller's model (`routes.FallbackPhoneIn`).

    A phone that forwards to the WHYB Voice number would bring a held line's callers straight
    back to it (D-746), so it is refused here rather than in each door."""
    from apps.api.forwarding.service import assert_not_forwarded

    await assert_not_forwarded(session, [phone_e164])
    await session.execute(
        text(
            "INSERT INTO heal_fallback_phones (id, tenant_id, phone_e164, updated_by, "
            "created_at, updated_at) VALUES (:id, :tid, :phone, :by, now(), now()) "
            "ON CONFLICT (tenant_id) DO UPDATE SET phone_e164 = EXCLUDED.phone_e164, "
            "updated_by = EXCLUDED.updated_by, updated_at = now()"
        ),
        {"id": uuid7(), "tid": tenant_id, "phone": phone_e164, "by": user_id},
    )


async def clear_fallback_phone(session: AsyncSession) -> bool:
    """Remove the fallback phone; a held line then plays a short message. True when one
    was set."""
    removed = (await session.execute(text("DELETE FROM heal_fallback_phones RETURNING id"))).first()
    return removed is not None


async def forward_target(session: AsyncSession, *, agent_id: UUID) -> str | None:
    """The phone to forward this agent's callers to, if the healer is forwarding them."""
    row = (
        await session.execute(
            text(
                "SELECT 1 FROM heal_client_incidents WHERE agent_id = :aid AND state = 'open' "
                "AND protection = 'forwarded' LIMIT 1"
            ),
            {"aid": agent_id},
        )
    ).first()
    return await fallback_phone(session) if row else None


async def healer_holds_line(session: AsyncSession, *, agent_id: UUID) -> bool:
    row = (
        await session.execute(
            text("SELECT inbound_silence_reason FROM agents WHERE id = :aid"), {"aid": agent_id}
        )
    ).first()
    return row is not None and row[0] == INBOUND_SILENCE_HEALER


async def client_incident(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    incident_id: UUID,
    agent_id: UUID | None,
    kind: ClientIncidentKind,
) -> UUID:
    """The client's row for this incident (one per incident, tenant and agent).

    A row the line was already given back on is opened again: the line broke a second time
    under the same incident, so the owner is told again and its screens show it held. It opens
    from when the line was given back, so the calls missed since then are the ones counted.
    """
    row = (
        await session.execute(
            text(
                "INSERT INTO heal_client_incidents (id, tenant_id, incident_id, agent_id, kind, "
                "protection, state, opened_at, created_at, updated_at) VALUES (:id, :tid, :iid, "
                ":aid, :kind, 'none', 'open', now(), now(), now()) ON CONFLICT (incident_id, "
                "tenant_id, agent_id) DO UPDATE SET kind = CASE WHEN heal_client_incidents.kind "
                "= 'agent_unwell' THEN EXCLUDED.kind ELSE heal_client_incidents.kind END, "
                "opened_at = CASE WHEN heal_client_incidents.state = 'resolved' "
                "THEN COALESCE(heal_client_incidents.resolved_at, now()) "
                "ELSE heal_client_incidents.opened_at END, "
                "protection = CASE WHEN heal_client_incidents.state = 'resolved' "
                "THEN 'none' ELSE heal_client_incidents.protection END, "
                "protected_at = CASE WHEN heal_client_incidents.state = 'resolved' "
                "THEN NULL ELSE heal_client_incidents.protected_at END, "
                "campaigns_paused = CASE WHEN heal_client_incidents.state = 'resolved' "
                "THEN 0 ELSE heal_client_incidents.campaigns_paused END, "
                "requeued = CASE WHEN heal_client_incidents.state = 'resolved' "
                "THEN 0 ELSE heal_client_incidents.requeued END, "
                "missed_calls = CASE WHEN heal_client_incidents.state = 'resolved' "
                "THEN 0 ELSE heal_client_incidents.missed_calls END, "
                "notified_at = CASE WHEN heal_client_incidents.state = 'resolved' "
                "THEN NULL ELSE heal_client_incidents.notified_at END, "
                "notified_by = CASE WHEN heal_client_incidents.state = 'resolved' "
                "THEN NULL ELSE heal_client_incidents.notified_by END, "
                "restored_notified_at = CASE WHEN heal_client_incidents.state = 'resolved' "
                "THEN NULL ELSE heal_client_incidents.restored_notified_at END, "
                "resolved_at = NULL, state = 'open', updated_at = now() RETURNING id"
            ),
            {"id": uuid7(), "tid": tenant_id, "iid": incident_id, "aid": agent_id, "kind": kind},
        )
    ).one()
    return UUID(str(row[0]))


@dataclass(frozen=True, slots=True)
class Held:
    hold: HealerHold
    campaigns_paused: int


async def protect_agent(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    incident_id: UUID,
    agent_id: UUID,
    kind: ClientIncidentKind = "line_protected",
    forward: bool = True,
) -> Held:
    """Hold one agent's line and pause its running campaigns. Vendor errors propagate."""
    client_row = await client_incident(
        session, tenant_id=tenant_id, incident_id=incident_id, agent_id=agent_id, kind=kind
    )
    phone = await fallback_phone(session) if forward else None
    hold = await apply_healer_silence(
        session, get_engine(), tenant_id=tenant_id, agent_id=agent_id, forward_to=phone
    )
    paused = (
        await session.execute(
            text(
                "UPDATE campaigns SET status = 'paused', paused_by_heal_id = :iid, "
                "updated_at = now() WHERE agent_id = :aid AND status = 'running' RETURNING id"
            ),
            {"iid": incident_id, "aid": agent_id},
        )
    ).all()
    await integration_events.emit_campaign_status_changed(
        session, campaign_ids=[UUID(str(r[0])) for r in paused], change="paused"
    )
    protection = hold if hold in ("paused", "forwarded") else "none"
    await session.execute(
        text(
            "UPDATE heal_client_incidents SET protection = CASE WHEN CAST(:p AS text) = 'none' "
            "THEN protection "
            "ELSE CAST(:p AS text) END, protected_at = COALESCE(protected_at, now()), "
            "campaigns_paused = "
            "campaigns_paused + CAST(:n AS integer), must_act = must_act OR "
            "(CAST(:p AS text) = 'none' AND CAST(:n AS integer) = 0), "
            "updated_at = now() WHERE id = :id"
        ),
        {"id": client_row, "p": protection, "n": len(paused)},
    )
    return Held(hold=hold, campaigns_paused=len(paused))


@dataclass(frozen=True, slots=True)
class Restored:
    lifted: bool
    campaigns_resumed: int
    requeued: int
    missed_calls: int


async def restore_agent(
    session: AsyncSession, *, tenant_id: UUID, incident_id: UUID, agent_id: UUID
) -> Restored:
    """Give the line back, resume only this incident's campaign pauses, re-queue the
    attempts that failed while the agent was broken, and close the client's row."""
    opened = (
        await session.execute(
            text(
                "SELECT opened_at FROM heal_client_incidents WHERE incident_id = :iid "
                "AND agent_id = :aid"
            ),
            {"iid": incident_id, "aid": agent_id},
        )
    ).first()
    since: datetime | None = opened[0] if opened else None
    lifted = await lift_healer_silence(session, tenant_id=tenant_id, agent_id=agent_id)
    resumed = (
        await session.execute(
            text(
                # An archived campaign stays put (F-10), as at a maintenance window's end:
                # only Restore, then Resume, wakes it. Nor does one whose agent was archived.
                "UPDATE campaigns SET status = CASE WHEN status = 'paused' "
                "AND archived_at IS NULL "
                "AND EXISTS (SELECT 1 FROM agents a WHERE a.id = campaigns.agent_id "
                "  AND a.status <> 'archived' AND a.deleted_at IS NULL) "
                "THEN 'running' "
                "ELSE status END, paused_by_heal_id = NULL, updated_at = now() "
                "WHERE paused_by_heal_id = :iid AND agent_id = :aid RETURNING status, id"
            ),
            {"iid": incident_id, "aid": agent_id},
        )
    ).all()
    await integration_events.emit_campaign_status_changed(
        session,
        campaign_ids=[UUID(str(r[1])) for r in resumed if r[0] == "running"],
        change="resumed",
        reason="protection_ended",
    )
    requeued = 0
    missed = 0
    if since is not None:
        requeued = len(
            (
                await session.execute(
                    text(
                        "UPDATE campaign_contacts cc SET status = 'pending', attempts = "
                        "GREATEST(cc.attempts - 1, 0), next_attempt_at = now(), updated_at = "
                        "now() FROM calls c, campaigns k WHERE cc.last_call_id = c.id AND "
                        "cc.campaign_id = k.id AND k.agent_id = :aid AND c.created_at >= "
                        ":since AND cc.status IN ('pending', 'no_answer', 'failed') AND "
                        "(c.status = 'failed' OR (c.status = 'completed' AND "
                        "coalesce(c.duration_s, 0) < :short)) RETURNING cc.id"
                    ),
                    {"aid": agent_id, "since": since, "short": SHORT_CALL_S},
                )
            ).all()
        )
        missed = int(
            (
                await session.execute(
                    text(
                        "SELECT count(*) FROM calls WHERE agent_id = :aid AND direction = "
                        "'inbound' AND created_at >= :since AND NOT trial_call AND (status = "
                        "'failed' OR (status = 'completed' AND coalesce(duration_s, 0) < :short))"
                    ),
                    {"aid": agent_id, "since": since, "short": SHORT_CALL_S},
                )
            ).scalar_one()
        )
    await session.execute(
        text(
            "UPDATE heal_client_incidents SET state = 'resolved', resolved_at = now(), "
            "requeued = requeued + :rq, missed_calls = :missed, updated_at = now() "
            "WHERE incident_id = :iid AND agent_id = :aid AND state = 'open'"
        ),
        {"iid": incident_id, "aid": agent_id, "rq": requeued, "missed": missed},
    )
    return Restored(
        lifted=lifted,
        campaigns_resumed=sum(1 for row in resumed if row[0] == "running"),
        requeued=requeued,
        missed_calls=missed,
    )


async def resolve_client_rows(session: AsyncSession, *, incident_id: UUID) -> int:
    """Close the client's rows for an incident that needed no protection."""
    result = await session.execute(
        text(
            "UPDATE heal_client_incidents SET state = 'resolved', resolved_at = now(), "
            "updated_at = now() WHERE incident_id = :iid AND state = 'open'"
        ),
        {"iid": incident_id},
    )
    return int(getattr(result, "rowcount", 0) or 0)


#: Every engine agent that answers or calls for these agents: their own, their live inbound
#: lines' (D-997) and their running or paused campaigns' (D-1003).
_AGENT_REFS_SQL = (
    "SELECT a.id, a.engine_agent_ref FROM agents a WHERE a.id = ANY(:ids) "
    "AND a.engine_agent_ref IS NOT NULL UNION ALL "
    "SELECT l.agent_id, l.engine_agent_ref FROM inbound_lines l WHERE l.agent_id = ANY(:ids) "
    "AND l.archived_at IS NULL AND l.published_at IS NOT NULL "
    "AND l.engine_agent_ref IS NOT NULL UNION ALL "
    "SELECT g.agent_id, g.engine_agent_ref FROM campaigns g WHERE g.agent_id = ANY(:ids) "
    "AND g.archived_at IS NULL AND g.engine_agent_ref IS NOT NULL AND g.status = ANY(:holding)"
)


async def agent_engines(
    session: AsyncSession, agent_ids: Sequence[UUID]
) -> dict[UUID, frozenset[str]]:
    """The engines each agent's calls run on, read from the handles that answer or call for
    it (D-1097: an agent stays on the engine that made it until it is moved). An agent with no
    handle yet is the selected engine's, where its first publish goes. One whose every handle
    is a retired engine's is on none: no call reaches it, so there is nothing to hold or check."""
    if not agent_ids:
        return {}
    selected = get_settings().engine
    rows = (
        await session.execute(
            text(_AGENT_REFS_SQL),
            {"ids": list(agent_ids), "holding": list(CAMPAIGN_HOLDING_STATUSES)},
        )
    ).all()
    found: dict[UUID, set[str]] = {a: {selected} for a in agent_ids}
    for agent_id, _ref in rows:
        found[UUID(str(agent_id))] = set()
    for agent_id, ref in rows:
        # A retired handle names no engine any more: nothing of it can break or be held.
        if (engine := engine_of_handle(str(ref), selected=selected)) is not None:
            found[UUID(str(agent_id))].add(engine)
    return {a: frozenset(found[a]) for a in agent_ids}


async def outage_covers(tenant_id: UUID, agent_id: UUID) -> bool:
    """Whether an open engine outage already holds this agent's line: one is open for an
    engine its calls run on. Answers without a tenant read while no outage is open."""
    async with untenanted_session() as session:
        open_engines = set(await incidents.open_outages(session))
    if not open_engines:
        return False
    async with tenant_session(tenant_id) as session:
        engines = await agent_engines(session, [agent_id])
    return bool(engines[agent_id] & open_engines)


async def live_answering_agents(session: AsyncSession, *, engine: str | None = None) -> list[UUID]:
    """The tenant's live agents that answer calls, for a platform-wide hold: those that answer
    as themselves and those a live inbound line answers in the voice of. Whether the agent
    holds an engine agent of its own is not asked (D-1019); its lines hold theirs. With
    `engine`, only the agents with calls on that engine (`agent_engines`)."""
    rows = (
        await session.execute(
            text(
                "SELECT a.id FROM agents a WHERE a.status = 'live' "
                "AND a.deleted_at IS NULL AND a.archived_at IS NULL "
                "AND (a.direction IN ('inbound', 'both') OR EXISTS (SELECT 1 FROM inbound_lines l "
                "WHERE l.agent_id = a.id AND l.archived_at IS NULL "
                "AND l.published_at IS NOT NULL)) ORDER BY a.id"
            )
        )
    ).all()
    agents = [UUID(str(r[0])) for r in rows]
    if engine is None:
        return agents
    engines = await agent_engines(session, agents)
    return [a for a in agents if engine in engines[a]]


__all__ = [
    "ClientIncidentKind",
    "Held",
    "Restored",
    "agent_engines",
    "client_incident",
    "fallback_phone",
    "forward_target",
    "healer_holds_line",
    "live_answering_agents",
    "outage_covers",
    "protect_agent",
    "resolve_client_rows",
    "restore_agent",
]
