"""`POST /v1/admin/copilot/ask` — the OPERATOR's assistant, streamed, paid for by us.

**THIS ROUTE CLOSES THE DEFERRAL `copilot/routes.py` WROTE DOWN.** That file refused the
admin realm with one line and named the reason: *"an admin-realm copilot would either spend
the founder's Azure credential with no ledger row — which hard rule 7 forbids in as many
words — or charge whichever client's page happened to be open for an operator's typing …
what closes it is a platform-payer AI ledger in `billing/`, which is a money surface with
its own migration and its own append-only rules."* The ledger is `platform_ai_usage`
(migration `f2c81a4d05e7`), the writer is `billing/platform_ai.py`, and the founder settled
the objection's own question in the direction it was arguing for: **you never charge a
client for your own support work**, so an operator's copilot spend lands on the platform
ledger whether they are on a console screen or inside a client's view-as session.

## WHY A SECOND ROUTE RATHER THAN A REALM BRANCH IN THE FIRST

`/v1/copilot/ask` is `realm="any"`, and `current_any` resolves the ADMIN realm only when an
impersonation header is present — an operator on `/admin/ops` sends none, so that route
cannot see them at all. It is not a branch that was declined; it is a door that does not
open. Two routes also keep the two realms' contracts separate where they genuinely differ:
this one takes `tenant_id` (which account is open) and returns an operator's assistant, and
`ADMIN_REALM_PREFIXES` makes `realm="admin"` mandatory for anything under `/v1/admin/`.

Everything the two share is shared for real: one `service.run_copilot`, one tool loop, one
metering discipline, one SSE contract. What differs is composed once, per realm, in
`service.tool_array` / `service.build_messages` / this file's payer.

## THE PAYER, IN ONE PARAGRAPH

`require_platform_ai` (the platform brake, which is the only ceiling this surface has —
there is no operator allowance to sell) → run → `meter_platform_assist` → two
`platform_ai_usage` rows under `ASSIST_FEATURE_ADMIN_COPILOT` and one bump of the SAME
`platform_ai_spend` counter the tenant meter moves. No `usage_events` row is written on any
path in this file, and no tenant's `AiQuota` is read or moved. That is the property a
reader should check first, and `tests/admin_copilot_billing_test.py` states it as an
assertion over both ledgers rather than as this sentence.

## D-22 IS INTACT AND THIS ROUTE IS REACHABLE INSIDE A VIEW-AS SESSION

`copilot:admin` is in `MUTATING_PERMISSIONS` (asking spends real money) AND in
`rbac.IMPERSONATION_PERMITTED_MUTATIONS`, which is argued at that constant: the hazard the
D-22 refusal protects against on `copilot:use` is an operator burning a CLIENT'S allowance,
and this permission has no path to a client's balance at all. What an impersonating operator
still cannot do is CHANGE anything — every write tool refuses inside itself through the same
`MUTATING_PERMISSIONS` membership, asked by `write_tools`' own permission ladder, and
`POST /v1/copilot/confirm` stays refused by the ordinary D-22 line because it declares
`copilot:use` and that permission is not exempted.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Header, Query, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.billing.ai_quota import new_assist_ref
from apps.api.billing.platform_ai import require_platform_ai
from apps.api.compliance.audit import write_audit
from apps.api.copilot import (
    action_log,
    admin_actions,
    admin_memory,
    attachments,
    live_sync,
    memory,
    model_tiers,
    quality,
    run_control,
    service,
    session_run,
    transcript,
    undo,
    write_tools,
)
from apps.api.copilot import prompt as prompt_module
from apps.api.copilot.consent import ADMIN_UNMASKED, consent_out
from apps.api.copilot.context import live_state_block
from apps.api.copilot.identity import ASSISTANT_NAME
from apps.api.copilot.routes import action_out
from apps.api.copilot.schemas import (
    AdminCopilotAskIn,
    CopilotActionPageOut,
    CopilotConfirmIn,
    CopilotConfirmOut,
    CopilotConversationClearedOut,
    CopilotConversationOut,
    CopilotDoneEvent,
    CopilotFact,
    CopilotFillEvent,
    CopilotRunEvent,
    CopilotStopOut,
    CopilotStoppedEvent,
    CopilotTextEvent,
    CopilotTurnIds,
    CopilotUndoOut,
    CopilotVoteIn,
    CopilotVoteOut,
)
from apps.api.copilot.tools import Unmasked
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.rbac import permission_meta
from apps.api.core.settings import get_settings
from apps.api.core.stepup import StepUpGate
from apps.api.crm.assist import ASSIST_FEATURE_ADMIN_COPILOT, meter_platform_assist
from apps.api.db.base import uuid7
from apps.api.db.session import admin_session, untenanted_session

log = get_logger(__name__)

router = APIRouter(prefix="/v1/admin", tags=["copilot"])

#: The door. A module-level `Annotated` alias, which is this repo's idiom for every
#: `*_routes.py` that is not literally named `routes.py` (`ops/config_routes.py`,
#: `admin/holds_routes.py`) — the B008 per-file ignore is scoped to `routes.py` alone, and
#: the alias form is what the rule wants anyway.
#:
#: `realm="admin"` is what keeps a client `owner` out, never the permission
#: (`rbac.ADMIN_REALM_PREFIXES` states this at length): the role table is one flat dict over
#: both realms, so a route under `/v1/admin/` that forgot the realm would be open to every
#: tenant owner whose role happened to hold the string.
AdminCopilotUser = Annotated[Principal, Depends(requires("copilot:admin", realm="admin"))]

_DESCRIPTION = """\
The admin console's own assistant. Answers about the screen the operator is on, about
PLATFORM state (the client roster, the triage board, whether outbound dialling is halted,
whether our telemarketer registration is live, how much of this month's AI budget is
spent), about the ONE account named in `tenant_id` when one is open, and about WHYB Voice's
own runbooks — every one of those by calling a read tool, never from memory.

