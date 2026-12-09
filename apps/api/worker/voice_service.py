"""What our own call loop asks the API, and what it decides (D-1097).

The loop knows audio. Whose call it is, who may take it, what the agent says and what becomes
of the report are decided here, from our own rows:

* `open_session`: the audio of a call has arrived. The address it came to carries a claim we
  signed, so the call is known before anything the loop says is believed. A call we placed has
  its row already; a call that came in is found by the number it rang.
* `record_report`: the loop's one account of the call. Repeats change nothing.
* `hand_over`: put the caller through to whoever is on duty this minute.

A refusal is an answer, never an error: the loop hangs up on it, and the reason is a word of
ours that says nothing about the caller. Hard rule 6: ids and reason words in the logs.
"""

from __future__ import annotations

import asyncio
import hmac
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Final, Literal
from uuid import UUID

from calevate_shared.engine import (
    CALLER_HIDDEN_VARIABLE,
    EARLIER_CALLS_VARIABLE,
    CallContext,
    HandoffSpec,
)
from calevate_shared.engine_scope import engine_of_handle
from calevate_shared.events import CallStatus
from calevate_shared.extraction import ascii_digits
from calevate_shared.voice_session import (
    CallReport,
    CameBack,
    EndReason,
    OpenSession,
    RefusedSession,
    VoiceSession,
)
from pydantic import SecretStr
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.engine_moves import kept_ref
from apps.api.agents.handoff import (
    HANDOFF_CAME_BACK_SAY,
    HANDOFF_DEGRADED_SAY,
    handoff_spec,
    on_duty,
)
from apps.api.agents.models import number_on_hold_sql
from apps.api.agents.service import (
    CREDIT_STOP_MESSAGE,
    INBOUND_SILENCE_TRUTHFUL_ANSWER,
    credit_stop_prompt,
)
from apps.api.compliance.service import credits_exhausted
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.crm.caller_lookup import caller_variables
from apps.api.db.base import uuid7
from apps.api.db.session import dialled_number_session, tenant_session
from apps.api.engine import voice_records as records
from apps.api.engine.carriers import Carrier, carrier, plus
from apps.api.engine.own_stack import call_variables
from apps.api.engine.vendor_http import REQUEST_TIMEOUT_S
from apps.api.engine.voice_parts import (
    earlier_report,
    earlier_turns,
    on_the_calls_clock,
    one_report,
)
from apps.api.engine.voice_records import CallFacts, CallRow, HeldAgent
from apps.api.engine.voice_sessions import SessionCall, build_session
from apps.api.forwarding.testing import queue_early_hang_up, record_lookup_arrival
from apps.api.reliability.call_claims import CallClaim, read_claim
from apps.api.reliability.service import enqueue_outbox

log = get_logger(__name__)

#: The job that turns a finished call into a lead, whichever engine ran it.
INGEST_JOB: Final = "ingest_engine_event"

#: A caller is listening to nothing while this runs, so it answers or fails.
OPEN_BUDGET_S: Final = 2.5
#: The caller lookup alone: without it the agent still answers, only not by name.
LOOKUP_BUDGET_S: Final = 0.4
#: The recording link outlives the longest call and the loop's retries after it.
RECORDING_LINK_S: Final = 4 * 3600
#: How long the report of a caller's first time on the line is waited for when they come back,
#: so the agent knows what was said. The loop asks again for longer than this (`api_client.open`).
PART_REPORT_WAIT_S: Final = 3.0
#: What a caller who comes back is given at the least, however little of the call's own limit is
#: left: enough to be told nobody is free and to agree a call-back.
CAME_BACK_AT_LEAST_S: Final = 45
#: An answered call at least this long has something on its recording.
RECORDING_EXPECTED_S: Final = 10

Refusal = Literal[
    "claim_not_ours",
    "claim_expired",
    "call_unknown",
    "call_over",
    "number_unknown",
    "platform_line",
    "number_held",
    "no_agent",
    "agent_off",
    "agent_unsafe",
    "agent_elsewhere",
    "account_closed",
    "not_published",
    "not_set_up",
]
#: Refusals that mean something of ours is wrong, with what to do about it.
_ALARMED: Final[dict[Refusal, str]] = {
    "claim_not_ours": "a call's audio arrived with an address we did not write. If nobody is "
    "probing the call service, ENGINE_INTAKE_KEK differs between voice-runtime and the api",
    "number_unknown": "a number reached our call service that no account holds. Point it away "
    "or release it with the phone company",
    "no_agent": "a number that reaches our call service has no live agent or inbound line",
    "agent_elsewhere": "a number rings our call service while its agent still lives on another "
    "engine. Move the agent, or point the number back",
    "not_published": "a live agent has no record on our call service. Publish it again",
    "not_set_up": "our call service answered a call without the keys or the voice it needs. "
    "Check the speech and model keys in the ops console",
}


