"""Mistakes on real calls (D-949): the owner's list per agent, and the operator's board.

    GET  /v1/agents/{agent_id}/call-mistakes     what this agent got wrong on real calls
    POST /v1/agents/{agent_id}/call-mistakes/{kind}/undo   put back the script from before
                                                 our fix of that mistake (D-985)
    GET  /v1/ops/call-mistakes                   every kind across every client
    POST /v1/ops/call-mistakes/{kind}/fixed      a note of what was changed; moves no state
    GET  /v1/ops/call-mistakes/fixes             script fixes, one row per agent and kind (D-985)
    GET  /v1/ops/call-mistakes/speech-heals      agents' speech-habit rules (D-1089)

The words a caller said never leave the database here: a mistake is a kind, a count, a time
and a call id (hard rule 6). The reasoning is in `agents/call_mistakes.py`, and the board's
states are worked out in `agents/mistake_board.py`.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Final, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.config import EngineName

from apps.api.agents import call_mistakes, mistake_board, mistake_fixes, mistake_states, speech_heal
from apps.api.agents.models import MistakeFixFoundBy
from apps.api.compliance.audit import write_audit
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import admin_db, db, global_db
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import permission_meta
from apps.api.core.schemas import Strict
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.healer import ledger

router = APIRouter(tags=["agents"])
ops_router = APIRouter(prefix="/v1/ops/call-mistakes", tags=["ops"])

Session = Annotated[AsyncSession, Depends(db)]
GlobalSession = Annotated[AsyncSession, Depends(global_db)]
#: The tenant-directory session: `call_mistake_scan` enters each client in turn.
AdminSession = Annotated[AsyncSession, Depends(admin_db)]
AgentReader = Annotated[Principal, Depends(requires("agents:read"))]
Operator = Annotated[Principal, Depends(requires("ops:manage", realm="admin"))]

FixState = Literal["fixing", "live", "fixed", "rolled_back", "needs_person", "proposed"]
ScriptWriter = Annotated[Principal, Depends(requires("org:manage"))]

#: How far back the operator's list of script fixes looks, and how many it shows.
FLEET_FIXES_DAYS: Final = call_mistakes.WINDOW_DAYS
FLEET_FIXES_MAX: Final = 200


class FixHolderOut(Strict):
    """Where a fix's draft waits: an Inbound line or a campaign, by id and name."""

    kind: Literal["inbound_line", "campaign"]
    id: UUID
    name: str


class AgentMistakeOut(Strict):
    kind: str
    label: str
    #: What a good telecaller does instead, in one line.
    instead: str
    calls: int
    calls_since_fix: int
    #: The last call that showed it; null when none did (`found_in_script`).
    last_seen_at: datetime | None
    last_call_id: UUID | None
    #: When the fix the state is about was made: the agent's script fix going live (D-985) or
    #: the rule written into its call rules (D-1089); null where its calls alone decide.
    fixed_at: datetime | None
    #: Read from its calls where the healer has no fix of it: `fixing` (its calls still show
    #: it), `fixed` (enough calls since did not; `clean_calls`), `back` (seen after that),
    #: `earlier` (only calls from before the engine in use showed it). Else its fix's (D-985,
    #: D-1005): `script_fixing` (being written or waiting), `script_fixed` (in the script and on
    #: its calls), `script_proposed` (a draft from before that still waits on `fix_holder`),
    #: `no_job` (the call was on no Inbound line or campaign, so there is no script to fix),
    #: `with_team` (handed to our team, whose item is open). A fix the healer put live in the
    #: agent's own script before D-1005: `script_live`, `script_rolled_back`, `script_undone`.
    #: A speech habit no script fix holds is fixed in the agent's own call rules (D-1089):
    #: `agent_pending` (not on enough calls yet), `agent_fixing` (the next hourly run writes
    #: it), `agent_watching` (in since `fixed_at`, the next calls watched), `agent_fixed`
    #: (held; `clean_calls` since), `agent_rolled_back` (did not hold, so it was taken out
    #: and our team has it).
    state: call_mistakes.AgentState
    #: Checked calls since the fix went in, or since it was last seen, that did not show it.
    clean_calls: int
    #: The owner may undo the script fix: it is live or held and the script is still it.
    can_undo: bool
    #: No call showed it: the script check found its cause in the live script and it was
    #: fixed before any call (D-989).
    found_in_script: bool
    #: The Inbound line or campaign the fix's draft was written on (D-1005).
    fix_holder: FixHolderOut | None
    #: That draft still waits there for the owner to keep or discard.
    fix_waiting: bool