`tenant_id` is the account whose admin page is open, or null. It scopes the account tools,
the live-state block and memory recall. Inside a view-as session it is ignored in favour of
the impersonated account, which is proven by the grant rather than claimed in a body.

Streams `text/event-stream` with exactly the frames `POST /v1/copilot/ask` documents —
`run`, `thought`, `text`, `fill`, `step`, `proposal`, `action`, `done`, `stopped`, `error`;
`POST /v1/admin/copilot/runs/{run_id}/stop` stops a run. A `proposal` is NOT a
change. The admin realm proposes its OWN platform actions (D-694; today: halting all
outbound calling), confirmed on `POST /v1/admin/copilot/confirm` with the same step-up the
console button asks for, and may answer with `navigate` to open an admin screen. The
client account tools still need an account-scoped identity an admin session does not carry.

**BILLING: this never touches a client's AI allowance.** Operator spend is metered to the
platform's own ledger under the cost name `admin_copilot`. It is still bounded by the
platform-wide AI brake, which pauses this console's assistant exactly as it pauses every
client's.

Requires `copilot:admin` — held by operators and superadmins.\
"""


def _operator_id(principal: Principal) -> UUID:
    """The operator's `admin_users.id`, or a refusal.

    Unreachable through `requires("copilot:admin", realm="admin")`, which resolves it.
    Raised rather than answered with an empty page, because "you have no conversation" is
    a false statement to make to somebody whose conversation we merely failed to look up.
    """
    if principal.user_id is None:  # pragma: no cover - the realm dependency resolves it
        raise ProblemError(
            kind="permission",
            code="copilot_conversation_not_yours",
            title=f"{ASSISTANT_NAME}'s conversation belongs to a person",
            detail="This credential is not an operator, so it has no conversation.",
            remediation=f"Sign in to the operator console and open {ASSISTANT_NAME} there.",
        )
    return principal.user_id


def _error_event(problem: ProblemError) -> ServerSentEvent:
    """A refusal as an SSE frame, carrying the SAME body the error handler would have
    written — `copilot/routes._error_event`'s reason, one problem shape for the platform."""
    return ServerSentEvent(event="error", data=problem.as_problem())


async def _store_question(
    *,
    operator_id: UUID,
    viewing_tenant_id: UUID | None,
    run_started_at: datetime,
    route: str,
    question: str,
    turn_id: UUID,
) -> None:
    """`copilot/routes._store_question` for the operator's table (D-782): before the run,
    its own transaction, and a failure is logged rather than standing between the operator
    and the answer."""
    try:
        async with untenanted_session() as session:
            await transcript.append_turn(
                session,
                realm=transcript.ADMIN,
                turn_id=turn_id,
                owner_id=operator_id,
                tenant_id=viewing_tenant_id,
                run_started_at=run_started_at,
                screen_route=route,
                role="user",
                spoken=question,
            )
    except Exception:
        log.exception(
            "admin_copilot_question_store_failed", extra={"admin_user_id": str(operator_id)}
        )


async def _score_refusal(
    refusal: ProblemError,
    *,
    operator_id: UUID | None,
    viewing_tenant_id: UUID | None,
    turn_id: UUID,
) -> None:
    """`copilot/routes._score_refusal` for the operator's table (D-937)."""
    kind = quality.gate_refusal_of(refusal)
    if kind is None or operator_id is None:
        return
    try:
        async with untenanted_session() as session:
            await quality.record_refusal(
                session,
                realm="admin",
                turn_id=turn_id,
                owner_id=operator_id,
                tenant_id=viewing_tenant_id,
                refusal=kind,
            )
    except Exception:
        log.exception(
            "admin_copilot_quality_refusal_failed", extra={"admin_user_id": str(operator_id)}
        )


async def _viewed_tenant(principal: Principal, claimed: UUID | None) -> UUID | None:
    """Which account is open: the impersonation grant's, else the body's, else none.

    **THE GRANT WINS AND THE TWO ARE NEVER RECONCILED.** `Principal.tenant_id` on an admin
    principal exists only inside a D-22 view-as session, where it was minted by the grant
    route and is audited on every read; the body field is a claim a browser
    composed. Preferring the proven one is the same rule `copilot/routes.py` states about
    `payload.screen` — a caller-composed description is for the prompt and the audit row,
    never for scoping.

    A CLAIMED ID IS VALIDATED, NOT TRUSTED: an id that names no live account is refused
    rather than silently ignored, so an operator whose console sent a stale id gets told
    instead of getting answers about the platform to a question about one client.

    **WHAT THE CLAIM OPENS, STATED PLAINLY BECAUSE THIS DOCSTRING USED TO UNDERSTATE IT.**
    It said the claim "widens nothing — both admin roles hold `admin:tenants` and can read
    any account's page". The permission half is true and the conclusion does not follow.
    `service.realm_read_tools` gives the admin realm a strict SUPERSET — the platform tools
    plus every client read tool — and this id is what scopes their `tenant_session`. So an
    operator holding only `copilot:admin` can ask the assistant about ANY live account's
    leads, campaigns, agents and (through `search_calls`) its redacted transcript windows,
    none of which has an admin-realm route: `/v1/leads` and `/v1/crm/calls` are client-realm
    and an operator reaches them only through a D-22 view-as session, whose start is audited
    and which is audited on every read. The only admin-realm surface over a client's call content is
    `/v1/admin/qa-samples/{id}` (`calls:read`, redacted, sampled calls only).

    THAT IS D-499's DESIGN AND NOT A HOLE THIS FUNCTION OPENED — an operator on a client's
    admin page is meant to be able to ask about that client — but it is a second, lighter
    door to client data beside the audited one, and the audit row is what has to make the
    two distinguishable. `ask_admin_copilot` records `impersonating`, so a `tenant_id` with
    `impersonating: false` IS the "reached by a body claim" case. Anything that widens what
    the account tools return belongs in a decision-log entry, not in this function.
    """
    if principal.tenant_id is not None:
        return principal.tenant_id
    if claimed is None:
        return None
    async with admin_session() as session:
        # `admin_session` is the only session that can see `organizations` across tenants
        # (migration b57e2f9c4a13), and this is the whole of what it is used for here.
        exists = (
            await session.execute(
                text("SELECT 1 FROM organizations WHERE id = :id AND deleted_at IS NULL"),
                {"id": claimed},
            )
        ).first()
    if exists is None:
        raise ProblemError(
            kind="validation",
            code="admin_copilot_unknown_account",
            title="That account could not be found",
            detail=f"{ASSISTANT_NAME} was asked to work inside an account that does not exist.",
            remediation="Reload the page and try again from the account's own screen.",
        )
    return claimed