def verify_loop(header: str | None) -> bool:
    """THE credential of this surface (`scripts/check_public_routes`): the one standing secret
    our loop holds, compared in constant time. Nothing is accepted while none is set."""
    expected = (get_settings().voice_worker_api_token or "").strip()
    presented = (header or "").removeprefix("Bearer ").strip()
    matched = hmac.compare_digest(presented.encode(), (expected or "unset").encode())
    return bool(expected) and matched


class NotYetError(Exception):
    """The call so far is still on its way from the loop the caller was on: ask again. Expected,
    and nobody's fault, so not an error of ours that wakes anybody."""


class _RefusedError(Exception):
    def __init__(self, reason: Refusal, **ids: str) -> None:
        super().__init__(reason)
        self.reason: Refusal = reason
        self.ids = ids


async def open_session(request: OpenSession) -> VoiceSession | RefusedSession:
    try:
        async with asyncio.timeout(OPEN_BUDGET_S):
            return await _open(request)
    except _RefusedError as refused:
        ids = {"carrier": request.carrier, **refused.ids}
        await _note_refusal(refused)
        log.warning("voice_session_refused", extra={**ids, "reason": refused.reason})
        if (advice := _ALARMED.get(refused.reason)) is not None:
            alert(
                "ROUTE_HANDLER",
                "voice_call_refused",
                detail=f"{refused.reason}: {advice}.",
                episode=f"{refused.reason}:{refused.ids.get('agent_id', '')}",
                **ids,
            )
        return RefusedSession(reason=refused.reason)
    except TimeoutError:
        raise ProblemError(
            kind="transient",
            code="voice_session_slow",
            title="The call could not be prepared in time",
            detail="Our records did not answer in time.",
        ) from None


async def _note_refusal(refused: _RefusedError) -> None:
    """Keep the reason on a call we already hold, so its ending is recorded as the refusal it
    was and not as a loop that never answered. Not for a claim that was not ours: that says
    nothing about the call it named."""
    call_id = refused.ids.get("call_id")
    if call_id is None or refused.reason in ("claim_not_ours", "call_over"):
        return
    async with tenant_session(UUID(refused.ids["tenant_id"])) as session:
        await session.execute(
            text(
                "UPDATE voice_calls SET cause = :reason, updated_at = now() "
                "WHERE id = :id AND opened_at IS NULL AND settled_at IS NULL"
            ),
            {"id": UUID(call_id), "reason": refused.reason},
        )


async def _open(request: OpenSession) -> VoiceSession:
    claim = await _claim(request)
    if claim.engine_call_id is not None:
        try:
            tenant_id, call_id = records.parse_call_ref(claim.engine_call_id)
        except ProblemError:
            raise _RefusedError("call_unknown") from None
        return await _take(tenant_id, call_id, request, claim)
    held = await records.find_call(request.carrier_call_id)
    if held is None:
        held = await _answer(request, claim)
    return await _take(*held, request, claim)


async def _claim(request: OpenSession) -> CallClaim:
    """What the stream address said, or the phone company's own word where an address carries
    nothing (a stream set up once in its console)."""
    if request.claim:
        claim = read_claim(request.claim, request.signature)
        # A hand-over or forward claim rides an address the phone company fetches to dial the
        # person; it is ours, but it was never written to open a stream, and would open one as
        # the call.
        if (
            claim is None
            or claim.hands_over
            or claim.forwards
            or claim.carrier_call_id not in ("", request.carrier_call_id)
        ):
            raise _RefusedError("claim_not_ours")
        return claim
    stated = await carrier(request.carrier).call(request.carrier_call_id)
    if stated is None or stated.terminal:
        raise _RefusedError("call_unknown")
    return CallClaim(
        written_at=int(datetime.now(UTC).timestamp()),
        engine_call_id=None,
        carrier_call_id=request.carrier_call_id,
        from_number=stated.from_number,
        to_number=stated.to_number,
    )


# --- a call that came in --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Answering:
    """Who answers a number on our own loop, and why they may not."""

    agent_id: UUID | None
    line_id: UUID | None
    #: The engine agent of ours that answers; None when nothing on our loop does.
    ref: str | None
    refusal: Refusal | None


@dataclass(frozen=True, slots=True)
class _Answerer:
    tenant_id: UUID
    agent_id: UUID
    line_id: UUID | None
    ref: str


def _platform_line(e164: str) -> bool:
    """Is `e164` one of the numbers our test calls ring from (the shared trial number, the
    forwarding test's second number)?"""
    settings = get_settings()
    ours = {settings.trial_caller_number, settings.forwarding_test_second_number}
    return ascii_digits(e164) in {ascii_digits(n) for n in ours if n}


