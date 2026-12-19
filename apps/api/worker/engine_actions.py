"""`/v1/worker/engine-actions/{engine}/{tool}` — in-call tools reached as requests from the
engine running the call.

On every engine the agent calls our opt-out, call-back, call-back cancel, hand-over and
knowledge search, and the client's own actions, at one address (`reliability/engine_actions.py`
registers them). The write each one makes is in `worker/in_call_tools.py`: every route below
ends in one of its `*_for` functions, so there is one implementation of "add this caller to
the DNC list" and one of "book this call-back".

THE ENGINE IN THE PATH IS THE ONE THE CALL IS ON, which need not be the one selected: a call
that was running when an operator switched engines keeps its tools to its end (D-1097), and so
does one on an agent whose route has since been retired. What ends that is the call ending.

AUTHENTICATION, before anything is parsed. The action carries `X-Agent-Secret`, a value we
minted per vendor agent and hold sealed on its `engine_agent_routes` row. The url names the
vendor agent (`?agent=`), which selects the secret; the header is compared in constant
time. Unknown agent, a retired route with no call named, no secret held and a wrong header all
answer the same 401.

WHICH CALL. The engine names it, never the caller:

* Bolna fills the body's `call_id` and puts the running call's own id over whatever the model
  wrote (`engine/bolna_actions`).
* Our own loop sends the `X-Call-Id` header, the body's `call_id`, or both.

So a call is identified when:

1. the per-agent secret proves the request comes from this vendor agent's action;
2. the request names a call, and where it does so twice the two agree; and
3. the engine says that call is on THIS vendor agent and still ringing or connected
   (`in_call_client(engine).call`) — so one agent's secret cannot act on another agent's call,
   and a replayed request cannot act on a call that has ended.

The number written to the DNC list or rung back is the VENDOR's record of who is on the
line (`phone` on the call), never anything the model or the caller said.

The call row: an outbound call is ours already (matched by `engine_call_id`, or by the
`reference` we sent, which is our `calls.id`); an inbound one has no row until its results
arrive, so a minimal `in_progress` row is inserted under the vendor's call id, which the
post-call upsert (`workers/pipeline._upsert_call_row`, `ON CONFLICT (engine_call_id)`)
then completes rather than duplicates.

ONCE PER CALL. A turn the platform re-runs on its backup model can call the same tool again
(`reliability/in_call_once.py`), so each tool runs once per call and per
`MEANINGFUL_ARGUMENTS`; a repeat answers with the first answer.

RESPONSES are the smallest object the agent can act on — `status`, `say`, and the booked
time on a call-back — because what an action returns may be read aloud. "No such call" and
"number does not match" are one answer. HARD RULE 6: ids, states and outcome words in logs;
never the number, never the caller's words.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import secrets
from dataclasses import dataclass, replace
from typing import Annotated, Any, Final, cast
from uuid import UUID

from fastapi import APIRouter, Path, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.config import EngineName, source_addresses
from whyb_shared.worker_api import (
    MAX_IDENTIFIER,
    MAX_TOOL_TEXT,
    CallbackBookIn,
    CallbackCancelIn,
    CallerIdentityIn,
    HandoffToolIn,
    OptOutToolIn,
)

from apps.api.actions.execution import CallFacts
from apps.api.actions.in_call import NOT_AVAILABLE_SAY, run_in_call_action
from apps.api.core.alerting import alert
from apps.api.core.auth import client_request_ip
from apps.api.core.envelope import envelope_from_row
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine.in_call_actions import (
    CALL_ID_FIELD,
    CALL_ID_HEADER,
    SECRET_HEADER,
    LiveCall,
)
from apps.api.engine.in_call_client import InCallClient, in_call_client
from apps.api.forwarding.service import published_numbers
from apps.api.forwarding.testing import classify_caller
from apps.api.ingest.service import normalize_phone
from apps.api.reliability.engine_actions import (
    ACTION_ENGINES,
    ACTIONS_PATH,
    CALLBACK,
    CALLBACK_CANCEL,
    CLIENT_LEAF,
    HANDOFF,
    KNOWLEDGE,
    OPT_OUT,
    open_action_secret,
)
from apps.api.reliability.in_call_once import Family, once_per_call
from apps.api.worker.in_call_knowledge import search_knowledge
from apps.api.worker.in_call_tools import (
    CallLocator,
    ToolCall,
    book_callback_for,
    cancel_callback_for,
    record_opt_out_for,
    request_handoff_unplaced,
)

log = get_logger(__name__)

router = APIRouter(prefix=ACTIONS_PATH, tags=["engine-actions"])

_REF_MAX: Final = 128
#: The largest body an action of ours can produce: six bounded strings in a JSON object.
_BODY_MAX: Final = 8 * 1024
_TOOLS: Final = frozenset({OPT_OUT, CALLBACK, CALLBACK_CANCEL, HANDOFF, KNOWLEDGE})
#: A secret no route holds, compared against when there is nothing to compare, so an
#: unknown agent costs the same comparison as a known one.
_DECOY: Final = secrets.token_urlsafe(32)

_UNAUTHORISED: Final = {"error": "unauthorised"}

NOT_MATCHED_SAY: Final = (
    "Nothing was done: this call could not be found. Do NOT tell the caller it is done. "
    "Apologise and tell them it could not be done on this call."
)

UNAVAILABLE_SAY: Final = (
    "Nothing was done: the system could not be reached just now. Do NOT tell the caller "
    "it is done. Apologise and tell them it could not be done on this call."
)


@dataclass(frozen=True, slots=True)
class ActionRoute:
    tenant_id: UUID
    agent_id: UUID
    #: The holder the route names besides the agent (D-997, D-1003): the call a live action
    #: acts on is stamped with it, as intake stamps it after the call.
    inbound_line_id: UUID | None = None
    campaign_id: UUID | None = None
    #: False once the agent was unpublished or moved to another engine. A call it is still on
    #: may act; nothing else may.
    active: bool = True


class _CallNotMatchedError(Exception):
    """The live call could not be tied to a row of ours; answered as `caller_not_matched`."""


async def _route_if_authentic(
    engine: str, engine_agent_ref: str, presented: str | None
) -> ActionRoute | None:
    """The route this request may act for, or None. Constant-time in every branch."""
    row = None
    if engine in ACTION_ENGINES:
        async with untenanted_session() as session:
            row = (
                await session.execute(
                    text(
                        "SELECT tenant_id, agent_id, action_secret_ciphertext, "
                        "action_secret_nonce, action_secret_dek_wrapped, "
                        "action_secret_dek_nonce, action_secret_kek_version, "
                        "inbound_line_id, campaign_id, active "
                        "FROM engine_agent_routes "
                        "WHERE engine = :engine AND engine_agent_ref = :ref"
                    ),
                    {"engine": engine, "ref": engine_agent_ref},
                )
            ).first()
    expected: str | None = None
    if row is not None:
        envelope = envelope_from_row(tuple(row[2:7]))
        if envelope is not None:
            expected = open_action_secret(
                envelope, engine=engine, engine_agent_ref=engine_agent_ref
            )
    matched = hmac.compare_digest(
        (presented or "").encode(), (expected if expected is not None else _DECOY).encode()
    )
    if not matched or expected is None or row is None:
        return None
    return ActionRoute(
        tenant_id=UUID(str(row[0])),
        agent_id=UUID(str(row[1])),
        inbound_line_id=UUID(str(row[7])) if row[7] is not None else None,
        campaign_id=UUID(str(row[8])) if row[8] is not None else None,
        active=bool(row[9]),
    )


def _arguments(raw: bytes) -> dict[str, str] | None:
    """The filled body template as strings. A placeholder the vendor left unfilled, or an
    empty value, is absent — the substitution of an optional parameter the model did not
    fill is UNVERIFIED (no page says whether it is "" or the literal `{{name}}`)."""
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    out: dict[str, str] = {}
    for key, value in data.items():
        if not isinstance(key, str) or not isinstance(value, str | int | float | bool):
            continue
        word = str(value).strip()
        if not word or (word.startswith("{{") and word.endswith("}}")):
            continue
        out[key] = word
    return out


def _clip(value: str | None, limit: int) -> str | None:
    return value[:limit] if value else None


def _yes(value: str | None) -> bool:
    """The narrow parse of `confirmed`: yes or true only."""
    return (value or "").strip().lower() in {"yes", "true"}


def _callback_request(args: dict[str, str], caller: CallerIdentityIn) -> CallbackBookIn:
    return CallbackBookIn(
        callback_date=_clip(args.get("callback_date"), MAX_IDENTIFIER),
        callback_time=_clip(args.get("callback_time"), MAX_IDENTIFIER),
        confirmed=_yes(args.get("confirmed")),
        note=_clip(args.get("note"), MAX_TOOL_TEXT),
        language=_clip(args.get("language"), 8),
        caller=caller,
    )


def _action_sources(engine: str) -> frozenset[str]:
    """The addresses an engine says its action requests come from; empty when it names none.
    Bolna's are the ones its webhooks come from (`tool-calling/custom-function-calls.md`,
    "Source IP whitelist")."""
    return source_addresses(get_settings(), engine)


def note_action_source(request: Request, engine: str, route: ActionRoute) -> None:
    """A SOFT check of where an authenticated action came from (D-743). The per-agent secret
    is the credential, so another address is served anyway and raises one alarm per episode:
    refusing it would let a vendor renumbering silently stop bookings. The address is the
    edge's (`client_request_ip`, never a raw X-Forwarded-For); when none is vouched for,
    nothing is compared."""
    allowed = _action_sources(engine)
    seen = client_request_ip(request)
    if not allowed or seen is None or seen in allowed:
        return
    alert(
        "ROUTE_HANDLER",
        "engine_action_source_unexpected",
        detail=(
            f"an in-call action with a valid agent secret came from an address not on the "
            f"list we hold for this platform (engine={engine}). It was served. If the "
            "platform has moved, add the new address in the ops console; if not, rotate the "
            "agent's secret by republishing it."
        ),
        episode=f"{engine}_action_source",
        agent_id=str(route.agent_id),
    )


def _note_source_of_work(
    request: Request, engine: str, route: ActionRoute, args: dict[str, str]
) -> None:
    """Not of an empty request, which does nothing: our own probe of an engine that has no test of
    a tool is one, and comes from our own server (`bolna_actions.test`)."""
    if args or request.headers.get(CALL_ID_HEADER):
        note_action_source(request, engine, route)


def named_call_id(header: str | None, body_call_id: str | None) -> str | None:
    """The call the platform says this action came from, or None when it names none or
    names two. The body's `call_id` is empty outside a call and absent from an older
    template."""
    header_id = (header or "").strip()[:_REF_MAX] or None
    body_id = (body_call_id or "").strip()[:_REF_MAX] or None
    if header_id is None:
        return body_id
    if body_id is not None and body_id != header_id:
        return None
    return header_id


#: How long the read of the live call may take. This read comes BEFORE the work: a client
#: action then has `actions/in_call.IN_CALL_BUDGET_S` (6 s) and a repeat waits
#: `in_call_once.WAIT_S` (6 s). The vendor client's own bound is `REQUEST_TIMEOUT_S` (10 s) plus
#: a 429 retry ladder, so without this a slow vendor alone spends the whole ten seconds and the
#: caller hears the platform's failure instead of our honest `unavailable`.
LIVE_CALL_BUDGET_S: Final = 2.0


def _live_call_slow() -> ProblemError:
    return ProblemError(
        kind="dependency",
        code="engine_live_call_slow",
        title="The voice platform did not say which call this is in time",
        detail="Nothing was done.",
    )


async def resolve_live_call(
    client: InCallClient, engine_agent_ref: str, call_id: str | None
) -> LiveCall | None:
    """The call `call_id` names, when it is live on THIS vendor agent; else None. Raises
    `ProblemError` when the platform cannot say inside `LIVE_CALL_BUDGET_S`."""
    if call_id is None:
        return None
    try:
        async with asyncio.timeout(LIVE_CALL_BUDGET_S):
            call = await client.call(engine_agent_ref, call_id)
    except TimeoutError:
        raise _live_call_slow() from None
    if call is None or call.agent_ref != engine_agent_ref or not call.live:
        return None
    if call.direction == "inbound" and call.phone and normalize_phone(call.phone) is None:
        # A withheld caller the platform names with a word ("anonymous") or a short code: still
        # a call, with no number to act on.
        return replace(call, phone=None)
    return call


_CALL_COLUMNS: Final = "id, agent_id, direction, from_e164, to_e164, caller_id_hidden"


async def _tool_call(session: AsyncSession, row: Any) -> ToolCall:
    """The row as a `ToolCall`. An inbound call is hidden when the network showed one of the
    client's published numbers (D-746): the pipeline marks the row only after the call, so
    while it is live the number is classified here, by the rule the pipeline uses."""
    direction = str(row[2])
    hidden = bool(row[5])
    if direction == "inbound" and not hidden and row[3]:
        published = await published_numbers(session)
        hidden = classify_caller(str(row[3]), published=published) == "business_number_shown"
    return ToolCall(
        id=UUID(str(row[0])),
        agent_id=UUID(str(row[1])),
        direction=direction,
        from_e164=row[3],
        to_e164=row[4],
        caller_hidden=hidden,
    )


def _who_is_on(live: LiveCall | None) -> str | None:
    """The other party's number as we may use it. None on a call that came in with no number
    shown, which is still a call: the tools say what cannot be done for such a caller. Raises
    `_CallNotMatchedError` when there is no live call, or one we placed that names nobody."""
    phone = normalize_phone(live.phone) if live is not None and live.phone else None
    if live is None or (phone is None and (live.phone or live.direction != "inbound")):
        raise _CallNotMatchedError
    return phone


def call_locator(route: ActionRoute, live: LiveCall, phone_e164: str | None) -> CallLocator:
    """The `worker/in_call_tools.CallLocator` for a live vendor call, run in the tool's own
    session."""

    async def locate(session: AsyncSession) -> ToolCall:
        row = (
            await session.execute(
                text(f"SELECT {_CALL_COLUMNS} FROM calls WHERE engine_call_id = :ecid"),
                {"ecid": live.engine_call_id},
            )
        ).first()
        if row is None and live.direction == "outbound" and live.reference:
            try:
                ours = UUID(live.reference)
            except ValueError:
                ours = None
            if ours is not None:
                row = (
                    await session.execute(
                        text(
                            f"SELECT {_CALL_COLUMNS} FROM calls "
                            "WHERE id = :id AND direction = 'outbound'"
                        ),
                        {"id": ours},
                    )
                ).first()
        if row is None and live.direction == "inbound":
            await session.execute(
                text(
                    "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, "
                    "from_e164, inbound_line_id, status, created_at, updated_at) VALUES (:id, "
                    ":tid, :aid, :ecid, 'inbound', :from_e, :line, 'in_progress', now(), now()) "
                    "ON CONFLICT (engine_call_id) DO NOTHING"
                ),
                {
                    "id": uuid7(),
                    "tid": route.tenant_id,
                    "aid": route.agent_id,
                    "line": route.inbound_line_id,
                    "ecid": live.engine_call_id,
                    "from_e": phone_e164,
                },
            )
            row = (
                await session.execute(
                    text(f"SELECT {_CALL_COLUMNS} FROM calls WHERE engine_call_id = :ecid"),
                    {"ecid": live.engine_call_id},
                )
            ).first()
        # RLS already confines the read to the route's tenant; the agent must match too,
        # or one agent's secret could act on another agent's call in the same account.
        if row is None or UUID(str(row[1])) != route.agent_id:
            raise _CallNotMatchedError
        if route.campaign_id is not None:
            # A call its campaign's own engine agent placed belongs to that campaign (D-1003),
            # unless it is a test call, which is kept out of its results.
            await session.execute(
                text(
                    "UPDATE calls SET campaign_id = :camp WHERE id = :id "
                    "AND campaign_id IS NULL AND NOT trial_call AND NOT paid_test_call"
                ),
                {"camp": route.campaign_id, "id": row[0]},
            )
        return await _tool_call(session, row)

    return locate


async def _line_switched_off(session: AsyncSession, *, line_id: UUID, name: str) -> bool:
    """Did the inbound line whose engine agent took the call switch the action `name` off?"""
    return bool(
        (
            await session.execute(
                text(
                    "SELECT CAST(:name AS text) = ANY(actions_off) FROM inbound_lines "
                    "WHERE id = :lid"
                ),
                {"name": name, "lid": line_id},
            )
        ).scalar()
    )


def _body(status: str, say: str, **extra: str | None) -> dict[str, Any]:
    return {"status": status, "say": say, **{k: v for k, v in extra.items() if v}}


def _answer(status: str, say: str, **extra: str | None) -> JSONResponse:
    return JSONResponse(_body(status, say, **extra))


#: The arguments that make two calls of one platform tool on one call different requests.
#: The wording of a reason or a note is not one of them: a backup model re-running the turn
#: writes it again in its own words. A call-back for another time is another request.
MEANINGFUL_ARGUMENTS: Final[dict[str, tuple[str, ...]]] = {
    OPT_OUT: (),
    CALLBACK: ("callback_date", "callback_time", "confirmed"),
    CALLBACK_CANCEL: (),
    HANDOFF: (),
}

#: Booking and cancelling act on one promise per call, so an answer kept for one of them
#: stops being true once another has changed it: booked for four, moved to five, then four
#: again must book four, and a cancel after a later booking must cancel it.
CALLBACK_FAMILY: Final = Family(
    name="callback", changed=lambda answer: answer.get("status") in ("booked", "cancelled")
)


def _client_of(engine: str) -> InCallClient:
    # A route row exists only for an engine `in_call_client` answers for.
    return in_call_client(cast("EngineName", engine))


async def _admitted(request: Request, engine: str, agent: str) -> ActionRoute | JSONResponse:
    """The route a request may act for, or the 401 every other request gets."""
    route = await verify_agent_secret(engine, agent, request.headers.get(SECRET_HEADER))
    if route is None:
        log.warning("engine_action_unauthorised", extra={"engine": engine[:32]})
        return JSONResponse(_UNAUTHORISED, status_code=401)
    return route


def _note_unnamed_call(
    engine: str, route: ActionRoute, *, call_id: str | None, sent: dict[str, str]
) -> None:
    """One alarm when an agent's tool asks for something and names no call. On these engines
    the call id is a value the engine fills into a body we wrote, so a request with the model's
    words and no call means it stopped filling it, and every opt-out and booking answers "could
    not be done" from then on. Our own probe sends an empty body."""
    if call_id is not None or not sent:
        return
    alert(
        "ROUTE_HANDLER",
        "engine_action_call_unnamed",
        detail=(
            f"an in-call action from engine={engine} carried its values and not the call it "
            "was made on, so nothing could be done. Check the tool's body on a live agent and "
            "the platform's changelog."
        ),
        episode=f"{engine}_call_unnamed",
        agent_id=str(route.agent_id),
    )