@router.post(
    "/copilot/ask",
    response_class=EventSourceResponse,
    openapi_extra=permission_meta("copilot:admin"),
    summary="Ask the admin console's assistant — streamed, metered to the platform",
    description=_DESCRIPTION,
)
async def ask_admin_copilot(
    request: Request,
    payload: Annotated[AdminCopilotAskIn, Body()],
    principal: AdminCopilotUser,
) -> AsyncIterator[ServerSentEvent]:
    """SUBJECT → GATE → RUN → METER, with the meter, the audit and the memory in one
    transaction — `copilot/routes.ask_copilot`'s order, on the platform's own money.

    **NO `Depends(db)`**, for that route's reason: a streaming route must not hold a pooled
    Postgres connection across a provider round trip. The gate takes its own short session
    and closes it before the first token; the meter takes another after the last one.

    **THE GATE IS ONE CONDITION, NOT THREE.** `require_ai_assist` refuses on a tenant's
    included allowance, on a wallet at its ceiling and on the platform brake; two of those
    do not exist for an operator. `require_platform_ai` is the third alone, and its refusal
    code is deliberately not the client's — `ai_quota_exceeded` is what opens a wallet
    dialog, and an operator has no wallet to open.

    **NO `Idempotency-Key`**, for `ask_copilot`'s reason: the answer is a stream, and a key
    that could not replay anything would be a claim row and a 409 on an honest retry. The
    `costly` rate-limit profile bounds a double-click.
    """
    tenant_id: UUID | None = None
    #: The files this question names (D-781).
    uploads: tuple[attachments.Upload, ...] = ()
    try:
        # 1. THE SUBJECT'S SIZE. Not its content: the admin console's Pip is never masked
        #    for the model and never asks for consent (D-788, the founder's exemption).
        prompt_module.assert_screen_fits(prompt_module.render_screen(payload))

        tenant_id = await _viewed_tenant(principal, payload.tenant_id)

        # 2. THE GATE, and 2b THE MEMORY, on ONE untenanted session opened and closed here.
        #    Both read platform-scoped tables (`platform_ai_spend`, `admin_copilot_memories`)
        #    which carry no policy, so no tenant GUC is needed to see them and none would
        #    help. `recall` never raises — an operator whose memory query failed gets an
        #    answer without memory, never an error instead of an answer.
        async with untenanted_session() as gate_session:
            # 1b. THE OPERATOR'S FILES FOR THIS QUESTION (D-781), checked before the money.
            if payload.attachments:
                assert principal.user_id is not None
                uploads = await attachments.for_question(
                    gate_session,
                    attachments.ADMIN,
                    owner=principal.user_id,
                    ids=payload.attachments,
                )
            await require_platform_ai(gate_session)
            remembered = (
                await admin_memory.recall(
                    gate_session,
                    admin_user_id=principal.user_id,
                    viewing_tenant_id=tenant_id,
                    question=payload.question,
                )
                if principal.user_id is not None
                else ()
            )
        # The bytes, read into memory for this one call and never written anywhere.
        attached = await attachments.load(uploads)
    except ProblemError as refusal:
        await _score_refusal(
            refusal,
            operator_id=principal.user_id,
            viewing_tenant_id=tenant_id,
            turn_id=payload.turn_ids.answer if payload.turn_ids else uuid7(),
        )
        yield _error_event(refusal)
        return

    # 2c. THE ACCOUNT'S LIVE STATE, when one is open, in its own short session. Empty on a
    #     platform screen, which is what `build_admin_messages` documents as the ordinary
    #     value: `live_state_block` composes a TENANT's business state and there is no
    #     tenant to compose one for. It never raises and never blocks the answer.
    live = await live_state_block(tenant_id) if tenant_id is not None else ""

    # MEMORY REACHES THE MODEL AS A `fact`, which is the seam the client route already
    # established: `facts` is defined as read-only context the browser volunteers and
    # `prompt.py` already fences it. It went through `redact()` on the way IN
    # (`memory.redacted_content` is the only writer): memories stay minimised (D-788).
    if remembered:
        payload = payload.model_copy(
            update={
                "facts": [
                    *payload.facts,
                    CopilotFact(
                        key="remembered",
                        label=memory.REMEMBERED_LABEL,
                        value=memory.render_for_prompt(remembered),
                    ),
                ]
            }
        )

    # 3. THE RUN. The metering key is minted HERE, by the server, per attempt — the same
    #    `new_assist_ref()` both ledgers accept and nothing else, because idempotency is a
    #    switch that turns metering off (D-140).
    ref = new_assist_ref()
    # EVERY SPEND OF THIS RUN — `copilot/routes.py`'s argument, and the platform is the
    # payer that a lost one is charged to. `run_copilot` can emit two: a leg that failed
    # before it streamed anything is re-selected under `provider_unavailable=True`, and the
    # first leg's tokens were paid for whether or not the second answered.
    spends: list[service.CopilotSpend] = []
    #: The turns completed before a disconnect stopped the run short of its `spend` event.
    paid = service.PaidTurns()
    filled: tuple[str, ...] = ()
    proposed: str | None = None
    #: The proposal card as one line, for the transcript when the answer had no text.
    proposal_line = ""
    acted: list[str] = []
    answer_parts: list[str] = []

    # WHICH SIGN-IN RUN THIS ANSWER BELONGS TO (D-540) — the admin realm's own, so an
    # operator's conversation ends with their shift and never leaks into the next one.
    # Read before the model call for `copilot/routes.py`'s reason.
    run_started_at = (
        await session_run.current_run_start(realm="admin", subject_id=principal.user_id)
        if principal.user_id is not None
        else None
    )

    # 4. THE METER, THE AUDIT AND THE MEMORY, in ONE transaction of their own — the record
    #    of a payment that has already happened. Nothing between the run and the meter may
    #    raise: a completed answer is money spent whether or not it was any good.
    #
    # **A CLOSURE, FOR `copilot/routes.py`'s REASON**: there are four ways out of the run
    # and all four owe the ledger the same rows. Straight-line code after the `async for`
    # was reached only by the way out that worked, so a provider that died mid-answer and a
    # browser that closed the tab were both spend the platform ledger never saw.
    metered = False
    recorded = False
    #: Did the run finish on its own? False on a refusal, a provider failure and a
    #: disconnect — the three exits that used to skip the ledger entirely.
    completed = False

    def _answered() -> str:
        """What the operator was shown, in words: an answer that was only a proposal card
        has none of its own, and stored empty its question read as never answered."""
        return "".join(answer_parts) or proposal_line

    async def _store_answer(session: AsyncSession, operator_id: UUID) -> None:
        """The answer, under the id the asking window minted (D-782), and how it went (D-937:
        tool names, ids and timings, never text)."""
        await quality.record_answer(
            session,
            realm="admin",
            turn_id=turn_ids.answer,
            owner_id=operator_id,
            tenant_id=tenant_id,
            capture=capture,
            completed=completed,
        )
        if run_started_at is None:
            return
        await transcript.append_turn(
            session,
            realm=transcript.ADMIN,
            turn_id=turn_ids.answer,
            owner_id=operator_id,
            # The account on screen, which on this table is `viewing_tenant_id`: context,
            # never ownership.
            tenant_id=tenant_id,
            run_started_at=run_started_at,
            screen_route=payload.screen.route,
            role="assistant",
            spoken=_answered(),
        )

    async def _record() -> None:
        """Write this run's platform ledger rows, its audit row and its memory. Once."""
        nonlocal metered, recorded
        if recorded:
            return
        recorded = True
        if (unhanded := paid.outstanding()) is not None:
            spends.append(unhanded)
        if principal.user_id is None:
            return
        if not spends:
            # NOTHING WAS PAID FOR, BUT AN ANSWER MAY STILL HAVE BEEN SHOWN — the identity
            # short-circuit answers from a constant without reaching a provider. The
            # transcript keeps it (the client route's rule): its question is already stored
            # (D-782), and the operator's other windows would otherwise show a question with
            # no answer. The meter, the audit row and the memory still need a spend.
            if _answered():
                async with untenanted_session() as answer_session:
                    await _store_answer(answer_session, principal.user_id)
            return
        async with untenanted_session() as record_session:
            refs = [ref if index == 0 else new_assist_ref() for index in range(len(spends))]
            for spent, spend_ref in zip(spends, refs, strict=True):
                metering = await meter_platform_assist(
                    record_session,
                    admin_user_id=principal.user_id,
                    # CONTEXT, NEVER A PAYER. This is what makes "what did supporting this
                    # client cost us" a query; nothing prices it and no client ledger moves.
                    viewing_tenant_id=tenant_id,
                    ref=spend_ref,
                    result=spent,
                    feature=ASSIST_FEATURE_ADMIN_COPILOT,
                    model=spent.model,
                )
                metered = metered or metering.metered
            last = spends[-1]
            await write_audit(
                record_session,
                action="admin_copilot.ask",
                actor=principal,
                # THE ACCOUNT THE OPERATOR WAS LOOKING AT, so a client's audit trail shows
                # that support work happened on their account and by whom. `None` on a
                # platform screen, which is a platform-level row.
                tenant_id=tenant_id,
                object_type="screen",
                object_id=payload.screen.route,
                ip=client_request_ip(request),
                # Ids, names and COUNTS. No question, no answer, no field value (rule 6).
                # `payer` is stated explicitly rather than left to be inferred from the
                # action name: this row is the operations record of spend that a client did
                # NOT pay for, and the next reader should not have to know which ledger
                # `admin_copilot.ask` writes to in order to read it correctly.
                summary={
                    "realm": "admin",
                    "payer": "platform",
                    "feature": ASSIST_FEATURE_ADMIN_COPILOT,
                    "provider": last.capability.provider,
                    "fallback_reason": last.capability.fallback_reason,
                    "spend_count": len(spends),
                    "completed": completed,
                    "metered": metered,
                    "ref": ref,
                    "filled_field_count": len(filled),
                    # THE TIER 1 ACTIONS THIS ANSWER PERFORMED, as the client route records
                    # them. Each already wrote its own `audit_log` row inside
                    # `run_immediate`'s transaction; this is what the `admin_copilot.ask`
                    # row says about the ANSWER, so a reader of one row can tell that an
                    # operator's question changed something. The count is stated separately
                    # because `redact_mapping` collapses any sequence to "[N items]" on the
                    # way to the log stream.
                    "action_count": len(acted),
                    "actions": sorted(set(acted)),
                    "proposed_tool": proposed,
                    # HOW THIS ACCOUNT WAS REACHED, and it is the field a reviewer needs
                    # first. `tenant_id` set with `impersonating: false` means the account
                    # was named in the request BODY and validated against the directory
                    # (`_viewed_tenant`) rather than proven by an audited impersonation
                    # grant. Both are legitimate; they are not the same
                    # event, and a row that cannot tell them apart cannot be reviewed.
                    "impersonating": principal.impersonating,
                    # How many files the operator attached (D-781); a count, never a name.
                    "attachment_count": sum(1 for upload in uploads if upload.text_of is None),
                },
            )
            await attachments.mark_sent(
                record_session, attachments.ADMIN, ids=[upload.id for upload in uploads]
            )
            # 5. THE MEMORY, after the audit so a memory write can never be what stops an
            #    `audit_log` entry landing, and in the same transaction so a memory of an
            #    answer whose ledger rows rolled back is unreachable.
            # 5a. THE TRANSCRIPT (D-540), before the memory and in the same transaction,
            #     for `copilot/routes.py`'s reason: what the PERSON can scroll goes first,
            #     because a loss between the two should fall on the copy nobody can tell
            #     is missing. The admin table carries no tenant and no retention category
            #     — see `copilot/models.AdminCopilotConversationTurn` — so this thread's
            #     whole clock is the operator's own 8-hour absolute session bound.
            #     The question was stored before the run (D-782); this is the answer.
            await _store_answer(record_session, principal.user_id)
            await admin_memory.remember_exchange(
                record_session,
                admin_user_id=principal.user_id,
                viewing_tenant_id=tenant_id,
                screen_route=payload.screen.route,
                question=payload.question,
                answer=_answered(),
                meta={
                    "realm": "admin",
                    "provider": last.capability.provider,
                    "filled_field_count": len(filled),
                },
            )

    # THE QUESTION NOW, THE ANSWER IN `_record` (D-782), as on the client route: every
    # window this operator has open sees the question and that Pip is answering it.
    turn_ids = payload.turn_ids or CopilotTurnIds(question=uuid7(), answer=uuid7())
    operator = principal.user_id
    syncs = operator is not None and run_started_at is not None
    if operator is not None and run_started_at is not None:
        await _store_question(
            operator_id=operator,
            viewing_tenant_id=tenant_id,
            run_started_at=run_started_at,
            route=payload.screen.route,
            question=attachments.transcript_question(payload.question, uploads),
            turn_id=turn_ids.question,
        )
        await live_sync.answer_started("admin", operator, turn_ids.answer, account=None)

    async def _finish() -> None:
        try:
            await _record()
        finally:
            if syncs and operator is not None:
                await live_sync.answer_settled("admin", operator, turn_ids.answer, account=None)

    # The scores' clock starts here, once the question is admitted (D-937).
    capture = quality.AnswerCapture()
    # The run's Stop switch, as on the client route (`run_control`).
    run = run_control.RunControl(
        owner=run_control.owner_of(principal), run_id=uuid7(), tenant_id=tenant_id
    )
    try:
        await run.open()
        yield ServerSentEvent(
            event="run", data=CopilotRunEvent(run_id=run.run_id, started_at=run.started_at)
        )
        async for event in service.run_copilot(
            payload,
            control=run,
            # THE CONSOLE TIER, never the viewed account's model (D-694): an operator's
            # question runs on the platform's own assistant model, chosen by the same
            # deterministic rule as the client's (`model_tiers.route_tier`), and is priced
            # off that model on the platform ledger.
            tenant_leg=model_tiers.tier_leg(model_tiers.route_tier(payload.question)),
            allow_azure=get_settings().copilot_azure_fallback,
            attached=attached,
            paid=paid,
            # `require_platform_ai` RAISES at the brake, so this is False on every path that
            # reaches here. Written as the read so the caller stays correct if the gate ever
            # learns to answer instead of raise.
            quota_exhausted=False,
            realm="admin",
            # WHO IS ASKING, for the read tools. The tenant is what scopes the RLS session
            # each ACCOUNT tool opens for itself; `None` is a real value here and the
            # account tools refuse with a sentence saying no account is open. The role is
            # what `tools.run_read_tool` judges the tool's own permission against — the
            # platform tools declare `admin:tenants`, which no client role holds.
            tool_context=service.ToolContext(
                tenant_id=tenant_id,
                role=principal.role,
                # Never masked (D-788): a raw transcript read is audited under this operator.
                unmasked=Unmasked(actor=principal, ip=client_request_ip(request)),
            ),
            live=live,
            # THE VERIFIED PRINCIPAL, passed whole — the loop narrows it to a `ToolActor`
            # itself (`write_tools.actor_for`, the one place that narrowing happens) and
            # `write_audit` names the actor from it. Never from the body: `payload.screen`
            # is a caller-composed description used for the prompt and the audit row and
            # for nothing else.
            #
            # The CLIENT write tools are not offered in this realm (D-816, `tool_array`):
            # with no tenant `actor_for` refuses, and inside a view-as session
            # `assistant_closed_to` refuses, so none of them could ever run here. The admin
            # realm's own actions (`admin_actions.py`) run as this principal.
            principal=principal,
            # WHAT MAKES AN ACTION'S IDEMPOTENCY KEY STABLE ACROSS A RETRY: the question and
            # the replayed history, never the metering `ref` (minted per attempt, so a retry
            # gets a new one and the guard protects nothing). Composed here because this is
            # the layer that has the request.
            seed=write_tools.conversation_seed(
                payload.question, [turn.content for turn in payload.history]
            ),
            ip=client_request_ip(request),
        ):
            capture.observe(event)
            if event.text is not None:
                answer_parts.append(event.text)
                yield ServerSentEvent(event="text", data=CopilotTextEvent(delta=event.text))
            if event.fill is not None:
                filled = tuple(item.field_id for item in event.fill)
                yield ServerSentEvent(event="fill", data=CopilotFillEvent(items=list(event.fill)))
            if event.proposal is not None:
                proposed = event.proposal.tool
                proposal_line = f"{event.proposal.title}. {event.proposal.summary}".strip()
                yield ServerSentEvent(event="proposal", data=event.proposal)
            if event.step is not None:
                # FORWARDED, AND THIS ROUTE USED TO DROP IT. `service.run_copilot` emits a
                # `step` frame per tool call on both realms; consuming the event and
                # yielding nothing meant an operator watched a spinner while the assistant
                # ran four platform lookups. Observational only — nothing downstream reads
                # one — and never logged or stored, because it carries a bounded preview of
                # a tool's arguments and result (hard rule 6).
                yield ServerSentEvent(event="step", data=event.step)
            if event.action is not None:
                # THE RECEIPT FOR A TIER 1 ACTION, AND DROPPING IT WAS THE SERIOUS HALF.
                # It is unreachable today — `actor_for` refuses a principal with no tenant,
                # and inside a view-as session every action permission is in
                # `MUTATING_PERMISSIONS`, which D-22 refuses — so nothing has been silently
                # applied. But `run_immediate` writes the change and its `audit_log` row
                # before this loop sees the event, so the day that ladder admits an
                # operator, the drop would have been a change made with no receipt on the
                # screen of the person who caused it. Wiring it now costs two lines; a
                # half-wired seam that only fails after somebody else's change is the
                # defect class CLAUDE.md names.
                acted.append(event.action.tool)
                yield ServerSentEvent(event="action", data=event.action)
            if event.navigate is not None:
                # THE ADMIN REALM CAN OPEN ITS OWN SCREENS (D-694). The route is a constant
                # from `admin_screens.ADMIN_SCREENS`; the browser checks it against its own
                # sidebar list before it moves.
                yield ServerSentEvent(event="navigate", data=event.navigate)
            if event.chart is not None:
                # A chart or table drawn in the panel (D-934): data, never markup.
                yield ServerSentEvent(event="chart", data=event.chart)
            if event.thought is not None:
                # The Thinking line: shown, never accumulated, stored or logged.
                yield ServerSentEvent(event="thought", data=event.thought)
            if event.draft is not None:
                yield ServerSentEvent(event="draft", data=event.draft)
            if event.spend is not None:
                spends.append(event.spend)
        # An answer that only filled fields still says so in words, as on the client route.
        if not _answered().strip():
            labels = {field.id: field.label for field in payload.fields}
            said = service.silent_answer_line(
                fields=[labels.get(field_id, field_id) for field_id in filled], actions=()
            )
            if said:
                answer_parts.append(said)
                yield ServerSentEvent(event="text", data=CopilotTextEvent(delta=said))
        completed = True
    except service.RunStoppedError:
        # Stop, as on the client route: metered, kept, drafts cancelled, `stopped` last.
        await _record()
        await run.cancel_drafts()
        yield ServerSentEvent(event="stopped", data=CopilotStoppedEvent(reason="person"))
        return
    except ProblemError as refusal:
        # The selector refused before a request was made, so `spends` is empty and `_record`
        # writes nothing — checked rather than asserted, for the client route's reason.
        await _record()
        yield _error_event(refusal)
        return
    except Exception as failure:
        # A PROVIDER THAT DIED MID-ANSWER IS SPEND. Ids only (hard rule 6). This arm used to
        # return before the meter, so tokens the platform had already paid for landed in no
        # `platform_ai_usage` row and moved no `platform_ai_spend` counter — which is the
        # brake going blind, on the surface the brake exists to protect.
        log.exception(
            "admin_copilot_stream_failed",
            extra={"admin_user_id": str(principal.user_id), "ref": ref},
        )
        await _record()
        yield _error_event(service.interrupted_problem(failure))
        return
    finally:
        # THE OPERATOR CLOSED THE TAB. `sse-starlette` `aclose()`s this generator and every
        # arm above is skipped, so an abandoned turn was spend nobody recorded. Shielded
        # because the disconnect usually arrives as a cancellation of the task this runs in,
        # and an unshielded await would be cancelled inside the transaction — the one place
        # a partial write is worse than none. Not a guarantee (a loop already tearing down
        # still loses it), which is why the failure is LOGGED rather than swallowed.
        try:
            await asyncio.shield(_finish())
        except Exception:
            log.exception(
                "admin_copilot_meter_failed", extra={"admin_user_id": str(principal.user_id)}
            )
        finally:
            await asyncio.shield(run.close())

    yield ServerSentEvent(
        event="done",
        data=CopilotDoneEvent(
            # THE LEG THAT ACTUALLY ANSWERED, which is the LAST spend: a run that fell back
            # to Sarvam owes the operator that disclosure.
            disclosure=(service.disclosure_for(spends[-1].capability) if spends else None),
            metered=metered,
        ),
    )