async def _answer(request: OpenSession, claim: CallClaim) -> tuple[UUID, UUID]:
    """Record the call against the agent that answers the number it rang."""
    if not claim.fresh():
        raise _RefusedError("claim_expired")
    person, ours = plus(claim.from_number), plus(claim.to_number)
    async with dialled_number_session(ours) as session:
        found = (
            await session.execute(
                text(
                    "SELECT tenant_id, id FROM phone_numbers "
                    "WHERE e164 = :e AND released_at IS NULL"
                ),
                {"e": ours},
            )
        ).first()
    if found is None:
        # Our own shared test numbers belong to no account: a person ringing one back after a
        # test call is expected, and the `number_unknown` advice would have an operator give
        # the number up.
        raise _RefusedError("platform_line" if _platform_line(ours) else "number_unknown")
    tenant_id = UUID(str(found[0]))
    async with tenant_session(tenant_id) as session:
        answerer = await _answerer(session, tenant_id, UUID(str(found[1])))
        agent = await _held_agent(answerer.ref, session)
        no_credit = await credits_exhausted(session, tenant_id=tenant_id)
    call_id = uuid7()
    values = await _caller_values(answerer, person, records.call_ref(tenant_id, call_id))
    hidden = CALLER_HIDDEN_VARIABLE in values
    earlier = values.pop(EARLIER_CALLS_VARIABLE, "")
    facts = CallFacts(
        person=person,
        ours=ours,
        values=call_variables(
            # A hidden caller's number is the business's own, so the agent is not shown it.
            "" if hidden else person,
            CallContext(fields=values, earlier_calls=earlier),
            opening="",
        )
        | ({CALLER_HIDDEN_VARIABLE: "yes"} if hidden else {}),
        no_credit=no_credit,
    )
    async with tenant_session(tenant_id) as session:
        fresh = await records.insert_call(
            session,
            call_id=call_id,
            tenant_id=tenant_id,
            engine_agent_ref=answerer.ref,
            direction="inbound",
            carrier=request.carrier,
            carrier_call_id=request.carrier_call_id,
            status="in_progress",
            time_limit_s=agent.config.max_call_duration_s,
            facts=facts,
        )
        if fresh:
            await record_inbound_call(
                session,
                tenant_id=tenant_id,
                agent_id=answerer.agent_id,
                line_id=answerer.line_id,
                ref=answerer.ref,
                call_id=call_id,
                person=person,
                ours=ours,
                carrier_call_id=request.carrier_call_id,
            )
    if not fresh:
        # The same call opened twice at once: the first one's record is the call.
        held = await records.find_call(request.carrier_call_id)
        if held is None:
            raise _RefusedError("call_unknown")
        return held
    return tenant_id, call_id


async def answering(session: AsyncSession, number_id: UUID) -> Answering:
    """The live line the number is on, else the agent that holds it, with every reason not to
    answer asked in the order an operator would fix them. One account of it for the call being
    answered and for the one our loop never saw (`workers/voice_calls`)."""
    row = (
        await session.execute(
            text(
                f"SELECT {number_on_hold_sql('n')} AS held, o.status AS account, o.deleted_at, "
                "EXISTS (SELECT 1 FROM tenant_erasure_requests e WHERE e.tenant_id = n.tenant_id) "
                "AS erasing, l.id AS line_id, l.engine_agent_ref AS line_ref, "
                "COALESCE(l.agent_id, n.agent_id) AS agent_id, a.status, a.direction, "
                "a.engine_agent_ref AS agent_ref, a.inbound_silence_reason AS silence "
                "FROM phone_numbers n JOIN organizations o ON o.id = n.tenant_id "
                "LEFT JOIN inbound_lines l ON l.id = n.inbound_line_id AND l.archived_at IS NULL "
                "AND l.published_at IS NOT NULL AND l.engine_agent_ref IS NOT NULL "
                "LEFT JOIN agents a ON a.id = COALESCE(l.agent_id, n.agent_id) "
                "AND a.deleted_at IS NULL AND a.archived_at IS NULL WHERE n.id = :id"
            ),
            {"id": number_id},
        )
    ).one()
    held = str(row.line_ref or row.agent_ref or "")
    ours: str | None = held or None
    if held and engine_of_handle(held, selected=get_settings().engine) != records.ENGINE:
        # The agent or line moved to another engine and this number, held by our carrier, did
        # not. What it left here goes on answering it (`agents/engine_moves`).
        ours = await kept_ref(session, engine=records.ENGINE, like=held)
    refusal: Refusal | None = None
    if row.deleted_at is not None or row.account == "churned" or row.erasing:
        refusal = "account_closed"
    elif row.held:
        refusal = "number_held"
    elif (
        row.status is None
        or not held
        or (not row.line_ref and row.direction not in ("inbound", "both"))
    ):
        refusal = "no_agent"
    elif row.status != "live":
        refusal = "agent_off"
    elif row.silence == INBOUND_SILENCE_TRUTHFUL_ANSWER:
        # Proved unable to tell a caller it is an AI: its numbers are unbound, and this is the
        # call that arrived before they were (hard rule 5).
        refusal = "agent_unsafe"
    elif ours is None:
        refusal = "agent_elsewhere"
    return Answering(
        agent_id=UUID(str(row.agent_id)) if row.status is not None else None,
        line_id=row.line_id,
        ref=ours,
        refusal=refusal,
    )