@router.post("/{engine}/{tool}", include_in_schema=False)
async def engine_action(
    request: Request,
    engine: Annotated[str, Path(max_length=32)],
    tool: Annotated[str, Path(max_length=32)],
    agent: Annotated[str, Query(max_length=_REF_MAX)] = "",
) -> JSONResponse:
    """One in-call tool, called by the voice platform on behalf of its agent."""
    route = await _admitted(request, engine, agent)
    if isinstance(route, JSONResponse):
        return route
    if tool not in _TOOLS:
        raise ProblemError(
            kind="not_found",
            code="engine_action_unknown",
            title="No such action",
            detail="This action is not one of ours.",
        )
    raw = await request.body()
    args = _arguments(raw) if len(raw) <= _BODY_MAX else None
    if args is None:
        raise ProblemError(
            kind="validation",
            code="engine_action_body_unreadable",
            title="The action's body could not be read",
            detail="The action body must be a JSON object of short text values.",
        )
    _note_source_of_work(request, engine, route, args)
    ids = {"tenant_id": str(route.tenant_id), "agent_id": str(route.agent_id), "tool": tool}
    call_id = named_call_id(request.headers.get(CALL_ID_HEADER), args.get(CALL_ID_FIELD))
    if call_id is None and not route.active:
        log.warning("engine_action_unauthorised", extra={"engine": engine[:32]})
        return JSONResponse(_UNAUTHORISED, status_code=401)
    _note_unnamed_call(engine, route, call_id=call_id, sent=args)
    if tool == KNOWLEDGE:
        # Before the call is read back: it writes nothing, tells only what this business has
        # published, and every moment of it is a caller waiting.
        return JSONResponse(
            await search_knowledge(
                tenant_id=route.tenant_id,
                question=args.get("question") or "",
                caller_words=args.get("caller_words") or "",
            )
        )
    if tool == HANDOFF:

        async def _handoff() -> dict[str, Any]:
            out = await request_handoff_unplaced(
                route.tenant_id,
                route.agent_id,
                HandoffToolIn(
                    reason=_clip(args.get("reason"), MAX_TOOL_TEXT),
                    summary=_clip(args.get("summary"), MAX_TOOL_TEXT),
                ),
            )
            return {"status": out.status, "say": out.say}

        # One hand-over request per call, whatever words a re-run turn gives its reason.
        handed = (
            await once_per_call(call_ref=call_id, action=tool, args={}, run=_handoff)
            if call_id is not None
            else await _handoff()
        )
        return JSONResponse(handed)

    client = _client_of(engine)
    try:
        live = await resolve_live_call(client, agent, call_id)
    except ProblemError as exc:
        log.warning("engine_action_live_calls_unreadable", extra={**ids, "reason": exc.code})
        return _answer("unavailable", UNAVAILABLE_SAY)
    try:
        phone = _who_is_on(live)
    except _CallNotMatchedError:
        log.info("engine_action_caller_not_matched", extra=ids)
        return _answer("caller_not_matched", NOT_MATCHED_SAY)
    assert live is not None
    locate = call_locator(route, live, phone)
    caller = CallerIdentityIn(state="known" if phone else "withheld_by_carrier", e164=phone)
    language = _clip(args.get("language"), 8)

    async def _run() -> dict[str, Any]:
        try:
            if tool == OPT_OUT:
                opted = await record_opt_out_for(
                    route.tenant_id,
                    OptOutToolIn(
                        reason=_clip(args.get("reason"), MAX_TOOL_TEXT),
                        language=language,
                        caller=caller,
                    ),
                    locate=locate,
                )
                return _body(opted.status, opted.say)
            if tool == CALLBACK:
                booked = await book_callback_for(
                    route.tenant_id,
                    live.engine_call_id,
                    _callback_request(args, caller),
                    locate=locate,
                )
                return _body(booked.status, booked.say, booked_for=booked.booked_for)
            cancelled = await cancel_callback_for(
                route.tenant_id, CallbackCancelIn(caller=caller), locate=locate
            )
            return _body(cancelled.status, cancelled.say)
        except _CallNotMatchedError:
            log.info("engine_action_call_row_not_matched", extra=ids)
            return _body("caller_not_matched", NOT_MATCHED_SAY)

    answer = await once_per_call(
        call_ref=live.engine_call_id,
        action=tool,
        args={key: args.get(key) or "" for key in MEANINGFUL_ARGUMENTS[tool]},
        run=_run,
        family=CALLBACK_FAMILY if tool in (CALLBACK, CALLBACK_CANCEL) else None,
    )
    return JSONResponse(answer)