@router.post(
    "/copilot/runs/{run_id}/stop",
    response_model=CopilotStopOut,
    status_code=202,
    openapi_extra=permission_meta("copilot:admin"),
    summary="Stop an admin assistant answer that is still running",
    description=(
        "The admin twin of `POST /v1/copilot/runs/{run_id}/stop`: the answer's stream ends "
        "with `event: stopped`. Always `202` with the same body, whatever the id; only the "
        "operator who asked can stop a run."
    ),
)
async def stop_admin_copilot_run(run_id: UUID, principal: AdminCopilotUser) -> CopilotStopOut:
    await run_control.request_stop(run_id, owner=run_control.owner_of(principal))
    return CopilotStopOut(run_id=run_id)


@router.get(
    "/copilot/conversation",
    response_model=CopilotConversationOut,
    openapi_extra=permission_meta("copilot:admin"),
    summary="The operator's own conversation with the admin assistant — durable, paged",
)
async def load_admin_copilot_conversation(
    principal: AdminCopilotUser,
    limit: Annotated[int, Query(ge=1, le=transcript.PAGE_MAX)] = transcript.PAGE_DEFAULT,
    before: Annotated[str | None, Query()] = None,
) -> CopilotConversationOut:
    """One page of this operator's live conversation (D-540).

    `untenanted_session`, and it is the correct one rather than a convenient one:
    `admin_copilot_conversation_turns` carries no `tenant_id` and no policy (these are the
    platform's own rows — `db/registry.py` holds the standing justification), so there is
    no tenant to scope to and `admin_session` would widen `organizations` for no reason.
    The `admin_user_id` predicate is the whole of the scoping, exactly as on
    `admin_copilot_memories`.

    The thread is NOT scoped on the account the operator happens to be viewing. It is one
    conversation and it follows them across screens — which is the founder's decision 3
    (the screen is recorded per message) applied to a console where "the screen" includes
    "whose account". `viewing_tenant_id` is on every row, so the provenance of a turn is
    recoverable; what is not on offer is a separate thread per client, which would change
    underneath an operator the moment the assistant moved them.
    """
    operator = _operator_id(principal)
    run_started_at = await session_run.current_run_start(realm="admin", subject_id=operator)
    # The admin console's Pip never asks (D-788).
    consent = consent_out(ADMIN_UNMASKED, can_accept=False)
    if run_started_at is None:
        return CopilotConversationOut(
            turns=[],
            has_more=False,
            uploads_available=attachments.uploads_available(),
            consent=consent,
        )
    async with untenanted_session() as session:
        page = await transcript.load(
            session,
            realm=transcript.ADMIN,
            owner_id=operator,
            run_started_at=run_started_at,
            limit=limit,
            before=transcript.turn_cursor(before),
        )
        votes = await quality.votes_for(
            session,
            realm="admin",
            owner_id=operator,
            turn_ids=[turn.id for turn in page.turns if turn.role == "assistant"],
        )
    return transcript.conversation_out(
        page,
        uploads_available=attachments.uploads_available(),
        consent=consent,
        answering=await live_sync.is_answering("admin", operator, account=None),
        votes=votes,
    )