async def _answerer(session: AsyncSession, tenant_id: UUID, number_id: UUID) -> _Answerer:
    found = await answering(session, number_id)
    if found.refusal is not None or found.agent_id is None or found.ref is None:
        raise _RefusedError(
            found.refusal or "no_agent",
            tenant_id=str(tenant_id),
            agent_id=str(found.agent_id or ""),
        )
    return _Answerer(tenant_id, found.agent_id, found.line_id, found.ref)


async def _held_agent(ref: str, session: AsyncSession) -> HeldAgent:
    try:
        return await records.read_agent(ref, session)
    except ProblemError:
        raise _RefusedError("not_published") from None


async def _caller_values(answerer: _Answerer, person: str, call_ref: str) -> dict[str, str]:
    """Who is calling, from the client's own records (`worker/engine_lookups` for the engines
    that ask over HTTP). Never the reason a call is not answered."""
    if not person:
        return {}

    async def look() -> dict[str, str]:
        async with tenant_session(answerer.tenant_id) as session:
            verdict = await record_lookup_arrival(
                session,
                tenant_id=answerer.tenant_id,
                caller_e164=person,
                engine_call_id=call_ref,
            )
            if verdict.test_id is None and not verdict.caller_hidden:
                return await caller_variables(
                    session, agent_id=answerer.agent_id, phone_e164=person, recall=True
                )
        if verdict.test_id is not None:
            await queue_early_hang_up(answerer.tenant_id, verdict.test_id)
            return {}
        return {CALLER_HIDDEN_VARIABLE: "yes"}

    try:
        async with asyncio.timeout(LOOKUP_BUDGET_S):
            return await look()
    except Exception as exc:  # the call goes ahead whatever happened here
        log.warning(
            "voice_caller_lookup_missed",
            extra={"agent_id": str(answerer.agent_id), "error": type(exc).__name__},
        )
        return {}


async def record_inbound_call(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    agent_id: UUID,
    line_id: UUID | None,
    ref: str,
    call_id: UUID,
    person: str,
    ours: str,
    carrier_call_id: str,
) -> None:
    """The client's own row for a call that came in, under the same id as ours: it is on their
    screen while it is live, and the in-call tools have something to act on. The ingest job
    finds it by its engine id."""
    await session.execute(
        text(
            "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, engine_agent_ref, "
            "direction, from_e164, to_e164, inbound_line_id, carrier_call_id, status, started_at, "
            "voice_settings, created_at, updated_at) VALUES (:id, :tid, :aid, :ecid, :ref, "
            "'inbound', :person, :ours, :line, :ccid, 'in_progress', now(), "
            "(SELECT voice_settings FROM agents WHERE id = :aid), now(), now()) "
            "ON CONFLICT DO NOTHING"
        ),
        {
            "id": call_id,
            "tid": tenant_id,
            "aid": agent_id,
            "ecid": records.call_ref(tenant_id, call_id),
            "ref": ref,
            "person": person or None,
            "ours": ours,
            "line": line_id,
            "ccid": carrier_call_id,
        },
    )


# --- giving the session out -----------------------------------------------------------------


async def _take(
    tenant_id: UUID, call_id: UUID, request: OpenSession, claim: CallClaim
) -> VoiceSession:
    """Mark the call answered and build its session. Asked again for the same call it gives the
    same one, because everything that varies is on the row."""
    async with tenant_session(tenant_id) as session:
        row = await records.load_call(session, call_id, lock=True)
        if row is None or row.carrier != request.carrier:
            raise _RefusedError("call_unknown")
        ids = {"tenant_id": str(tenant_id), "call_id": str(call_id)}
        # The phone company's id is ours to believe only from a signed claim: without one the
        # id must be the one it gave us for this dial, or a stranger could name any.
        known = claim.carrier_call_id or row.carrier_call_id
        if known not in (None, request.carrier_call_id) or (
            row.opened_at is not None and row.carrier_call_id != request.carrier_call_id
        ):
            raise _RefusedError("claim_not_ours", **ids)
        if row.over:
            raise _RefusedError("call_over", **ids)
        if row.opened_at is None and not claim.fresh():
            raise _RefusedError("claim_expired", **ids)
        if _came_back(row, claim):
            if row.reported_at is None and not _waited_for_report(claim):
                raise NotYetError
            row = await records.take_back(session, row)
        try:
            agent = await records.read_agent(row.engine_agent_ref, session)
        except ProblemError:
            raise _RefusedError("not_published", **ids) from None
        route = await records.read_route(row.engine_agent_ref, session)
        facts = row.facts()
        taker = (
            await _taker(session, route.agent_id, agent)
            if route is not None and _may_transfer(row, facts)
            else None
        )
        if facts.no_credit:
            agent = _without_credit(agent)
        try:
            built = build_session(
                agent,
                SessionCall(
                    ref=row.ref,
                    direction=row.direction,
                    time_limit_s=_time_left_s(row, facts),
                    values=facts.values,
                    opening=facts.opening,
                    secret=route.secret if route is not None else None,
                    hand_over=taker,
                    recording_url=(
                        await _recording_link(row) if agent.config.call_is_recorded else None
                    ),
                    part=len(facts.parts),
                    came_back=(
                        _so_far(row, facts, recorded=agent.config.call_is_recorded)
                        if facts.parts
                        else None
                    ),
                ),
            )
        except ProblemError:
            raise _RefusedError("not_set_up", **ids) from None
        if not _keys_held(built):
            raise _RefusedError("not_set_up", **ids)
        await _opened(session, row, request.carrier_call_id, built.prompt_sha256)
    log.info("voice_session_opened", extra={**ids, "direction": row.direction})
    if (
        agent.forward is not None
        and row.direction == "inbound"
        and row.opened_at is None
        and not carrier(row.carrier).moves_on_close
    ):
        # Now and not when the agent gets to it: what is broken may be its ears or its voice.
        # Beside the session and not before it, so a slow phone company leaves no silence.
        moving = asyncio.create_task(_forward(row.ref))
        _FORWARDING.add(moving)
        moving.add_done_callback(_FORWARDING.discard)
    return built