class AgentMistakesOut(Strict):
    items: list[AgentMistakeOut]
    window_days: int
    #: How many of the owner's own (a fix in their script) the list shows before "Show all"
    #: (`call_mistakes_shown`); how the agent speaks is one line for the rest.
    shown: int


class MistakeExampleOut(Strict):
    """A call that showed the mistake, to open as its client."""

    call_id: UUID
    client_slug: str
    started_at: datetime
    #: The line of the transcript it showed on, from 0; null for an earlier call.
    turn_idx: int | None


class PlatformMistakeOut(Strict):
    kind: str
    label: str
    #: What a good telecaller does instead, in one line.
    instead: str
    #: Worked out from the calls on the engine in use, never from a note:
    #: `reaching` (callers hear it), `back` (the same, after it was gone), `stopped` (the call
    #: loop stops it before it is spoken), `quiet` (enough calls since did not show it),
    #: `no_calls` (seen before; too few calls on this engine to judge), `never_seen`.
    state: mistake_board.BoardState
    #: Calls on the engine in use that showed it, per 100 checked calls, and the clients.
    calls: int
    per_100_calls: float | None
    accounts: int
    #: Times the call loop stopped it before the caller heard it.
    stopped: int
    #: Checked calls since it was last heard.
    clean_calls: int
    last_seen_at: datetime | None
    example: MistakeExampleOut | None
    #: Calls of another engine, or older than the window, that showed it: history.
    earlier_calls: int
    earlier_example: MistakeExampleOut | None
    #: Who fixes it: `script` (Pip rewrites the line that causes it), `agent` (the healer writes a
    #: rule into the agent's call rules) or `platform` (our own rules).
    fixed_in: mistake_board.FixedIn
    drafts: int
    drafts_waiting: int
    agent_rules: int
    agent_rules_out: int
    #: When its open healer item was opened; null with none open.
    item_opened_at: datetime | None
    #: Where in the platform prompt its rule is; empty where no rule is known yet.
    rule: str
    #: The last change an operator noted. It decides nothing.
    note: str | None
    noted_at: datetime | None
    noted_by: str | None


class PlatformMistakesOut(Strict):
    items: list[PlatformMistakeOut]
    window_days: int
    #: The engine in use, whose calls are the ones judged.
    engine: EngineName
    engine_label: str
    #: Its checked calls in the window, and the first of them.
    checked_calls: int
    first_call_at: datetime | None
    #: The last checked call on any engine.
    last_call_at: datetime | None
    #: Checked calls without a mistake before it counts as gone (`call_mistake_enough_calls`).
    enough_calls: int


class MistakeFixIn(Strict):
    note: str = Field(min_length=1, max_length=call_mistakes.NOTE_MAX_CHARS)


class MistakeFixOut(Strict):
    kind: str
    fixed_at: datetime


@router.get(
    "/v1/agents/{agent_id}/call-mistakes",
    response_model=AgentMistakesOut,
    openapi_extra=permission_meta("agents:read"),
    summary="What this agent got wrong on real calls, and whether it is fixed",
)
async def list_agent_mistakes(agent_id: UUID, session: Session, _: AgentReader) -> AgentMistakesOut:
    exists = (
        await session.execute(
            text("SELECT 1 FROM agents WHERE id = :a AND deleted_at IS NULL"), {"a": agent_id}
        )
    ).first()
    if exists is None:
        raise ProblemError.not_found("Agent")
    found = await call_mistakes.agent_mistakes(session, agent_id)
    return AgentMistakesOut(
        items=[
            AgentMistakeOut(
                kind=m.kind,
                label=m.label,
                instead=m.instead,
                calls=m.calls,
                calls_since_fix=m.calls_since_fix,
                last_seen_at=m.last_seen_at,
                last_call_id=m.last_call_id,
                fixed_at=m.fixed_at,
                state=m.state,
                clean_calls=m.clean_calls,
                can_undo=m.can_undo,
                found_in_script=m.found_in_script,
                fix_holder=None
                if m.fix_holder is None
                else FixHolderOut(
                    kind=m.fix_holder.kind, id=m.fix_holder.id, name=m.fix_holder_name or ""
                ),
                fix_waiting=m.fix_waiting,
            )
            for m in found
        ],
        window_days=call_mistakes.WINDOW_DAYS,
        shown=get_settings().call_mistakes_shown,
    )