@router.delete(
    "/copilot/conversation",
    response_model=CopilotConversationClearedOut,
    openapi_extra=permission_meta("copilot:admin"),
    summary="Start again — forget this operator's assistant conversation",
)
async def clear_admin_copilot_conversation(
    request: Request,
    principal: AdminCopilotUser,
) -> CopilotConversationClearedOut:
    """Forget this operator's whole conversation.

    ⚠ **IT WRITES AN AUDIT ROW, AND THE EARLIER ARGUMENT FOR NOT WRITING ONE IS
    WITHDRAWN.** That argument — "what is audited is every answer and every change, not a
    person clearing a panel" — is true as far as it goes: every `admin_copilot.ask` row
    survives this, so the RECORD of what an operator asked is untouched and clearing the
    panel destroys only a convenience copy.

    It is still the wrong call here, for a reason outside this route. SEC-COMP §5's
    invariant is that EVERY admin-realm mutation writes an audit row, and
    `tests/admin_read_audit_test._NOT_AN_AUDITED_MUTATION` — the register of sanctioned
    exceptions — is **empty**. Exempting this would have opened that register for the
    first time, and a register that exists gets used: the next reader with a mutation that
    feels minor now has a precedent instead of an absolute. An invariant with no exceptions
    is worth more than this row costs, and this row costs one INSERT on a rare operator
    action.

    Ids and a COUNT only, no content (hard rule 6): the turns being destroyed are the
    operator's own words and an assistant's answers, and the point of the row is that the
    clearing happened, by whom and how much — never what was said.
    """
    operator = _operator_id(principal)
    async with untenanted_session() as session:
        cleared = await transcript.clear(session, realm=transcript.ADMIN, owner_id=operator)
        await attachments.clear_owner(session, attachments.ADMIN, owner=operator)
        await write_audit(
            session,
            action="admin_copilot.conversation_cleared",
            actor=principal,
            # PLATFORM-LEVEL, not a tenant's: an operator's assistant panel belongs to no
            # client, and attributing it to whichever account happened to be open would put
            # a row in that client's trail for something that was not about them.
            tenant_id=None,
            object_type="admin_copilot_conversation",
            object_id=str(operator),
            ip=client_request_ip(request),
            summary={"turns_cleared": cleared},
        )
    # After the commit, so the operator's other windows re-read an empty conversation.
    await live_sync.conversation_changed("admin", operator)
    return CopilotConversationClearedOut(cleared=cleared)


