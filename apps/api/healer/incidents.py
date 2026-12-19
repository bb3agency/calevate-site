"""`heal_incidents`: one row per problem the healer is working on, opened once per key.

`uq_heal_incidents_open_key` is a partial unique index on `dedupe_key WHERE resolved_at IS
NULL`, so `open_incident` is the alert-episode pattern (`core/alert_records.py`): an
INSERT that either opens the incident or finds the open one, and `xmax = 0` says which.
Every state change is a compare-and-swap on the state it read.

An open incident is one of three things (D-1135): the healer is working on it, it waits for
something outside the healer (`waiting_for`, `wait_for`), or it is a person's (`escalated`).
One whose cause can no longer happen is closed with its reason (`close`), never as repaired.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.config import SELECTABLE_ENGINES

from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.healer import ledger

Scope = Literal["agent", "tenant", "platform"]
State = Literal["open", "mitigated", "escalated", "resolved"]
Component = Literal["calls", "dashboard", "numbers", "assistant"]
WaitingFor = Literal[
    "agent_not_live", "engine_keys", "owner_draft", "client_allowance", "carrier_keys"
]
ClosedReason = Literal[
    "retired_engine",
    "agent_gone",
    "client_closed",
    "cause_gone",
    "not_in_script",
    "duplicate",
    "by_person",
]

#: What an incident waits for, for the ledger and the overdue email.
WAITING_WORDS: Final[dict[str, str]] = {
    "agent_not_live": "the agent to go live on the voice engine in use",
    "engine_keys": "the voice engine's keys to be saved",
    "owner_draft": "the owner to keep or discard a draft script",
    "client_allowance": "the client's AI allowance, which is used up",
    "carrier_keys": "the phone carrier's keys to be saved",
}
#: `last_outcome` of an incident closed without a repair: `closed:<closed_reason>`.
CLOSED_PREFIX: Final = "closed:"

_OPEN = text(
    "INSERT INTO heal_incidents (id, dedupe_key, playbook, trigger_code, scope, tenant_id, "
    "agent_id, state, attempts, next_attempt_at, component, public, public_title, opened_at, "
    "last_seen_at, created_at, updated_at) VALUES (:id, :key, :playbook, :code, :scope, :tenant, "
    ":agent, 'open', 0, now(), :component, :public, :title, now(), "
    "COALESCE(CAST(:seen AS timestamptz), now()), now(), now()) "
    # `updated_at` is left alone: it says when the healer last looked, which is what tells a
    # waiting incident that its agent changed since (`workers/healer._wake_changed`).
    "ON CONFLICT (dedupe_key) WHERE resolved_at IS NULL DO UPDATE SET "
    "seen_count = heal_incidents.seen_count + CASE WHEN CAST(:seen AS timestamptz) > "
    "COALESCE(heal_incidents.last_seen_at, heal_incidents.opened_at) THEN 1 ELSE 0 END, "
    "last_seen_at = GREATEST(heal_incidents.last_seen_at, CAST(:seen AS timestamptz)) "
    "RETURNING id, (xmax = 0) AS opened"
)

_COLUMNS = (
    "id, dedupe_key, playbook, trigger_code, scope, tenant_id, agent_id, state, attempts, "
    "next_attempt_at, component, public, public_title, last_outcome, opened_at, "
    "mitigated_at, escalated_at, resolved_at, summary, waiting_for, closed_reason, seen_count, "
    "last_seen_at"
)


@dataclass(frozen=True, slots=True)
class Incident:
    id: UUID
    dedupe_key: str
    playbook: str
    trigger_code: str
    scope: str
    tenant_id: UUID | None
    agent_id: UUID | None
    state: str
    attempts: int
    next_attempt_at: datetime | None
    component: str | None
    public: bool
    public_title: str | None
    last_outcome: str | None
    opened_at: datetime
    mitigated_at: datetime | None
    escalated_at: datetime | None
    resolved_at: datetime | None
    #: The draft post-incident summary (D-987), once the incident is resolved.
    summary: str | None = None
    #: What it waits for, or None while the healer works on it or a person must.
    waiting_for: str | None = None
    #: Why it closed without a repair.
    closed_reason: str | None = None
    seen_count: int = 1
    last_seen_at: datetime | None = None


def _incident(row: Any) -> Incident:
    return Incident(
        id=row[0],
        dedupe_key=str(row[1]),
        playbook=str(row[2]),
        trigger_code=str(row[3]),
        scope=str(row[4]),
        tenant_id=row[5],
        agent_id=row[6],
        state=str(row[7]),
        attempts=int(row[8]),
        next_attempt_at=row[9],
        component=row[10],
        public=bool(row[11]),
        public_title=row[12],
        last_outcome=row[13],
        opened_at=row[14],
        mitigated_at=row[15],
        escalated_at=row[16],
        resolved_at=row[17],
        summary=row[18],
        waiting_for=row[19],
        closed_reason=row[20],
        seen_count=int(row[21]),
        last_seen_at=row[22],
    )


def dedupe_key(playbook: str, *parts: object) -> str:
    """`playbook:part:part`. Parts are ids and codes, never personal data."""
    return ":".join([playbook, *(str(p) for p in parts if p is not None)])


async def open_incident(
    session: AsyncSession,
    *,
    key: str,
    playbook: str,
    trigger_code: str,
    scope: Scope,
    tenant_id: UUID | None = None,
    agent_id: UUID | None = None,
    component: Component | None = None,
    public_title: str | None = None,
    seen_at: datetime | None = None,
) -> tuple[UUID, bool]:
    """The open incident for `key`, and whether this call opened it. `seen_at` is when the
    problem showed: later than the open incident's last, it counts there as a repeat. A caller
    that only knows the problem is still there passes none, and nothing is counted."""
    row = (
        await session.execute(
            _OPEN,
            {
                "id": uuid7(),
                "key": key,
                "playbook": playbook,
                "code": trigger_code,
                "scope": scope,
                "tenant": tenant_id,
                "agent": agent_id,
                "component": component,
                "public": public_title is not None,
                "title": public_title,
                "seen": seen_at,
            },
        )
    ).one()
    return row[0], bool(row[1])


async def read_incident(session: AsyncSession, incident_id: UUID) -> Incident | None:
    row = (
        await session.execute(
            text(f"SELECT {_COLUMNS} FROM heal_incidents WHERE id = :id"), {"id": incident_id}
        )
    ).first()
    return _incident(row) if row else None


async def read_incidents(session: AsyncSession, ids: Sequence[UUID]) -> list[Incident]:
    rows = (
        await session.execute(
            text(f"SELECT {_COLUMNS} FROM heal_incidents WHERE id = ANY(CAST(:ids AS uuid[]))"),
            {"ids": [str(i) for i in ids]},
        )
    ).all()
    return [_incident(r) for r in rows]


async def open_for(session: AsyncSession, key: str) -> Incident | None:
    row = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM heal_incidents "
                "WHERE dedupe_key = :k AND resolved_at IS NULL"
            ),
            {"k": key},
        )
    ).first()
    return _incident(row) if row else None


#: How long a claimed incident is leased to the tick that claimed it. A tick that dies
#: mid-step leaves the incident due again after this, never stuck.
CLAIM_LEASE_S = 300


async def claim_due(session: AsyncSession, *, limit: int) -> list[Incident]:
    """Unresolved incidents whose next step is due, oldest first, leased for
    `CLAIM_LEASE_S` in one statement so two workers cannot advance the same one. The step
    then runs on its own sessions; `advance` CASes on state and attempts, not on the lease."""
    rows = (
        await session.execute(
            text(
                "UPDATE heal_incidents SET next_attempt_at = now() + make_interval(secs => "
                ":lease) WHERE id IN (SELECT id FROM heal_incidents WHERE resolved_at IS NULL "
                "AND (next_attempt_at IS NULL OR next_attempt_at <= now()) "
                "ORDER BY next_attempt_at NULLS FIRST, opened_at LIMIT :limit "
                f"FOR UPDATE SKIP LOCKED) RETURNING {_COLUMNS}"
            ),
            {"limit": limit, "lease": CLAIM_LEASE_S},
        )
    ).all()
    return [_incident(r) for r in rows]


async def advance(
    session: AsyncSession,
    incident: Incident,
    *,
    state: State,
    next_in_s: int | None,
    outcome: str | None = None,
    attempted: bool = False,
    waiting_for: str | None = None,
) -> bool:
    """Move an incident on, as a CAS on the state and attempt count it was read with. A step
    that moves it ends its wait unless it names one."""
    result = await session.execute(
        text(
            "UPDATE heal_incidents SET state = CAST(:state AS text), "
            "last_outcome = COALESCE(CAST(:outcome AS text), last_outcome), "
            "attempts = attempts + :inc, waiting_for = CAST(:waiting AS text), "
            "next_attempt_at = CASE WHEN CAST(:next_s AS integer) IS NULL THEN NULL "
            "ELSE now() + make_interval(secs => CAST(:next_s AS integer)) END, "
            "mitigated_at = CASE WHEN CAST(:state AS text) = 'mitigated' "
            "AND mitigated_at IS NULL THEN now() ELSE mitigated_at END, "
            "escalated_at = CASE WHEN CAST(:state AS text) = 'escalated' "
            "AND escalated_at IS NULL THEN now() ELSE escalated_at END, "
            "resolved_at = CASE WHEN CAST(:state AS text) = 'resolved' THEN now() ELSE NULL END, "
            "updated_at = now() WHERE id = :id AND state = :was AND attempts = :attempts "
            "AND resolved_at IS NULL"
        ),
        {
            "id": incident.id,
            "state": state,
            "outcome": outcome,
            "inc": 1 if attempted else 0,
            "next_s": next_in_s,
            "was": incident.state,
            "attempts": incident.attempts,
            "waiting": waiting_for,
        },
    )
    return bool(getattr(result, "rowcount", 0))


async def wait_for(
    session: AsyncSession,
    incident_id: UUID,
    *,
    waiting_for: WaitingFor,
    outcome: str | None = None,
    state: Literal["open", "mitigated", "escalated"] | None = None,
    next_in_s: int | None = None,
) -> bool:
    """Park an open incident on something outside the healer. Its next look is `next_in_s`, or
    `healer_waiting_recheck_minutes`, away, sooner when what it waits for changes
    (`workers/healer._wake_changed`). Its state and last outcome stay unless given, because a
    playbook resumes from them; `escalated` is a wait only a person can end. One ledger row
    when the wait starts, none for later looks. False when the incident is closed."""
    row = (
        await session.execute(
            text(
                "WITH was AS (SELECT id, waiting_for, attempts FROM heal_incidents WHERE id = :id "
                "AND resolved_at IS NULL FOR UPDATE) UPDATE heal_incidents i SET "
                "waiting_for = :waiting, state = COALESCE(CAST(:state AS text), i.state), "
                "mitigated_at = CASE WHEN CAST(:state AS text) = 'mitigated' "
                "THEN COALESCE(i.mitigated_at, now()) ELSE i.mitigated_at END, "
                "escalated_at = CASE WHEN CAST(:state AS text) = 'escalated' "
                "THEN COALESCE(i.escalated_at, now()) ELSE i.escalated_at END, "
                "last_outcome = COALESCE(CAST(:outcome AS text), i.last_outcome), "
                "next_attempt_at = now() + make_interval(secs => :next_s), updated_at = now() "
                "FROM was WHERE i.id = was.id RETURNING was.waiting_for, i.playbook, i.tenant_id, "
                "i.agent_id, i.trigger_code, i.attempts"
            ),
            {
                "id": incident_id,
                "waiting": waiting_for,
                "state": state,
                "outcome": outcome,
                "next_s": get_settings().healer_waiting_recheck_minutes * 60
                if next_in_s is None
                else next_in_s,
            },
        )
    ).first()
    if row is None:
        return False
    if row[0] != waiting_for:
        await ledger.record(
            session,
            playbook=str(row[1]),
            step="act",
            outcome="skipped",
            incident_id=incident_id,
            tenant_id=row[2],
            agent_id=row[3],
            alarm_code=str(row[4]),
            attempt=int(row[5]),
            detail=f"waiting for {WAITING_WORDS[waiting_for]}",
        )
    return True


async def close(
    session: AsyncSession,
    incident_id: UUID,
    *,
    reason: ClosedReason,
    why: str,
    outcome: str | None = None,
) -> bool:
    """Close an incident that needs no repair any more, with its reason and a plain sentence
    in the ledger. False when it was already closed."""
    row = (
        await session.execute(
            text(
                "UPDATE heal_incidents SET state = 'resolved', resolved_at = now(), "
                "waiting_for = NULL, closed_reason = :reason, last_outcome = :outcome, "
                "next_attempt_at = NULL, updated_at = now() WHERE id = :id "
                "AND resolved_at IS NULL RETURNING playbook, tenant_id, agent_id, trigger_code, "
                "attempts"
            ),
            {
                "id": incident_id,
                "reason": reason,
                "outcome": outcome or f"{CLOSED_PREFIX}{reason}",
            },
        )
    ).first()
    if row is None:
        return False
    await ledger.record(
        session,
        playbook=str(row[0]),
        step="decide",
        outcome="ok",
        incident_id=incident_id,
        tenant_id=row[1],
        agent_id=row[2],
        alarm_code=str(row[3]),
        attempt=int(row[4]),
        detail=f"closed, nothing repaired: {why}",
    )
    return True


async def seen_again(
    session: AsyncSession, incident_id: UUID, *, at: datetime, times: int = 1
) -> bool:
    """Count a repeat on the open incident, and have a handed-over one looked at again: the
    new call may be on a script the healer can repair. An occurrence no later than the last
    one counted is a job run twice, not a repeat."""
    result = await session.execute(
        text(
            "UPDATE heal_incidents SET seen_count = seen_count + :n, last_seen_at = :at, "
            "next_attempt_at = CASE WHEN state = 'escalated' THEN now() ELSE next_attempt_at END "
            "WHERE id = :id AND resolved_at IS NULL AND :at > COALESCE(last_seen_at, opened_at)"
        ),
        {"id": incident_id, "at": at, "n": times},
    )
    return bool(getattr(result, "rowcount", 0))


async def set_public(
    session: AsyncSession, incident_id: UUID, *, title: str | None, component: Component | None
) -> bool:
    """Show an incident on the status page under `title`, or take it off (`title=None`)."""
    result = await session.execute(
        text(
            "UPDATE heal_incidents SET public = CAST(:title AS text) IS NOT NULL, "
            "public_title = CAST(:title AS text), component = COALESCE(:component, component), "
            "updated_at = now() WHERE id = :id"
        ),
        {"id": incident_id, "title": title, "component": component},
    )
    return bool(getattr(result, "rowcount", 0))


async def list_incidents(
    session: AsyncSession, *, days: int, limit: int, open_only: bool = False
) -> list[Incident]:
    rows = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM heal_incidents WHERE (opened_at >= now() - "
                "make_interval(days => :days) OR resolved_at IS NULL) "
                "AND (NOT :open_only OR resolved_at IS NULL) "
                "ORDER BY (resolved_at IS NULL) DESC, opened_at DESC LIMIT :limit"
            ),
            {"days": days, "limit": limit, "open_only": open_only},
        )
    ).all()
    return [_incident(r) for r in rows]


def short_ref(incident_id: UUID) -> str:
    """The last eight hex digits: what a person reads and types for an incident. The tail
    of a uuid7 is random, whereas its head is the opening millisecond and repeats for
    incidents opened together."""
    return incident_id.hex[-8:]


async def find(session: AsyncSession, ref: str) -> Incident | None:
    """The incident a full id or a `short_ref` names, or None (also when a short ref is
    ambiguous)."""
    cleaned = ref.strip().lower()
    try:
        return await read_incident(session, UUID(cleaned))
    except ValueError:
        pass
    if len(cleaned) != 8 or any(c not in "0123456789abcdef" for c in cleaned):
        return None
    rows = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM heal_incidents "
                "WHERE right(replace(CAST(id AS text), '-', ''), 8) = :ref LIMIT 2"
            ),
            {"ref": cleaned},
        )
    ).all()
    return _incident(rows[0]) if len(rows) == 1 else None


async def retry_now(session: AsyncSession, incident_id: UUID) -> bool:
    """Make an unresolved incident due on the healer's next tick."""
    result = await session.execute(
        text(
            "UPDATE heal_incidents SET next_attempt_at = now(), updated_at = now() "
            "WHERE id = :id AND resolved_at IS NULL"
        ),
        {"id": incident_id},
    )
    return bool(getattr(result, "rowcount", 0))