class MistakeUndoOut(Strict):
    kind: str
    #: The new version, a copy of the script from before the fix, now live.
    version: int


@router.post(
    "/v1/agents/{agent_id}/call-mistakes/{kind}/undo",
    response_model=MistakeUndoOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Put back the script from before our fix of this mistake",
)
async def undo_mistake_fix(
    agent_id: UUID, kind: str, session: Session, request: Request, principal: ScriptWriter
) -> MistakeUndoOut:
    """The owner's Undo (D-985): the script from before the fix becomes a new live version
    (`prompts.rollback_prompt`, copy-forward) and the healer does not make that fix again.
    Refused once the script changed after the fix, which putting back would throw away.
    Audited with version numbers only, in this request's transaction."""
    assert principal.tenant_id is not None
    tenant_id = principal.tenant_id
    fix, version = await mistake_fixes.undo_by_owner(
        session,
        tenant_id=tenant_id,
        agent_id=agent_id,
        kind=kind,
        by=principal.client_user_id,
    )
    await ledger.record(
        session,
        playbook=mistake_fixes.PLAYBOOK,
        step="undo",
        outcome="ok",
        incident_id=fix.incident_id,
        tenant_id=tenant_id,
        agent_id=agent_id,
        detail=f"owner put back version {fix.version_before} as version {version}",
        actor_type="admin" if principal.is_admin else "user",
        actor_id=principal.user_id,
    )
    await write_audit(
        session,
        action="agent.mistake_fix_undone",
        actor=principal,
        tenant_id=tenant_id,
        object_type="agent",
        object_id=str(agent_id),
        ip=client_request_ip(request),
        summary={
            "kind": kind,
            "from_version": fix.version_after,
            "to_version": fix.version_before,
            "version": version,
        },
    )
    return MistakeUndoOut(kind=kind, version=version)


class FleetFixOut(Strict):
    id: UUID
    client_slug: str
    agent_id: UUID
    agent_name: str
    kind: str
    label: str
    state: FixState
    #: Why it stopped short of `fixed`: `came_back`, `worse`, `owner`, `no_script_cause`,
    #: `waited_too_long`, `attempts_spent`, `script_changed`, `agent_gone`, `no_job`.
    ended_because: str | None
    attempts: int
    version_before: int | None
    version_after: int | None
    live_at: datetime | None
    settled_at: datetime | None
    created_at: datetime
    #: `call` (a real call showed it) or `script_check` (found in the live script before
    #: any call, D-989).
    found_by: MistakeFixFoundBy
    #: Fixes opened for this agent and kind in the window, this one included, and the first.
    times: int
    first_opened_at: datetime
    #: A call on the engine in use showed the kind on this agent. False is history: nothing
    #: says callers hear it now.
    still_heard: bool
    #: It waits for our team: handed over, with its healer item still open.
    with_team: bool


class FleetFixesOut(Strict):
    items: list[FleetFixOut]
    window_days: int