def _came_back(row: CallRow, claim: CallClaim) -> bool:
    """Is this stream the caller returning from a transfer nobody picked up? The phone company
    was told where to send them after the transfer began, so the address is newer than it."""
    if row.handed_over_at is None or row.opened_at is None or row.settled_at is not None:
        return False
    if claim.came_back:
        return True
    # A claim's time is in whole seconds. Where one address serves both ends of a transfer the
    # agent has spoken for longer than that before it began.
    slack = 1 if carrier(row.carrier).moves_on_close else 0
    return claim.written_at + slack > row.handed_over_at.timestamp()


def _waited_for_report(claim: CallClaim) -> bool:
    return datetime.now(UTC).timestamp() - claim.written_at >= PART_REPORT_WAIT_S


def _may_transfer(row: CallRow, facts: CallFacts) -> bool:
    """Every try rings a person for half a minute while the caller waits, so they are counted."""
    line = carrier(row.carrier)
    tries = min(get_settings().hand_over_tries, line.most_transfers)
    return line.hands_over and facts.movable and len(facts.parts) < tries


def _time_left_s(row: CallRow, facts: CallFacts) -> int:
    """The agent's limit counts from the moment the caller was first answered."""
    if not facts.parts:
        return row.time_limit_s
    left = row.time_limit_s - facts.began_ms // 1000
    return max(left, min(CAME_BACK_AT_LEAST_S, row.time_limit_s))


def _so_far(row: CallRow, facts: CallFacts, *, recorded: bool) -> CameBack:
    from apps.workers.storage import presigned_url, recording_key

    link = (
        presigned_url(recording_key(row.tenant_id, row.id), ttl_s=RECORDING_LINK_S)
        if recorded
        else None
    )
    return CameBack(
        turns=earlier_turns(facts.parts),
        note=HANDOFF_CAME_BACK_SAY,
        began_ms=facts.began_ms,
        recording_so_far=SecretStr(link) if link else None,
    )


def _keys_held(built: VoiceSession) -> bool:
    keys = [built.keys.sarvam, built.keys.google, built.keys.cartesia]
    return all(key is None or key.get_secret_value().strip() for key in keys)


def _without_credit(agent: HeldAgent) -> HeldAgent:
    """The neutral line an account with no credit answers with, on the call that arrived before
    `workers/inbound_cutover` had put it on the agent. Its notices are still said (D-163)."""
    if agent.override is not None:
        return agent
    cfg = agent.config
    opening = f"{cfg.opening_line.strip()} {CREDIT_STOP_MESSAGE}".strip()
    return replace(
        agent, override=(opening, credit_stop_prompt(call_is_recorded=cfg.call_is_recorded))
    )


async def _taker(session: AsyncSession, agent_id: UUID, agent: HeldAgent) -> HandoffSpec | None:
    """The person on duty this minute, or the phone a stopped agent's callers go to. Asked per
    call: a roster that closed at six must not be rung at nine by an agent last published at
    three."""
    if agent.override is not None:
        return agent.forward
    row = (
        await session.execute(
            text(
                "SELECT a.handoff_enabled, a.handoff_trigger, bp.hours FROM agents a "
                "LEFT JOIN business_profiles bp ON bp.tenant_id = a.tenant_id WHERE a.id = :id"
            ),
            {"id": agent_id},
        )
    ).first()
    if row is None:
        return None
    duty = await on_duty(session, agent_id=agent_id, enabled=bool(row[0]), agent_hours=row[2])
    return handoff_spec(duty, trigger=row[1], language=agent.config.language_primary)


async def _recording_link(row: CallRow) -> str | None:
    from apps.workers.storage import presigned_put_url, recording_key

    return await presigned_put_url(recording_key(row.tenant_id, row.id), ttl_s=RECORDING_LINK_S)