@router.put(
    "/copilot/turns/{turn_id}/vote",
    response_model=CopilotVoteOut,
    openapi_extra=permission_meta("copilot:admin"),
    summary=f"Rate one of the admin {ASSISTANT_NAME}'s answers — thumbs up, down, or take it back",
)
async def vote_admin_copilot_answer(
    turn_id: UUID,
    payload: Annotated[CopilotVoteIn, Body()],
    request: Request,
    principal: AdminCopilotUser,
) -> CopilotVoteOut:
    """`copilot/routes.vote_copilot_answer` for the operator's own answers (D-937).

    It writes an audit row, for the invariant `clear_admin_copilot_conversation` states:
    every admin-realm mutation does. The vote and the reason word only, never the note.
    """
    operator = _operator_id(principal)
    async with untenanted_session() as session:
        stored = await quality.record_vote(
            session,
            realm="admin",
            turn_id=turn_id,
            owner_id=operator,
            vote=payload.vote,
            reason=payload.reason,
            note=payload.note,
        )
        await write_audit(
            session,
            action="admin_copilot.answer_rated",
            actor=principal,
            tenant_id=None,
            object_type="admin_copilot_answer",
            object_id=str(turn_id),
            ip=client_request_ip(request),
            summary={"vote": stored.vote, "reason": stored.reason},
        )
    await live_sync.conversation_changed("admin", operator)
    return CopilotVoteOut(turn_id=str(turn_id), vote=stored.vote, vote_reason=stored.reason)