@ops_router.get(
    "/fixes",
    response_model=FleetFixesOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Every agent's script fixes of mistakes on real calls (D-985)",
)
async def list_fleet_fixes(
    session: AdminSession,
    _: Operator,
    limit: int = Query(100, ge=1, le=FLEET_FIXES_MAX, description="How many to return."),
) -> FleetFixesOut:
    """A read, so no step-up: ids, kinds, versions and times only. One row per agent and kind:
    a fix opened again is the same work, so its newest try speaks for it."""
    found = await mistake_fixes.fleet_fixes(
        session,
        since=datetime.now(UTC) - timedelta(days=FLEET_FIXES_DAYS),
        limit=mistake_board.FIXES_READ,
    )
    tries: dict[tuple[UUID, str], list[mistake_fixes.FleetFix]] = {}
    for fix in found:
        tries.setdefault((fix.agent_id, fix.kind), []).append(fix)
    live = await mistake_board.live_agent_kinds(session)
    return FleetFixesOut(
        items=[
            FleetFixOut(
                id=f.id,
                client_slug=f.client_slug,
                agent_id=f.agent_id,
                agent_name=f.agent_name,
                kind=f.kind,
                label=call_mistakes.LESSONS[f.kind].label
                if f.kind in call_mistakes.LESSONS
                else f.kind,
                state=f.state,
                ended_because=f.ended_because,
                attempts=f.attempts,
                version_before=f.version_before,
                version_after=f.version_after,
                live_at=f.live_at,
                settled_at=f.settled_at,
                created_at=f.created_at,
                found_by=f.found_by,
                times=len(tries[f.agent_id, f.kind]),
                first_opened_at=min(t.created_at for t in tries[f.agent_id, f.kind]),
                still_heard=(f.agent_id, f.kind) in live,
                with_team=f.with_team,
            )
            for f in [group[0] for group in tries.values()][:limit]
        ],
        window_days=FLEET_FIXES_DAYS,
    )


class FleetSpeechHealOut(Strict):
    """One agent's speech-habit block (D-1089): kinds, state and counts, never its words."""

    id: UUID
    client_slug: str
    agent_id: UUID
    agent_name: str
    kinds: list[str]
    #: The owner's words for each kind, in `kinds` order.
    labels: list[str]
    #: `watching`, `fixed` or `rolled_back`.
    state: speech_heal.HealState
    #: Why it was put back: `came_back` (a habit did not fall) or `worse` (other mistakes rose).
    ended_because: speech_heal.HealEnding | None
    block_chars: int
    #: Calls the verdict was read on; while it is still watched, the calls so far.
    calls_watched: int
    #: Calls the verdict needs (`speech_heal_watch_calls`).
    calls_needed: int
    applied_at: datetime
    settled_at: datetime | None


class FleetSpeechHealsOut(Strict):
    items: list[FleetSpeechHealOut]
    window_days: int


async def _calls_so_far(
    session: AsyncSession, watched: list[speech_heal.FleetHeal]
) -> dict[UUID, int]:
    """The agent's checked calls since each watched rule went in: at most one rule is watched
    per agent, so this is one short read per agent being watched."""
    if not watched:
        return {}
    tenants = {
        str(slug): tenant_id
        for tenant_id, slug in await session.execute(
            text("SELECT id, slug FROM organizations WHERE slug = ANY(:s)"),
            {"s": [h.client_slug for h in watched]},
        )
    }
    out: dict[UUID, int] = {}
    for heal in watched:
        async with tenant_session(tenants[heal.client_slug]) as own:
            calls = await mistake_states.agent_calls(own, heal.agent_id, since=heal.applied_at)
        out[heal.id] = calls.total
    return out


@ops_router.get(
    "/speech-heals",
    response_model=FleetSpeechHealsOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Every agent's speech-habit fixes in its call rules (D-1089)",
)
async def list_fleet_speech_heals(
    session: AdminSession,
    _: Operator,
    limit: int = Query(100, ge=1, le=FLEET_FIXES_MAX, description="How many to return."),
) -> FleetSpeechHealsOut:
    """A read, so no step-up: kinds, states and counts, never the block's words."""
    found = await speech_heal.fleet_heals(
        session, since=datetime.now(UTC) - timedelta(days=FLEET_FIXES_DAYS), limit=limit
    )
    so_far = await _calls_so_far(session, [h for h in found if h.state == "watching"])
    return FleetSpeechHealsOut(
        items=[
            FleetSpeechHealOut(
                id=h.id,
                client_slug=h.client_slug,
                agent_id=h.agent_id,
                agent_name=h.agent_name,
                kinds=list(h.kinds),
                labels=[
                    call_mistakes.LESSONS[k].label if k in call_mistakes.LESSONS else k
                    for k in h.kinds
                ],
                state=h.state,
                ended_because=h.ended_because,
                block_chars=h.block_chars,
                calls_watched=so_far.get(h.id, h.calls_watched),
                calls_needed=get_settings().speech_heal_watch_calls,
                applied_at=h.applied_at,
                settled_at=h.settled_at,
            )
            for h in found
        ],
        window_days=FLEET_FIXES_DAYS,
    )


