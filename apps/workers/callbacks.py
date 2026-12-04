"""Requested callbacks: the dial pass the campaign tick runs.

`dispatch_due_callbacks` is NOT an arq job. It is called by `campaign_dispatch._run_tick`,
inside the tick's own single-flight lease and out of the tick's own line budget, because a
callback and a campaign contact compete for the same lines and two schedulers with two
opinions about that is how a receptionist stops being able to answer the phone.

Callbacks are BOOKED elsewhere: in a call by the engine's call-back action
(`apps/api/worker/in_call_tools.book_callback_for`, inside the request), and after a call by the
post-call pipeline. Both write through `apps/api/callbacks/service.book`.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from calevate_shared.calling_window import ist_wall_clock

from apps.api.agents.dial_through import dial_through, hold_for_dial
from apps.api.agents.service import DialUnconfirmedError, dispatch_call
from apps.api.agents.workspace_slots import SLOTS_FULL_CODES
from apps.api.callbacks import service as callbacks
from apps.api.campaigns.contact_details import call_origin
from apps.api.campaigns.engine_agent import give_back_unneeded
from apps.api.compliance.platform_dnc import ENGINE_PERSON_REFUSALS
from apps.api.compliance.service import (
    BIG_RED_SWITCH_REASON,
    BIG_RED_SWITCH_RULE,
    CALLING_HOURS_REASON,
    CALLING_HOURS_RULE,
    NO_ASSIGNMENT_RULE,
    PERSON_LEVEL_REFUSALS,
    PERSON_ON_A_CALL_RULE,
    DispatchDecision,
    check_dispatch,
)
from apps.api.compliance.trial_access import TRIAL_CALLBACK_REASON, TRIAL_DIAL_REFUSALS
from apps.api.core.alerting import record_compliance_block
from apps.api.core.errors import ProblemError
from apps.api.core.loadshed import get_platform_status
from apps.api.core.logging import get_logger
from apps.api.db.session import tenant_session
from apps.api.engine.dial_lines import LINES_BUSY_RULE
from apps.api.engine.outage import ENGINE_DOWN_CODES
from apps.api.follow_ups import runner as follow_up_runner
from apps.api.ingest.lead_policy import (
    book_retry,
    new_lead_attempt,
    retry_still_wanted,
)
from apps.api.tenancy.call_lines import CALL_LINES_BUSY_RULE
from apps.workers.campaign_engine_agents import TEST_HOLDER_IDLE
from apps.workers.engine_delivery import askable_handles, can_still_say

log = get_logger(__name__)


#: The most callbacks one tenant may be dialled in one tick. It is a fairness bound, not a
#: throughput one: a tenant whose morning produced forty promises must not spend the whole
#: shared pool at 09:00 and leave every other client's campaigns and receptionists waiting.
#: Five per thirty-second tick is ten a minute, which clears any realistic backlog inside
#: the grace window while never being more than half the outbound pool.
MAX_PER_TICK = 5

#: What a client is told when the vendor may or may not have rung the caller. The campaign
#: dispatcher's answer to the same situation, in a sentence rather than a status: never
#: retry a dial we cannot prove did not ring.
UNCONFIRMED_REASON = (
    "We started this call and did not hear back from the phone system, so it may have "
    "gone through. We will not try again in case it rings them twice."
)

#: ...and when the engine refused before dialling. One attempt, not a ladder: the promise
#: has a time on it, and the tick will come back inside the grace window anyway.
DIAL_FAILED_REASON = "The phone system would not place this call."

#: ...and when every line the calling account allows was in use.
LINES_BUSY_REASON = "All our phone lines were busy; we will try again shortly."

#: ...and when the account itself had as many calls on as it may have at once.
ACCOUNT_LINES_BUSY_REASON = (
    "As many calls were on as your account can have at once; we will try again shortly."
)

#: ...and when the phone system has this person marked as not to be called.
OPTED_OUT_REASON = "This number is marked as not to be called, so the call-back was not placed."

#: ...and when the phone system was not answering, so nothing was placed.
ENGINE_DOWN_REASON = "The phone system was not answering; we will try again shortly."

#: ...and when a call with them was still on the line when it fell due.
ON_A_CALL_REASON = "They were still on a call with us; we will try again shortly."

#: The refusals that waiting lifts rather than that the phone system refused, each with the
#: sentence the client reads on the deferred call-back: no line was free, the dial reached
#: the phone system after the calling hours we sent it had closed (D-872), which is deferred
#: under the gate's own rule exactly as if the gate had refused it a moment later, or the
#: phone system could not be reached or was held for not answering (`engine/outage.py`).
_WAIT_REFUSALS = {
    LINES_BUSY_RULE: LINES_BUSY_REASON,
    PERSON_ON_A_CALL_RULE: ON_A_CALL_REASON,
    CALL_LINES_BUSY_RULE: ACCOUNT_LINES_BUSY_REASON,
    CALLING_HOURS_RULE: CALLING_HOURS_REASON,
    **dict.fromkeys(ENGINE_DOWN_CODES, ENGINE_DOWN_REASON),
}

#: ...and when a new lead's retry stood down because they answered (or rang in) since.
RETRY_NOT_NEEDED_REASON = "They answered an earlier call, so this retry was not needed."

#: What the caller hears about, in the ledger sense, when they call their own callback off.
CANCELLED_BY_CALLER_REASON = "The caller asked us not to ring them back."

#: Refusals about how the ACCOUNT is set up, which no wait inside the grace window lifts and
#: only the owner can change: the agent works nowhere a call can be placed through (D-1019).
#: Ended at the promised time with the gate's own sentence, which names the fix, rather than
#: retried for two hours and shown as run out of time.
_SETUP_REFUSALS = frozenset({NO_ASSIGNMENT_RULE})

#: Said after a full workspace's refusal (`campaigns/engine_agent.hold_for_direct_call`): the
#: call-back is over, and this is how the owner still reaches the person.
CALL_BACK_NOW_STEP = "Once one is free, press Call back now on the call they asked on."


async def dispatch_due_callbacks(tenant_id: UUID, slots: int) -> dict[str, int]:
    """One tenant's slice of a tick: settle what is finished, expire what is stale, dial
    what is due. Returns `{"dialled", "blocked", "settled"}`.

    **THE SHAPE IS `_dispatch_for_campaign`'S, DELIBERATELY.** The claim commits before the
    first dial and every dial gets its own transaction, for the reason that function spells
    out at length: a single transaction around the batch means anything escaping the loop
    after the engine accepted a call — `CancelledError` from a deploy or a job timeout, a
    `BaseException` `except Exception` does not catch — rolls the CLAIM back too, and the
    next tick rings somebody whose phone has already rung. With the claim committed first
    that failure leaves the callback `dialing` against a committed `calls` row, and
    `settle_dialled` ends it without a second ring.

    **EVERY REFUSAL IS SETTLED OR RETRIED EXPLICITLY, AND NEITHER FOR EVER.**
    `PERSON_LEVEL_REFUSALS` — the gate's own classification, never a second opinion here —
    decides which; `callbacks.service.GRACE` is what bounds the retry side regardless of
    the classification, which is the part `tests/dispatch_refusal_settlement_test.py`'s
    three livelocks did not have.
    """
    dialled = blocked = 0
    async with tenant_session(tenant_id) as session:
        settled = await callbacks.settle_dialled(session, askable=askable_handles())
        # A campaign's call-backs follow it (D-914): called off when it stopped, held while
        # it is paused, back in line once it resumed. Before `expire_stale`, so a held one
        # never runs out of time behind the pause, and before the claim.
        settled += await callbacks.call_off_for_stopped_campaigns(session, tenant_id=tenant_id)
        await callbacks.hold_for_paused_campaigns(session)
        await callbacks.release_resumed(session)
        settled += await callbacks.expire_stale(session)
        due = await callbacks.claim_due(session, limit=min(slots, MAX_PER_TICK))
    # The claim is COMMITTED here. Everything below runs in its own short transaction.

    for callback in due:
        attempt = new_lead_attempt(callback.source_execution_id)
        # A Follow-up's call (D-940): dialled like any call-back, and its run is told what
        # became of it.
        step_call = follow_up_runner.parse_callback_key(callback.source_execution_id)
        async with tenant_session(tenant_id) as session:
            if (
                step_call is not None
                and await follow_up_runner.callback_still_wanted(session, step_call) == "stale"
            ):
                await callbacks.settle(
                    session,
                    callback.id,
                    status="cancelled",
                    reason=follow_up_runner.STALE_CALLBACK_REASON,
                )
                continue
            # A RETRY OF A NEW LEAD'S CALL (D-716) was booked before the last try's outcome
            # was known; it stands down once they answered and waits while they are on a
            # call. Before the gate, so a retry nobody needs costs no DNC read.
            retry = (attempt is not None and attempt[0] > 0) or (
                step_call is not None and step_call.attempt > 0
            )
            if retry:
                verdict = await retry_still_wanted(
                    session,
                    lead_id=callback.lead_id,
                    phone_e164=callback.phone_e164,
                    booked_at=callback.booked_at,
                )
                if verdict == "answered":
                    await callbacks.settle(
                        session, callback.id, status="cancelled", reason=RETRY_NOT_NEEDED_REASON
                    )
                    if step_call is not None:
                        await follow_up_runner.call_answered_elsewhere(session, step_call)
                    continue
                if verdict == "on_a_call":
                    await callbacks.defer(
                        session, callback.id, rule="lead_on_a_call", reason=ON_A_CALL_REASON
                    )
                    continue
            if await callbacks.hold_if_campaign_paused(session, callback.id):
                blocked += 1
                continue
            # A call-back its campaign's pause held keeps to that campaign's calling hours
            # once released (D-914); the gate below knows only the platform's.
            if await callbacks.defer_to_window(
                session, callback, rule=CALLING_HOURS_RULE, reason=CALLING_HOURS_REASON
            ):
                blocked += 1
                continue
            # THE GATE (hard rule 5), per callback, at the moment of dialling. This is the
            # dispatch tick DNC additions must precede, and its DNC read is uncached — so a
            # number suppressed between the promise and its time is refused here, on this
            # very tick, whether or not anything cancelled the row first.
            #
            # The halt is read PAST the in-process memo first, for the reason
            # `campaign_dispatch._dispatch_for_campaign` gives: `_run_tick` primed that
            # memo before this loop, `check_dispatch` would answer from it for up to five
            # seconds after an operator halts in the API process, and a dial placed after
            # `dial_recall`'s one scan is never recalled by anything.
            # Who it is for and what they asked, from the call it was promised on: their name,
            # their row of a campaign's list, and the campaign, which counts this call too. A
            # campaign still going rings it back through its own engine agent (D-1003), so the
            # person hears the campaign that promised it; else the line the call came in on, a
            # live line in the agent's voice, the agent's own (D-1019), or the campaign again
            # if it has ended, held for this call below. The gate asks that holder.
            origin = await call_origin(
                session,
                source_call_id=callback.source_call_id,
                lead_id=callback.lead_id,
                phone_e164=callback.phone_e164,
            )
            via = await dial_through(
                session,
                agent_id=callback.agent_id,
                lead_id=callback.lead_id,
                origin_call_id=callback.source_call_id,
                campaign_id=origin.campaign_id,
            )
            if (await get_platform_status(force_refresh=True)).outbound_halted:
                decision = DispatchDecision(
                    allowed=False, rule=BIG_RED_SWITCH_RULE, reason=BIG_RED_SWITCH_REASON
                )
            else:
                decision = await check_dispatch(
                    session,
                    tenant_id=tenant_id,
                    agent_id=callback.agent_id,
                    phone_e164=callback.phone_e164,
                    # Read fresh three lines up, once per call-back.
                    halt_read_by_caller=True,
                    campaign_id=via.campaign_id,
                    number_id=via.number_id,
                    line=via.line,
                    unassigned=via.unassigned,
                )
            if not decision.allowed:
                rule = decision.rule or "unknown"
                record_compliance_block(rule=rule)
                if rule in PERSON_LEVEL_REFUSALS:
                    # A fact about the PERSON. Waiting cannot lift it, so the promise ends
                    # now with the gate's own sentence on it rather than being retried for
                    # two hours to reach the same answer.
                    await callbacks.settle(
                        session,
                        callback.id,
                        status="refused",
                        rule=rule,
                        reason=decision.reason,
                    )
                    if step_call is not None:
                        await follow_up_runner.call_refused(session, step_call, rule=rule)
                elif rule in _SETUP_REFUSALS:
                    await callbacks.settle(
                        session,
                        callback.id,
                        status="refused",
                        rule=rule,
                        reason=decision.reason,
                    )
                    if step_call is not None:
                        await follow_up_runner.call_refused(session, step_call, rule=rule)
                elif rule in TRIAL_DIAL_REFUSALS:
                    # A fact about the ACCOUNT that no wait inside the grace window lifts:
                    # a trial account places no call backs. Ended now, in words that say
                    # what to do, rather than "waiting" for two hours (F-5).
                    await callbacks.settle(
                        session,
                        callback.id,
                        status="refused",
                        rule=rule,
                        reason=TRIAL_CALLBACK_REASON,
                    )
                    if step_call is not None:
                        await follow_up_runner.call_refused(session, step_call, rule=rule)
                else:
                    await callbacks.defer(session, callback.id, rule=rule, reason=decision.reason)
                blocked += 1
                log.info(
                    "callback_blocked",
                    extra={
                        "tenant_id": str(tenant_id),
                        "rule": rule,
                        # THE PROMISED TIME, IST — the one field that turns this line into
                        # something an operator can act on. "A call-back was blocked" is a
                        # metric; "the 16:00 one was blocked" is the row a client is about
                        # to ask about. Not PII (hard rule 6): an instant, no number, no
                        # name, and it is already on the client's own screen.
                        "promised_for": promised_for(callback.requested_at),
                    },
                )
                continue

            # A campaign that ended since it promised this holds no engine agent now: it is
            # given one for this call (`dial_through` step e), after the gate so a refused
            # call takes no setup, and the tick gives it back once the call is over.
            try:
                via = await hold_for_dial(via, tenant_id=tenant_id)
            except Exception as exc:
                code = exc.code if isinstance(exc, ProblemError) else type(exc).__name__
                blocked += 1
                log.warning("callback_hold_failed", extra={"code": code})
                if isinstance(exc, ProblemError) and code in SLOTS_FULL_CODES:
                    # Freeing a setup is the owner's decision, so the promise ends now in
                    # words naming what to free, not two hours later as run out of time.
                    record_compliance_block(rule=code)
                    await callbacks.settle(
                        session,
                        callback.id,
                        status="refused",
                        rule=code,
                        reason=" ".join(
                            part
                            for part in (exc.detail, exc.remediation, CALL_BACK_NOW_STEP)
                            if part
                        ),
                    )
                    if step_call is not None:
                        await follow_up_runner.call_refused(session, step_call, rule=code)
                else:
                    await callbacks.defer(
                        session,
                        callback.id,
                        rule=code,
                        reason=_WAIT_REFUSALS.get(code, DIAL_FAILED_REASON),
                    )
                continue

            link = callbacks.link_callback_to_call(
                callback.id, phone_e164=callback.phone_e164, campaign_id=origin.campaign_id
            )
            try:
                # THE ONE OUTBOUND ENTRY POINT. Not a parallel dial path: everything a dial
                # is supposed to inherit — the A/B arm, the resolved DLT header, the intent
                # row written before the phone can ring, and whatever `CallContext` carries
                # by the time you read this — arrives here for free precisely because this
                # is the same function the campaign tick and the "call this lead" button
                # call. A second dial path would have to be told about each of them.
                await dispatch_call(
                    session,
                    tenant_id=tenant_id,
                    agent_id=callback.agent_id,
                    lead_id=callback.lead_id,
                    phone_e164=callback.phone_e164,
                    lead_name=origin.name,
                    context_note=callbacks.context_note(
                        callback.requested_at, callback.note, source=callback.source_execution_id
                    ),
                    on_reserved=(
                        follow_up_runner.link_run_to_call(
                            step_call.run_id, step_call.attempt, then=link
                        )
                        if step_call is not None
                        else link
                    ),
                    contact_details=origin.details,
                    campaign=via.campaign,
                    number_id=via.number_id,
                    line=via.line,
                )
            except callbacks.CallbackNoLongerClaimedError:
                # Settled by another writer since the claim (an erasure, in practice).
                # Nothing was dialled and the row already says why, so nothing is written.
                log.info("callback_settled_before_dial", extra={"callback_id": str(callback.id)})
                blocked += 1
                continue
            except DialUnconfirmedError as unconfirmed:
                log.warning(
                    "callback_dial_unconfirmed",
                    extra={"call_id": str(unconfirmed.call_id), "code": unconfirmed.code},
                )
                if await can_still_say(session, unconfirmed.call_id):
                    # Left `dialing` on its call, which the reconciliation sweep asks the
                    # engine about by our reference (`pipeline._settle_lost_dial`): adopted,
                    # the call-back settles from the call; closed as never placed, it is
                    # dialled again (`callbacks.settle_dialled`).
                    dialled += 1
                    continue
                await callbacks.settle(
                    session,
                    callback.id,
                    status="failed",
                    reason=UNCONFIRMED_REASON,
                    call_id=unconfirmed.call_id,
                )
                continue
            except Exception as exc:
                # Refused before any line was seized: the account's pacing or line limit
                # (`dispatch_call` enforces both), or the phone system declining the
                # request. Back on the ladder rather than settled, and the grace window is
                # what stops that being for ever. A failure that may have rung somebody is
                # `DialUnconfirmedError`, handled above, and is never retried.
                code = exc.code if isinstance(exc, ProblemError) else type(exc).__name__
                if code in ENGINE_PERSON_REFUSALS:
                    # The voice platform will not call this person: a fact about the
                    # person, settled like a gate's person-level refusal rather than
                    # re-asked until the grace window runs out.
                    record_compliance_block(rule=code)
                    await callbacks.settle(
                        session,
                        callback.id,
                        status="refused",
                        rule=code,
                        reason=OPTED_OUT_REASON,
                    )
                    if step_call is not None:
                        await follow_up_runner.call_refused(session, step_call, rule=code)
                    blocked += 1
                    continue
                if code in _WAIT_REFUSALS:
                    await callbacks.defer(
                        session, callback.id, rule=code, reason=_WAIT_REFUSALS[code]
                    )
                else:
                    await callbacks.defer(
                        session, callback.id, rule="dial_failed", reason=DIAL_FAILED_REASON
                    )
                blocked += 1
                log.warning("callback_dial_failed", extra={"code": code})
                continue
            if step_call is not None:
                # The step's next try, booked in the same transaction as this one.
                await follow_up_runner.book_next_try(
                    session,
                    step_call,
                    agent_id=callback.agent_id,
                    lead_id=callback.lead_id,
                    phone_e164=callback.phone_e164,
                )
            elif attempt is not None:
                # The next try for a new lead booked before D-940.
                await book_retry(
                    session,
                    tenant_id=tenant_id,
                    plan=await follow_up_runner.new_lead_call_plan(session),
                    lead_id=callback.lead_id,
                    agent_id=callback.agent_id,
                    phone_e164=callback.phone_e164,
                    attempt=attempt[0],
                    root=attempt[1],
                )
            dialled += 1
    await _give_back_after_calls(tenant_id)
    return {"dialled": dialled, "blocked": blocked, "settled": settled}


async def _give_back_after_calls(tenant_id: UUID) -> None:
    """An ended campaign's engine agent held for a call-back is given back once no call is on
    it, on this visit rather than at the hourly sweep: each one held is one of the client's
    few setups. Last, so one just held for a dial above is kept for its call. Its own
    transaction, and a failure only logged: the sweep retries what this misses, and the
    call-backs above are already settled and dialled."""
    try:
        async with tenant_session(tenant_id) as session:
            await give_back_unneeded(
                session, tenant_id=tenant_id, idle=TEST_HOLDER_IDLE, ended_only=True
            )
    except Exception as exc:
        log.warning(
            "callback_engine_agent_give_back_failed",
            extra={"tenant_id": str(tenant_id), "error": type(exc).__name__},
        )


def promised_for(requested_at: datetime) -> str:
    """The promised instant as IST wall clock, for a log line or an operator's question.

    Here rather than in `service.py` because it exists for the worker's own diagnostics;
    the client's screen renders the instant itself and formats it in the browser.
    """
    return ist_wall_clock(requested_at).strftime("%Y-%m-%d %H:%M IST")


__all__ = [
    "MAX_PER_TICK",
    "dispatch_due_callbacks",
    "promised_for",
]