async def _opened(
    session: AsyncSession, row: CallRow, carrier_call_id: str, prompt_sha256: str
) -> None:
    await session.execute(
        text(
            "UPDATE voice_calls SET status = 'in_progress', carrier_call_id = :ccid, "
            "cause = '', opened_at = COALESCE(opened_at, now()), "
            "answered_at = COALESCE(answered_at, now()), "
            "prompt_sha256 = :sha, updated_at = now() WHERE id = :id"
        ),
        {"id": row.id, "ccid": carrier_call_id, "sha": prompt_sha256},
    )
    await session.execute(
        text(
            "UPDATE calls SET status = 'in_progress', started_at = COALESCE(started_at, now()), "
            "carrier_call_id = :ccid, updated_at = now() "
            "WHERE id = :id AND status IN ('queued', 'ringing')"
        ),
        {"id": row.id, "ccid": carrier_call_id},
    )


# --- the report -----------------------------------------------------------------------------

_STATUS_OF_END: Final[dict[EndReason, CallStatus]] = {"voicemail": "voicemail"}


async def record_report(ref: str, report: CallReport) -> None:
    """The loop's account of a call. The first one is kept; every repeat is the same answer."""
    tenant_id, call_id = records.parse_call_ref(ref)
    async with tenant_session(tenant_id) as session:
        row = await records.load_call(session, call_id, lock=True)
        if row is None:
            raise records.absent()
        if report.engine_call_id != ref or report.carrier_call_id != row.carrier_call_id:
            raise ProblemError.conflict(
                "voice_report_names_another_call",
                "This report is about a different call than the one it was sent for.",
            )
        facts = row.facts()
        if report.part < len(facts.parts):
            await _late_part(session, row, facts, report)
            return
        if row.reported_at is not None:
            return
        said, report = report, on_the_calls_clock(report, facts.began_ms)
        before = earlier_report(facts.parts)
        if before is not None:
            report = one_report([before, report])
        recorded = report.recorded or await was_uploaded(row)
        expected = recorded or await _to_be_recorded(session, row)
        ids = {"tenant_id": str(tenant_id), "call_id": str(call_id)}
        # A caller put through to a person is still on the line with them: the call settles when
        # the phone company has said that is over and how it went, because the client is billed
        # for the whole of it and our cost is both legs (`workers/voice_calls`).
        handed = row.handed_over_at is not None
        waiting = handed and row.settled_at is None
        # What a call was settled and metered at stays what it lasted, whenever this arrives.
        keep_length = handed or row.settled_at is not None
        ended = max(report.ended_at, report.answered_at)
        await session.execute(
            text(
                "UPDATE voice_calls SET reported_at = now(), report_sealed = CAST(:report AS "
                "jsonb), recorded = recorded OR :recorded, cause = :cause, "
                "answered_at = :answered, "
                "ended_at = CASE WHEN :keep THEN ended_at ELSE :ended END, "
                "duration_s = CASE WHEN :keep THEN duration_s ELSE :seconds END, "
                "status = CASE WHEN :waiting THEN status ELSE :status END, "
                "settled_at = CASE WHEN :waiting THEN NULL ELSE COALESCE(settled_at, now()) END, "
                "updated_at = now() WHERE id = :id"
            ),
            {
                "id": call_id,
                "report": records.seal_report(report, call_id),
                "recorded": recorded,
                "keep": keep_length,
                "cause": report.end_reason,
                "answered": report.answered_at,
                "ended": ended,
                "seconds": round((ended - report.answered_at).total_seconds()),
                "status": _STATUS_OF_END.get(report.end_reason, "completed"),
                "waiting": waiting,
            },
        )
        if waiting:
            from apps.workers.voice_calls import close_if_whole

            await close_if_whole(session, call_id)
        else:
            await queue_ingest(session, row)
    # The recording of a caller who came back is one file, which this part was to put whole.
    whole = said.recorded if said.part else recorded
    _alarm_on(said, row, ids, lost=expected and not whole)
    log.info(
        "voice_call_reported",
        extra={**ids, "end_reason": report.end_reason, "turns": len(report.turns)},
    )


async def _late_part(
    session: AsyncSession, row: CallRow, facts: CallFacts, report: CallReport
) -> None:
    """What was said before a transfer, arriving once the caller is back or the call is over."""
    part = facts.parts[report.part]
    if part.report is not None:
        return
    parts = list(facts.parts)
    parts[report.part] = part.model_copy(update={"report": report})
    await records.save_facts(session, facts.model_copy(update={"parts": parts}), row.id)
    whole = row.report()
    if whole is None:
        return
    whole = one_report([on_the_calls_clock(report, part.began_ms), whole])
    await session.execute(
        text(
            "UPDATE voice_calls SET report_sealed = CAST(:report AS jsonb), updated_at = now() "
            "WHERE id = :id"
        ),
        {"id": row.id, "report": records.seal_report(whole, row.id)},
    )
    if row.settled_at is not None:
        await queue_ingest(session, row)