def _board_row_out(row: mistake_board.BoardRow, checked_calls: int) -> PlatformMistakeOut:
    lesson = call_mistakes.LESSONS[row.kind]
    newest = row.examples[0] if row.examples else None
    return PlatformMistakeOut(
        kind=row.kind,
        label=lesson.label,
        instead=lesson.instead,
        state=row.state,
        calls=row.calls,
        per_100_calls=round(100 * row.calls / checked_calls, 1) if checked_calls else None,
        accounts=row.accounts,
        stopped=row.stopped,
        clean_calls=row.clean_calls,
        last_seen_at=row.last_seen_at,
        example=None
        if newest is None
        else MistakeExampleOut(
            call_id=newest.call_id,
            client_slug=newest.client_slug,
            started_at=newest.started_at,
            turn_idx=newest.turn_idx,
        ),
        earlier_calls=row.earlier.calls if row.earlier else 0,
        earlier_example=None
        if row.earlier is None
        else MistakeExampleOut(
            call_id=row.earlier.call_id,
            client_slug=row.earlier.client_slug,
            started_at=row.earlier.last_seen_at,
            turn_idx=None,
        ),
        fixed_in=mistake_board.fixed_in(row.kind),
        drafts=row.tried.drafts,
        drafts_waiting=row.tried.drafts_waiting,
        agent_rules=row.tried.agent_rules,
        agent_rules_out=row.tried.agent_rules_out,
        item_opened_at=row.item_opened_at,
        rule=lesson.rule,
        note=row.note,
        noted_at=row.noted_at,
        noted_by=row.noted_by,
    )


@ops_router.get(
    "",
    response_model=PlatformMistakesOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Mistakes agents made on real calls, across every client (D-949)",
)
async def list_platform_mistakes(session: AdminSession, _: Operator) -> PlatformMistakesOut:
    """A read, so no step-up: it writes nothing and shows counts, never words."""
    # Local: the engine switch reads the agents' modules, a cycle at import.
    from apps.api.ops.engine_switch import ENGINE_LABELS

    board = await mistake_board.read_board(session)
    settings = get_settings()
    return PlatformMistakesOut(
        items=[_board_row_out(row, board.checked_calls) for row in board.rows],
        window_days=call_mistakes.WINDOW_DAYS,
        engine=settings.engine,
        engine_label=ENGINE_LABELS.get(settings.engine, settings.engine),
        checked_calls=board.checked_calls,
        first_call_at=board.first_call_at,
        last_call_at=board.last_call_at,
        enough_calls=settings.call_mistake_enough_calls,
    )


@ops_router.post(
    "/{kind}/fixed",
    response_model=MistakeFixOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Note what was changed for a mistake; calls alone decide its state",
)
async def mark_mistake_fixed(
    kind: str,
    payload: MistakeFixIn,
    session: GlobalSession,
    request: Request,
    principal: Operator,
) -> MistakeFixOut:
    """No step-up: it changes no client's agent, no money and no state. Audited."""
    assert principal.user_id is not None
    fixed_at = await call_mistakes.note_change(
        session, kind=kind, note=payload.note, admin_id=principal.user_id
    )
    await write_audit(
        session,
        action="ops.call_mistake_fixed",
        actor=principal,
        object_type="call_mistake_kind",
        object_id=kind,
        ip=client_request_ip(request),
        summary={"kind": kind},
    )
    return MistakeFixOut(kind=kind, fixed_at=fixed_at)


__all__ = ["ops_router", "router"]