#: `copilot:admin` at the door, as on the ask route. The ACTION's own permission is checked
#: inside (`admin_actions.confirm_admin`), against the console button's.
AdminConfirmUser = Annotated[Principal, Depends(requires("copilot:admin", realm="admin"))]


@router.post(
    "/copilot/confirm",
    response_model=CopilotConfirmOut,
    openapi_extra=permission_meta("copilot:admin"),
    summary="Do the platform change the admin assistant proposed — step-up confirmed",
    description=(
        "Post back the `token` from an admin `event: proposal` frame, unchanged. When the "
        "proposal carries `confirm_action`, send it as `X-Confirm-Action` and have a fresh "
        "second factor — the same step-up the console's own button asks for. A token works "
        "once, for the operator it was minted for, for five minutes. Every change writes an "
        "audit row naming the operator."
    ),
)
async def confirm_admin_copilot_proposal(
    payload: Annotated[CopilotConfirmIn, Body()],
    request: Request,
    # Resolved BEFORE the handler body, so the freshness read never happens inside an open
    # transaction — `core/stepup.py` on `max_overflow=0`.
    step_up: StepUpGate,
    principal: AdminConfirmUser,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> CopilotConfirmOut:
    """The admin realm's human-in-the-loop door (D-694)."""
    async with untenanted_session() as session:
        return await admin_actions.confirm_admin(
            session,
            payload.token,
            principal=principal,
            # THE BUTTON'S STEP-UP, demanded here where the gate is declared: the action's
            # confirmation string is only known once the token is verified, so the confirm
            # door calls back into this before it burns the token or executes anything.
            require_step_up=lambda action: step_up.require(x_confirm_action, action),
            ip=client_request_ip(request),
        )


@router.get(
    "/copilot/actions",
    response_model=CopilotActionPageOut,
    openapi_extra=permission_meta("copilot:admin"),
    summary="What the admin assistant did for you — newest first",
)
async def list_admin_copilot_actions(
    principal: AdminCopilotUser,
    limit: Annotated[int, Query(ge=1, le=action_log.PAGE_MAX)] = action_log.PAGE_DEFAULT,
    before: Annotated[datetime | None, Query()] = None,
) -> CopilotActionPageOut:
    operator = _operator_id(principal)
    async with untenanted_session() as session:
        rows, has_more = await action_log.list_actions(
            session, realm="admin", actor_id=operator, limit=limit, before=before
        )
    return CopilotActionPageOut(
        actions=[action_out(row, realm="admin") for row in rows], has_more=has_more
    )


def undo_confirmation(action_id: UUID) -> str:
    """The `X-Confirm-Action` for undoing one admin assistant action (D-731)."""
    return f"undo_copilot_action:{action_id}"


@router.post(
    "/copilot/actions/{action_id}/undo",
    response_model=CopilotUndoOut,
    openapi_extra=permission_meta("copilot:admin"),
    summary="Undo something the admin assistant did",
)
async def undo_admin_copilot_action(
    action_id: UUID,
    request: Request,
    principal: AdminCopilotUser,
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> CopilotUndoOut:
    """The admin twin of `POST /v1/copilot/actions/{id}/undo`. Every admin action is
    confirm-tier today, so this answers `409 copilot_action_not_undoable` for each of them —
    and `404` for an id that is not this operator's — and is where a reversible admin action
    lands without a second mechanism. Step-up (D-731): an undo is itself a platform change,
    and it takes the same second factor the change it reverses did."""
    del request
    step_up.require(x_confirm_action, undo_confirmation(action_id))
    _operator_id(principal)
    async with untenanted_session() as session:
        return await undo.undo_admin_action(session, action_id, principal=principal)


__all__ = ["router"]