async def close_by_person(session: AsyncSession, incident_id: UUID) -> bool:
    """Resolve an incident a person handled. Lines it holds are given back first, by the
    caller (`apps/workers/healer.restore_by_person`)."""
    result = await session.execute(
        text(
            "UPDATE heal_incidents SET state = 'resolved', resolved_at = now(), "
            "waiting_for = NULL, closed_reason = 'by_person', "
            "last_outcome = 'restored_by_person', updated_at = now() WHERE id = :id "
            "AND resolved_at IS NULL"
        ),
        {"id": incident_id},
    )
    return bool(getattr(result, "rowcount", 0))


async def resolved_since(session: AsyncSession, key: str, since: datetime) -> bool:
    """Whether an incident under `key` was resolved at or after `since`.

    An alarm episode stays open for an hour of quiet after its last occurrence
    (`core/alerting.ALERT_CLEAR_AFTER_S`), longer than a repair's verify window, so without
    this the episode an incident was just closed for would open it again the next minute."""
    row = (
        await session.execute(
            text(
                "SELECT 1 FROM heal_incidents WHERE dedupe_key = :k AND resolved_at >= :since "
                "LIMIT 1"
            ),
            {"k": key, "since": since},
        )
    ).first()
    return row is not None


#: The voice-engine outage playbook. One incident per engine (D-1097): agents stay on the
#: engine that made them, so an engine still carrying agents can fail while the selected one
#: is healthy, and the other way round.
OUTAGE_PLAYBOOK = "engine_outage"