async def queue_ingest(session: AsyncSession, row: CallRow) -> None:
    """Hand the call to the pipeline every engine's calls go through, in the transaction that
    settled it."""
    await enqueue_outbox(
        session,
        job=INGEST_JOB,
        payload={
            "engine": records.ENGINE,
            "execution_id": row.ref,
            "engine_agent_ref": row.engine_agent_ref,
            "source": "voice_call",
        },
    )


async def was_uploaded(row: CallRow) -> bool:
    """Is this call's audio in our store, whatever the loop said of it? It puts the audio there
    before it reports, so a lost answer or a loop that died between the two leaves a recording
    no row names, which no retention clock or erasure would then reach."""
    from apps.workers.storage import StorageUnavailableError, object_exists, recording_key

    if row.opened_at is None:
        return False
    try:
        return await object_exists(recording_key(row.tenant_id, row.id))
    except StorageUnavailableError:
        # The report is worth more than this answer; an erasure asks the store again itself.
        log.warning("voice_recording_unchecked", extra={"call_id": str(row.id)})
        return False


async def _to_be_recorded(session: AsyncSession, row: CallRow) -> bool:
    try:
        return (await records.read_agent(row.engine_agent_ref, session)).config.call_is_recorded
    except ProblemError:  # the agent is gone; its calls were recorded unless it said otherwise
        return True


def _alarm_on(report: CallReport, row: CallRow, ids: dict[str, str], *, lost: bool) -> None:
    if row.prompt_sha256 is not None and report.prompt_sha256 != row.prompt_sha256:
        alert(
            "CORE_LOGIC",
            "voice_prompt_mismatch",
            detail="a call ran on instructions other than the ones we sent, so nothing proves it "
            "could say truthfully that it is an AI (hard rule 5). Stop calls on our own call "
            "service until its image is checked against this release.",
            **ids,
        )
    talked = (report.ended_at - report.answered_at).total_seconds()
    if lost and talked >= RECORDING_EXPECTED_S:
        alert(
            "CORE_LOGIC",
            "voice_recording_lost",
            detail="an answered call came back from our call service without its recording. "
            "Check its log for recording_failed and that it can reach object storage.",
            episode="voice_recording_lost",
            **ids,
        )
    if report.failed_provider:
        alert(
            "CORE_LOGIC",
            "voice_provider_failed",
            detail=f"the {report.failed_provider} provider failed during a call. Check that "
            "provider's key, balance and status page.",
            episode=f"voice_provider:{report.failed_provider}",
            **ids,
        )


# --- putting a caller through ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class HandOverAnswer:
    status: Literal["connecting", "unavailable"]
    say: str
    #: The phone company moves the caller once the loop closes its stream, and not before.
    close: bool = False


_UNAVAILABLE: Final = HandOverAnswer("unavailable", HANDOFF_DEGRADED_SAY)


#: How long a hand-over being asked of the phone company is marked so: its request's own limit,
#: and a little more. A marker its process did not live to clear ends by itself.
_ASKING_S: Final = REQUEST_TIMEOUT_S + 5.0
_ASKING_POLL_S: Final = 0.1


def _asking_key(call_id: UUID) -> str:
    return f"calevate:voice:hand_over_asking:{call_id}"


async def _mark_asking(call_id: UUID) -> None:
    try:
        await get_redis().set(_asking_key(call_id), "1", px=int(_ASKING_S * 1000))
    except RedisError as exc:
        # A repeat asking then answers from the row alone, as it did before the marker.
        log.warning("voice_hand_over_unmarked", extra={"error": type(exc).__name__})


async def _clear_asking(call_id: UUID) -> None:
    try:
        await get_redis().delete(_asking_key(call_id))
    except RedisError as exc:
        log.warning("voice_hand_over_unmarked", extra={"error": type(exc).__name__})


async def _until_asked(call_id: UUID) -> None:
    """Until the phone company has answered the hand-over another asking put to it."""
    give_up = asyncio.get_running_loop().time() + _ASKING_S
    try:
        while await get_redis().exists(_asking_key(call_id)):
            if asyncio.get_running_loop().time() >= give_up:
                return
            await asyncio.sleep(_ASKING_POLL_S)
    except RedisError as exc:
        log.warning("voice_hand_over_unmarked", extra={"error": type(exc).__name__})


@dataclass(frozen=True, slots=True)
class _Asking:
    """A hand-over written down and about to be asked of the phone company."""

    row: CallRow
    line: Carrier
    taker: HandoffSpec
    carrier_call_id: str