#: A client action's body: up to 20 agent-filled values (create-action.md
#: `parameters.maxItems`), each bounded by the in-call door.
_CLIENT_BODY_MAX: Final = 32 * 1024
_CLIENT_NAME: Final = r"^[a-z][a-z0-9_]{2,39}$"

NO_CALL_SAY: Final = (
    "Nothing was done: this only works during a call. Do NOT tell the caller it is done."
)


@router.post(f"/{{engine}}/{CLIENT_LEAF}/{{name}}", include_in_schema=False)
async def client_action(
    request: Request,
    engine: Annotated[str, Path(max_length=32)],
    name: Annotated[str, Path(pattern=_CLIENT_NAME)],
    agent: Annotated[str, Query(max_length=_REF_MAX)] = "",
) -> JSONResponse:
    """A client's own action (D-700), called by the voice platform on its agent's behalf.

    The same gates as the platform's four tools, in the same order: the agent's secret, the
    engine, then the live call. What runs is decided by
    `actions/in_call.run_in_call_action`, the one door a client action runs through.
    """
    route = await _admitted(request, engine, agent)
    if isinstance(route, JSONResponse):
        return route
    raw = await request.body()
    args = _arguments(raw) if len(raw) <= _CLIENT_BODY_MAX else None
    if args is None:
        raise ProblemError(
            kind="validation",
            code="engine_action_body_unreadable",
            title="The action's body could not be read",
            detail="The action body must be a JSON object of short text values.",
        )
    _note_source_of_work(request, engine, route, args)
    ids = {"tenant_id": str(route.tenant_id), "agent_id": str(route.agent_id), "tool": "client"}
    call_id = named_call_id(request.headers.get(CALL_ID_HEADER), args.pop(CALL_ID_FIELD, None))
    if call_id is None and not route.active:
        log.warning("engine_action_unauthorised", extra={"engine": engine[:32]})
        return JSONResponse(_UNAUTHORISED, status_code=401)
    _note_unnamed_call(engine, route, call_id=call_id, sent=args)
    if call_id is None:
        # An engine's own test of the tool has no conversation and so no call id: answered
        # without running anything, because a client action writes to the client's systems
        # and a test from the engine's console is not their instruction.
        return _answer("no_call", NO_CALL_SAY)
    client = _client_of(engine)
    try:
        live = await resolve_live_call(client, agent, call_id)
    except ProblemError as exc:
        log.warning("engine_action_live_calls_unreadable", extra={**ids, "reason": exc.code})
        return _answer("unavailable", UNAVAILABLE_SAY)
    try:
        phone = _who_is_on(live)
    except _CallNotMatchedError:
        log.info("engine_action_caller_not_matched", extra=ids)
        return _answer("caller_not_matched", NOT_MATCHED_SAY)
    assert live is not None
    try:
        # The call row a background write reads the caller back from (an inbound call has
        # none until its results arrive), and the proof the call is this agent's.
        async with tenant_session(route.tenant_id) as session:
            located = await call_locator(route, live, phone)(session)
            switched_off = route.inbound_line_id is not None and await _line_switched_off(
                session, line_id=route.inbound_line_id, name=name
            )
    except _CallNotMatchedError:
        log.info("engine_action_call_row_not_matched", extra=ids)
        return _answer("caller_not_matched", NOT_MATCHED_SAY)
    if switched_off:
        # The line's engine agent can still hold it when the put-live after the switch was
        # refused; the line's choice is the rule, as it is for its after-call actions.
        log.info("client_action_off_on_line", extra=ids)
        return _answer("unavailable", NOT_AVAILABLE_SAY)
    answer = await run_in_call_action(
        tenant_id=route.tenant_id,
        agent_id=route.agent_id,
        name=name,
        args=args,
        call=CallFacts(
            call_ref=live.engine_call_id,
            # A hidden caller's shown number is the business's own (D-746): an action must not
            # message it or file a CRM record under it as if it were the caller.
            caller_e164=None if located.caller_hidden else phone,
            direction=live.direction,
            call_id=located.id,
        ),
    )
    return JSONResponse(answer.body())


async def verify_agent_secret(
    engine: str, engine_agent_ref: str, presented: str | None
) -> ActionRoute | None:
    """THE credential of this surface (`scripts/check_public_routes`)."""
    if not engine_agent_ref or not presented:
        # Still one comparison, so absence is not faster than a wrong value.
        hmac.compare_digest(b"", _DECOY.encode())
        return None
    return await _route_if_authentic(engine, engine_agent_ref, presented)


__all__ = [
    "LIVE_CALL_BUDGET_S",
    "NOT_MATCHED_SAY",
    "NO_CALL_SAY",
    "UNAVAILABLE_SAY",
    "ActionRoute",
    "call_locator",
    "client_action",
    "named_call_id",
    "resolve_live_call",
    "router",
    "verify_agent_secret",
]