def outage_key(engine: str) -> str:
    """The dedupe key of `engine`'s outage incident."""
    return dedupe_key(OUTAGE_PLAYBOOK, engine)


async def selected_engine_at(session: AsyncSession, at: datetime) -> str:
    """The engine that was selected at `at`. A switch run is opened in the transaction that
    selects its engine (`ops/engine_switch.open_run`), so the newest run before `at` names it,
    else the oldest run after names the one it switched away from, else none ever ran."""
    row = (
        await session.execute(
            text(
                "SELECT engine FROM ((SELECT to_engine AS engine, 0 AS rank FROM "
                "engine_switch_runs WHERE created_at <= :at ORDER BY created_at DESC LIMIT 1) "
                "UNION ALL (SELECT from_engine, 1 FROM engine_switch_runs WHERE created_at > :at "
                "ORDER BY created_at LIMIT 1)) runs ORDER BY rank LIMIT 1"
            ),
            {"at": at},
        )
    ).first()
    return str(row[0]) if row else get_settings().engine


async def outage_engine(session: AsyncSession, incident: Incident) -> str:
    """The engine an outage incident is about. One opened before outages were kept per engine
    names none in its key (`engine_outage:platform`): it watched the engine selected then."""
    named = incident.dedupe_key.removeprefix(f"{OUTAGE_PLAYBOOK}:")
    if named in SELECTABLE_ENGINES:
        return named
    return await selected_engine_at(session, incident.opened_at)


async def open_outages(session: AsyncSession) -> dict[str, Incident]:
    """Every open outage incident, by the engine it is about."""
    rows = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM heal_incidents WHERE playbook = :p "
                "AND resolved_at IS NULL ORDER BY opened_at"
            ),
            {"p": OUTAGE_PLAYBOOK},
        )
    ).all()
    found: dict[str, Incident] = {}
    for row in rows:
        incident = _incident(row)
        found.setdefault(await outage_engine(session, incident), incident)
    return found


__all__ = [
    "CLAIM_LEASE_S",
    "CLOSED_PREFIX",
    "OUTAGE_PLAYBOOK",
    "WAITING_WORDS",
    "ClosedReason",
    "Component",
    "Incident",
    "Scope",
    "State",
    "WaitingFor",
    "advance",
    "claim_due",
    "close",
    "close_by_person",
    "dedupe_key",
    "find",
    "list_incidents",
    "open_for",
    "open_incident",
    "open_outages",
    "outage_engine",
    "outage_key",
    "read_incident",
    "read_incidents",
    "resolved_since",
    "retry_now",
    "seen_again",
    "selected_engine_at",
    "set_public",
    "short_ref",
    "wait_for",
]