async def hand_over(ref: str) -> HandOverAnswer:
    """Ring whoever is on duty and move the caller to them. The loop's audio ends when the phone
    company takes the caller away, so its report follows with `handed_over`.

    The hand-over is written before the phone company is asked, so the report and the carrier's
    callbacks that follow it see it, and the row is not held while it is asked: they would wait
    on it up to the request's 10 s limit, which is also their statement's. The loop asks again
    when its first asking times out, so the asking is marked in Redis meanwhile, and a repeat
    waits for the marker to clear before it answers: "connecting" for one the phone company then
    refused would leave the caller in silence until the loop gave up on it."""
    begun = await _begin_hand_over(ref)
    if isinstance(begun, HandOverAnswer):
        return begun
    tenant_id, call_id = records.parse_call_ref(ref)
    if begun is None:
        await _until_asked(call_id)
        row = await records.read_call(ref)
        if row.handed_over_at is None:
            return _UNAVAILABLE
        return HandOverAnswer("connecting", "", close=carrier(row.carrier).moves_on_close)
    facts = begun.row.facts()
    try:
        await begun.line.hand_over(
            begun.carrier_call_id,
            ref=begun.row.ref,
            to=begun.taker.destination_e164,
            caller_id=facts.ours,
            number=len(facts.parts) + 1,
        )
    except ProblemError as exc:
        log.warning("voice_hand_over_refused", extra={"call_id": str(call_id), "code": exc.code})
        async with tenant_session(tenant_id) as session:
            await _undo_attempt(session, begun.row)
        return _UNAVAILABLE
    finally:
        await _clear_asking(call_id)
    return HandOverAnswer("connecting", begun.taker.spoken_line, close=begun.line.moves_on_close)


async def _begin_hand_over(ref: str) -> _Asking | HandOverAnswer | None:
    """Write the hand-over down and mark it asked, or the answer without asking. None: one is
    already written, and maybe still being asked."""
    tenant_id, call_id = records.parse_call_ref(ref)
    async with tenant_session(tenant_id) as session:
        row = await records.load_call(session, call_id, lock=True)
        if row is None:
            raise records.absent()
        line = carrier(row.carrier)
        route = await records.read_route(row.engine_agent_ref, session)
        facts = row.facts()
        if row.over or row.opened_at is None or not line.hands_over or route is None:
            return _UNAVAILABLE
        if row.handed_over_at is not None:
            return None
        if not _may_transfer(row, facts):
            return _UNAVAILABLE
        agent = await records.read_agent(row.engine_agent_ref, session)
        taker = await _taker(session, route.agent_id, agent)
        if taker is None or row.carrier_call_id is None:
            return _UNAVAILABLE
        if agent.forward is None:
            # A hand-over the client set up for itself. One made because the agent is broken is
            # not followed by a call-back from that same agent.
            await _record_attempt(session, row, route.agent_id, taker.destination_e164)
        await session.execute(
            text(
                "UPDATE voice_calls SET handed_over_at = now(), updated_at = now() WHERE id = :id"
            ),
            {"id": call_id},
        )
        await _mark_asking(call_id)
    return _Asking(row=row, line=line, taker=taker, carrier_call_id=row.carrier_call_id)


#: Held so a running task is not collected; each is one request to the phone company.
_FORWARDING: Final[set[asyncio.Task[None]]] = set()


async def _forward(ref: str) -> None:
    try:
        await hand_over(ref)
    except Exception as exc:  # the caller still has the agent's own words and its tool
        log.warning(
            "voice_forward_failed",
            extra={"call_id": str(records.parse_call_ref(ref)[1]), "error": type(exc).__name__},
        )


async def _record_attempt(session: AsyncSession, row: CallRow, agent_id: UUID, to: str) -> None:
    """The client's record of the hand-over, settled with the call (`workers/handoff`), which is
    also what books a call-back when nobody picks up."""
    await session.execute(
        text(
            "INSERT INTO handoff_attempts (id, tenant_id, agent_id, source_execution_id, "
            "source_call_id, member_id, destination_e164, started_at, created_at, updated_at) "
            "VALUES (:id, :tid, :aid, :ecid, (SELECT id FROM calls WHERE id = :cid), "
            "(SELECT id FROM agent_handoff_members WHERE agent_id = :aid AND phone_e164 = :to "
            "ORDER BY position LIMIT 1), :to, now(), now(), now()) "
            "ON CONFLICT (tenant_id, source_execution_id) DO NOTHING"
        ),
        {
            "id": uuid7(),
            "tid": row.tenant_id,
            "aid": agent_id,
            "ecid": row.ref,
            "cid": row.id,
            "to": to,
        },
    )


async def _undo_attempt(session: AsyncSession, row: CallRow) -> None:
    await session.execute(
        text("UPDATE voice_calls SET handed_over_at = NULL, updated_at = now() WHERE id = :id"),
        {"id": row.id},
    )
    await session.execute(
        text(
            "DELETE FROM handoff_attempts "
            "WHERE source_execution_id = :ecid AND outcome = 'started' "
            # The record is one per call, and an earlier try that did ring somebody is in it.
            "AND NOT :tried"
        ),
        {"ecid": row.ref, "tried": bool(row.facts().parts)},
    )


__all__ = [
    "INGEST_JOB",
    "Answering",
    "HandOverAnswer",
    "NotYetError",
    "Refusal",
    "answering",
    "hand_over",
    "open_session",
    "queue_ingest",
    "record_inbound_call",
    "record_report",
    "verify_loop",
]
