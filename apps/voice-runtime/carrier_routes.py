"""What the phone companies behind our own call loop ask and tell us (D-1097).

Two kinds of request, and the rule for each:

* **A document** (`answer`, `hand-over`, `forward`): somebody is on the line waiting for it. It is
  written from the request alone, with no database and no queue (hard rule 3), and says where this
  one call's audio goes or who the caller is being put through to. A document that also reports
  something (`hand-over-after`, the end of the person's leg) records it only after the document
  has been sent.
* **A callback** (`hangup`, `status`, `hand-over-result`): what became of a call. It goes
  through the inbox every engine's deliveries go through, its body sealed, and a worker reads it
  (`workers/voice_calls`).

AUTHENTICITY. The addresses are ones we wrote, and each carries `callback_key`, which only we
and the phone company hold. Plivo signs its requests too, under its account token; this service
holds no vendor credential (`tests/voice_runtime_kek_isolation_test.py`), so the key derived
from the intake key is what is checked, as for the other engine that signs nothing. What a
stream address says about a call is signed on top (`reliability/call_claims`).

VERIFIED-VENDOR-DOCS, `own-loop-findings/2026-12-02/`: `plivo/voice_api_calls.md` (answer and
hangup parameters), `plivo/voice-agents_audio-streaming_xml_stream.md`, `plivo/
voice_xml_routing.md` (`Dial`), `exotel/agentstream_stream-voicebot-applet.md` (an address that
answers `{"url": ...}`), `exotel/voice-v1_api-reference_status-callback.md`.

Hard rule 6: no number is logged, and none is in any address we write in the clear.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import re
import time
from collections.abc import AsyncGenerator
from typing import Annotated, Any, Final
from urllib.parse import parse_qsl
from xml.sax.saxutils import escape, quoteattr

from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import job_id_for
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.reliability.call_claims import (
    CARRIER_PATH,
    CallClaim,
    callback_address,
    came_back_claim,
    inbound_claim,
    placed_claim,
    read_claim,
    stream_address,
    waiting_transfer_key,
)
from apps.api.reliability.engine_intake_keys import (
    callback_secret_matches,
    intake_ring,
    seal_delivery,
)
from apps.api.reliability.service import body_hash, inbox_fast_path_key
from calevate_shared.carrier import CALLBACK_SECRET_PARAM
from calevate_shared.voice_session import CarrierName
from engine_intake import keyable, scalar_hint
from fastapi import APIRouter, BackgroundTasks, Query, Request, Response
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from starlette.datastructures import Headers
from starlette.formparsers import MultiPartException, MultiPartParser
from webhook_routes import (
    WEBHOOK_ACK,
    AckMeter,
    InboxWork,
    WebhookAckOut,
    acknowledge_ignored,
    measured,
    read_bounded,
    settle,
)

log = get_logger(__name__)

router = APIRouter(prefix=CARRIER_PATH, tags=["carrier-callbacks"])

ENGINE: Final = "pipecat"
#: `workers/voice_calls.settle_carrier_event`. A literal so `scripts/check_job_wiring` reads it.
CARRIER_EVENT_JOB = "settle_carrier_event"
#: How long a person being put through to is rung.
PERSON_RING_S: Final = 30
#: The most spent asking whether a transfer is waiting. Exotel gives our answer five seconds.
TRANSFER_LOOK_S: Final = 1.0
#: Our handle for a call: the engine, the tenant and the call.
_REF: Final = re.compile(r"^pipecat:[0-9a-f-]{36}:[0-9a-f-]{36}$")
_LEG_FIELD: Final = re.compile(r"^Legs\[(\d{1,2})\]\[(\w{1,40})\]$")

#: Which fields name the call and say what happened, for a call and for a transfer
#: (`plivo/voice_xml_routing.md`, "Dial Action URL Parameters" and "Dial Callback URL
#: Parameters"; Exotel's own names beside Plivo's).
_CALL_FIELDS: Final = (("CallUUID", "CallSid", "RequestUUID"), ("CallStatus", "Status"))
_PERSON_FIELDS: Final = (
    ("DialALegUUID", "CallUUID", "CallSid"),
    ("DialAction", "DialStatus", "DialCallStatus"),
)
#: `DialStatus` after which the caller is sent back to the agent. Not `cancel`, which is the
#: caller hanging up on the ringing.
_COMES_BACK: Final = frozenset({"busy", "failed", "timeout", "no-answer"})
#: `DialCallStatus` of a person's leg that is over (Exotel, "Conditional Parameters").
_PERSON_OVER: Final = frozenset({"completed", "busy", "no-answer", "failed", "canceled"})
#: Exotel's most for one conversation (`exotel/connect-applet-for-agent-handover.md`).
_EXOTEL_TALK_MAX_S: Final = 4500

_XML: Final = "application/xml"
_HANG_UP: Final = (
    '<?xml version="1.0" encoding="UTF-8"?><Response><Hangup reason="busy"/></Response>'
)

#: A call that has nothing more to do.
_OVER: Final = '<?xml version="1.0" encoding="UTF-8"?><Response><Hangup/></Response>'


def _not_an_ack(ms: float, *, provider: str) -> None:
    """Nobody waits on a note taken after its document has gone, so its time is not an ack;
    `_measure` recorded the one the request made."""


#: The inbox path for a note taken after the response. A slow one still raises
#: `webhook_ack_slow`: the same Postgres or Redis is slow for the next caller who does wait.
_AFTER_THE_DOCUMENT: Final = dataclasses.replace(WEBHOOK_ACK, record=_not_an_ack)

_RefParam = Annotated[str, Query(max_length=200)]
#: Which transfer of the call this is about.
_TransferParam = Annotated[str, Query(pattern=r"^\d$")]


# --- the two documents ----------------------------------------------------------------------


def plivo_stream_document(address: str) -> str:
    """Plivo's answer: the whole call is one two-way stream. Nothing follows it in the document,
    so the call ends when the loop closes the stream ("Keep Call Alive")."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response>'
        '<Stream bidirectional="true" keepCallAlive="true" '
        f'contentType="audio/x-mulaw;rate=8000">{escape(address)}</Stream></Response>'
    )


def plivo_hand_over_document(
    *, to: str, caller_id: str, result_address: str, after_address: str
) -> str:
    """Ring the person, showing the number the caller rang. When that is over the phone company
    asks `after_address` what the call does next ("Dial Attributes", `action` and `redirect`)."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response>'
        f'<Dial callerId={quoteattr(caller_id)} timeout="{PERSON_RING_S}" '
        f'timeLimit="{get_settings().hand_over_max_minutes * 60}" redirect="true" '
        f"action={quoteattr(after_address)} callbackUrl={quoteattr(result_address)}>"
        f"<Number>{escape(to)}</Number></Dial></Response>"
    )


def plivo_forward_document(*, to: str) -> str:
    """Ring the person and nothing after: a held number's caller talks to them or the call ends.
    No `callerId`, so the person sees who is calling ("Dial Attributes": the default is the
    caller's own)."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response>'
        f'<Dial timeout="{PERSON_RING_S}" '
        f'timeLimit="{get_settings().hand_over_max_minutes * 60}">'
        f"<Number>{escape(to)}</Number></Dial></Response>"
    )


# --- what both kinds share --------------------------------------------------------------------


def _admit(request: Request, carrier: CarrierName) -> None:
    """THE credential of this surface (`scripts/check_public_routes`)."""
    try:
        ring = intake_ring()
    except ProblemError as exc:
        alert("ROUTE_HANDLER", "webhook_intake_unavailable", detail=exc.code, engine=ENGINE)
        raise
    presented = request.query_params.get(CALLBACK_SECRET_PARAM)
    if callback_secret_matches(ENGINE, presented, ring=ring):
        return
    alert(
        "ROUTE_HANDLER",
        "webhook_source_rejected",
        detail=f"a {carrier} request did not carry our callback key",
        engine=ENGINE,
    )
    raise ProblemError.unauthorized("This caller is not permitted to post events.")


def _named(fields: dict[str, Any]) -> dict[str, Any]:
    """A form's `Legs[0][Status]` fields as the list a JSON body carries."""
    legs: dict[int, dict[str, Any]] = {}
    plain: dict[str, Any] = {}
    for key, value in fields.items():
        matched = _LEG_FIELD.match(key)
        if matched is None:
            plain[key] = value
        else:
            legs.setdefault(int(matched.group(1)), {})[matched.group(2)] = value
    return {**plain, "Legs": [legs[i] for i in sorted(legs)]} if legs else plain


async def carrier_fields(request: Request) -> dict[str, Any]:
    """What the phone company said: the query, then the body in whichever of the three forms it
    came (Exotel posts multipart unless asked otherwise). An unreadable body is no fields."""
    query = {
        key: value
        for key, value in request.query_params.items()
        if key not in (CALLBACK_SECRET_PARAM, "ref", "claim", "signature", "transfer")
    }
    raw = await read_bounded(request, engine=ENGINE, meter=WEBHOOK_ACK)
    if raw is None:
        raise ProblemError(
            kind="validation",
            code="payload_too_large",
            title="Event too large",
            detail="The event body exceeds the accepted size.",
            status=413,
        )
    kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
    body: dict[str, Any] = {}
    if kind == "application/json":
        try:
            decoded = json.loads(raw or b"{}")
        except (ValueError, RecursionError):
            decoded = None
        body = decoded if isinstance(decoded, dict) else {}
    elif kind == "multipart/form-data":
        body = await _multipart(request.headers, raw)
    elif raw:
        body = dict(parse_qsl(raw.decode("utf-8", "replace"), keep_blank_values=True))
    return _named({**query, **body})


async def _multipart(headers: Headers, raw: bytes) -> dict[str, Any]:
    async def once() -> AsyncGenerator[bytes, None]:
        yield raw
        yield b""

    try:
        form = await MultiPartParser(headers, once(), max_files=0, max_fields=200).parse()
    except (MultiPartException, KeyError, ValueError):
        return {}
    return {key: value for key, value in form.multi_items() if isinstance(value, str)}


def _word(fields: dict[str, Any], *names: str) -> str:
    for name in names:
        value = scalar_hint(fields.get(name))
        if value and (word := keyable(value)) is not None:
            return word
    return ""


def _claim(fields: dict[str, Any], ref: str, call_id: str) -> str:
    """The call as the stream address will say it: ours if we placed it, else the phone
    company's with the two numbers sealed."""
    if ref:
        return placed_claim(ref, carrier_call_id=call_id)
    return inbound_claim(
        call_id,
        from_number=_word(fields, "From", "CallFrom"),
        to_number=_word(fields, "To", "CallTo"),
    )


def _measure(response: Response, started: float) -> Response:
    elapsed = (time.perf_counter() - started) * 1000
    WEBHOOK_ACK.record(elapsed, provider=ENGINE)
    response.headers["X-Ack-Ms"] = f"{elapsed:.1f}"
    return response


def _known_ref(ref: str) -> str:
    """`ref` as ours, or empty: a call rung at an address somebody edited is an incoming one."""
    return ref if _REF.match(ref) else ""


def _not_answerable(carrier: CarrierName, exc: ProblemError) -> None:
    alert(
        "ROUTE_HANDLER",
        "voice_call_not_answerable",
        detail=f"a call could not be sent to our call service ({exc.code}); the caller heard a "
        "busy line. Set the call service's address in the ops console.",
        episode=f"voice_call_not_answerable:{exc.code}",
        carrier=carrier,
    )


# --- Plivo --------------------------------------------------------------------------------------


@router.api_route("/plivo/answer", methods=["GET", "POST"], include_in_schema=False)
async def plivo_answer(request: Request, ref: _RefParam = "") -> Response:
    started = time.perf_counter()
    _admit(request, "plivo")
    fields = await carrier_fields(request)
    call_id = _word(fields, "CallUUID")
    document = _HANG_UP
    if call_id:
        try:
            document = plivo_stream_document(
                stream_address(
                    get_settings(), "plivo", claim=_claim(fields, _known_ref(ref), call_id)
                )
            )
        except ProblemError as exc:
            _not_answerable("plivo", exc)
    return _measure(Response(document, media_type=_XML), started)


@router.api_route("/plivo/hand-over", methods=["GET", "POST"], include_in_schema=False)
async def plivo_hand_over(
    request: Request,
    ref: _RefParam = "",
    claim: _RefParam = "",
    signature: _RefParam = "",
    transfer: _TransferParam = "1",
) -> Response:
    started = time.perf_counter()
    _admit(request, "plivo")
    who = read_claim(claim, signature)
    if (
        who is None
        or not who.hands_over
        or who.engine_call_id != ref
        or not who.fresh()
        or not who.to_number
    ):
        log.warning("carrier_hand_over_unsigned")
        return _measure(Response(_HANG_UP, media_type=_XML), started)
    base = get_settings().webhook_base_url
    document = plivo_hand_over_document(
        to=who.to_number.lstrip("+"),
        caller_id=who.from_number.lstrip("+"),
        result_address=callback_address(
            base, "plivo", "hand-over-result", ref=ref, transfer=transfer
        ),
        after_address=callback_address(
            base, "plivo", "hand-over-after", ref=ref, transfer=transfer
        ),
    )
    return _measure(Response(document, media_type=_XML), started)


@router.api_route("/plivo/forward", methods=["GET", "POST"], include_in_schema=False)
async def plivo_forward(
    request: Request, claim: _RefParam = "", signature: _RefParam = ""
) -> Response:
    """A call to a number held while its agent is broken (`engine/carrier_hold.py`): put through
    to the phone the claim names."""
    started = time.perf_counter()
    _admit(request, "plivo")
    who = read_claim(claim, signature)
    if who is None or not who.forwards or not who.to_number:
        log.warning("carrier_forward_unsigned")
        return _measure(Response(_HANG_UP, media_type=_XML), started)
    document = plivo_forward_document(to=who.to_number.lstrip("+"))
    return _measure(Response(document, media_type=_XML), started)


@router.post("/plivo/hand-over-after", include_in_schema=False)
async def plivo_hand_over_after(
    request: Request,
    tasks: BackgroundTasks,
    ref: _RefParam = "",
    transfer: _TransferParam = "1",
) -> Response:
    """The person's leg is over. Nobody picked up: the caller goes back to the agent, on whichever
    of our loops has room. They talked, or the caller has gone: the call ends.

    The leg is noted after the document is sent (`_note_person_leg`), not before: the caller
    hears nothing until Plivo has the document, and the inbox claim may wait up to its
    durable deadline on Postgres and the queue."""
    started = time.perf_counter()
    _admit(request, "plivo")
    fields = await carrier_fields(request)
    call_id = _word(fields, "DialALegUUID", "CallUUID")
    status = _word(fields, "DialStatus").lower()
    document = _OVER
    if call_id and status in _COMES_BACK and _known_ref(ref):
        try:
            document = plivo_stream_document(
                stream_address(
                    get_settings(),
                    "plivo",
                    claim=came_back_claim(ref, carrier_call_id=call_id),
                )
            )
        except ProblemError as exc:
            _not_answerable("plivo", exc)
    tasks.add_task(_note_person_leg, {**fields, "transfer": transfer}, _known_ref(ref))
    return _measure(Response(document, media_type=_XML), started)


async def _note_person_leg(fields: dict[str, Any], ref: str) -> None:
    """Record the end of a person's leg, after its document has gone. Never raises: past the
    response there is nobody to tell, and the carrier sweep settles what was not noted."""
    try:
        await _take_in(
            fields,
            Response(),
            "plivo",
            ref,
            kind="person",
            started=time.perf_counter(),
            meter=_AFTER_THE_DOCUMENT,
        )
    except Exception as exc:
        code = exc.code if isinstance(exc, ProblemError) else type(exc).__name__
        log.warning("carrier_hand_over_unnoted", extra={"code": code})


@router.post(
    "/plivo/hangup",
    status_code=202,
    response_model=WebhookAckOut,
    response_model_exclude_none=True,
    include_in_schema=False,
)
async def plivo_hangup(request: Request, response: Response, ref: _RefParam = "") -> dict[str, str]:
    return await _callback(request, response, "plivo", ref, kind="over")


@router.post(
    "/plivo/hand-over-result",
    status_code=202,
    response_model=WebhookAckOut,
    response_model_exclude_none=True,
    include_in_schema=False,
)
async def plivo_hand_over_result(
    request: Request, response: Response, ref: _RefParam = "", transfer: _TransferParam = "1"
) -> dict[str, str]:
    return await _callback(request, response, "plivo", ref, kind="person", transfer=transfer)


# --- Exotel -------------------------------------------------------------------------------------


@router.api_route("/exotel/answer", methods=["GET", "POST"], include_in_schema=False)
async def exotel_answer(request: Request) -> Response:
    """The Voicebot step asks where this call's audio goes."""
    started = time.perf_counter()
    _admit(request, "exotel")
    fields = await carrier_fields(request)
    call_id = _word(fields, "CallSid")
    if not call_id:
        raise ProblemError(
            kind="validation",
            code="carrier_call_unnamed",
            title="No call was named",
            detail="The phone company did not say which call this is.",
        )
    try:
        address = stream_address(
            get_settings(), "exotel", claim=_claim(fields, "", call_id), sample_rate=8000
        )
    except ProblemError as exc:
        _not_answerable("exotel", exc)
        raise
    return _measure(JSONResponse({"url": address}), started)


@router.get("/exotel/hand-over", include_in_schema=False)
async def exotel_hand_over(request: Request) -> Response:
    """The Connect step after our Voicebot asks who to ring, on every call that reaches it. Our
    API left a name only if the agent was putting the caller through; "an empty destination"
    otherwise, which dials nobody and ends the call
    (`own-loop-findings/2026-12-03/exotel/connect-applet-for-agent-handover.md`)."""
    started = time.perf_counter()
    _admit(request, "exotel")
    who = await _waiting_transfer(_word(await carrier_fields(request), "CallSid"))
    if who is None:
        return _measure(JSONResponse({"destination": {"numbers": []}}), started)
    cfg = get_settings()
    return _measure(
        JSONResponse(
            {
                "fetch_after_attempt": False,
                "destination": {"numbers": [who.to_number]},
                "outgoing_phone_number": who.from_number,
                "record": False,
                "max_ringing_duration": PERSON_RING_S,
                "max_conversation_duration": min(
                    cfg.hand_over_max_minutes * 60, _EXOTEL_TALK_MAX_S
                ),
                "music_on_hold": {"type": "operator_tone"},
                "dial_passthru_event_url": callback_address(
                    cfg.webhook_base_url, "exotel", "hand-over-result", ref=who.engine_call_id
                ),
            }
        ),
        started,
    )


async def _waiting_transfer(call_id: str) -> CallClaim | None:
    if not call_id:
        return None
    try:
        async with asyncio.timeout(TRANSFER_LOOK_S):
            left = await get_redis().get(waiting_transfer_key(call_id))
    except (RedisError, TimeoutError) as exc:
        log.warning("carrier_transfer_unread", extra={"error": type(exc).__name__})
        return None
    claim, _, signature = str(left or "").partition(".")
    who = read_claim(claim, signature) if claim else None
    return who if who is not None and who.fresh() and who.engine_call_id else None


@router.api_route(
    "/exotel/hand-over-result",
    methods=["GET", "POST"],
    status_code=200,
    response_model=WebhookAckOut,
    response_model_exclude_none=True,
    include_in_schema=False,
)
async def exotel_hand_over_result(
    request: Request, response: Response, ref: _RefParam = ""
) -> dict[str, str]:
    """The person's leg began or ended. Only its end says what became of it."""
    started = time.perf_counter()
    _admit(request, "exotel")
    fields = await carrier_fields(request)
    if _word(fields, "DialCallStatus").lower() not in _PERSON_OVER:
        return acknowledge_ignored(
            response, started, ENGINE, reason="the person's leg is not over", meter=WEBHOOK_ACK
        )
    return await _take_in(
        fields,
        response,
        "exotel",
        _known_ref(ref),
        kind="person",
        started=started,
        meter=WEBHOOK_ACK,
    )


@router.post(
    "/exotel/status",
    status_code=200,
    response_model=WebhookAckOut,
    response_model_exclude_none=True,
    include_in_schema=False,
)
async def exotel_status(
    request: Request, response: Response, ref: _RefParam = ""
) -> dict[str, str]:
    return await _callback(request, response, "exotel", ref, kind="over")


# --- callbacks ------------------------------------------------------------------------------------


async def _callback(
    request: Request,
    response: Response,
    carrier: CarrierName,
    ref: str,
    *,
    kind: str,
    transfer: str | None = None,
) -> dict[str, str]:
    started = time.perf_counter()

    async def receive() -> dict[str, str]:
        _admit(request, carrier)
        fields = await carrier_fields(request)
        if transfer is not None:
            fields["transfer"] = transfer
        return await _take_in(
            fields,
            response,
            carrier,
            _known_ref(ref),
            kind=kind,
            started=started,
            meter=WEBHOOK_ACK,
        )

    return await measured(
        started,
        ENGINE,
        receive(),
        meter=WEBHOOK_ACK,
    )


async def _take_in(
    fields: dict[str, Any],
    response: Response,
    carrier: CarrierName,
    ref: str,
    *,
    kind: str,
    started: float,
    meter: AckMeter,
) -> dict[str, str]:
    # A transfer's callbacks are told apart by their own words only. Any `CallStatus` beside them
    # is the caller's, the same on each, and would make the one that carries the person's
    # seconds a repeat of the one before it.
    named, stated = _PERSON_FIELDS if kind == "person" else _CALL_FIELDS
    call_id = _word(fields, *named)
    status = _word(fields, *stated).lower()
    if not call_id or not status:
        alert("ROUTE_HANDLER", "webhook_unkeyable", engine=ENGINE)
        return acknowledge_ignored(
            response, started, ENGINE, reason="unusable execution key", meter=meter
        )
    # A second transfer of one call says the same words as the first.
    again = fields.get("transfer", "1")
    event_name = f"{kind}:{status}" if again == "1" else f"{kind}:{status}:{again}"
    key_id = f"{carrier}:{call_id}"
    sealed = seal_delivery(
        json.dumps(fields), engine=ENGINE, execution_id=key_id, event_name=event_name
    )
    return await settle(
        InboxWork(
            provider=ENGINE,
            key_id=key_id,
            event_name=event_name,
            payload_hash=body_hash(
                {"engine": ENGINE, "execution_id": key_id, "raw_status": event_name}
            ),
            redis_key=inbox_fast_path_key(ENGINE, f"{key_id}:{event_name}"),
            job=CARRIER_EVENT_JOB,
            job_id=job_id_for(CARRIER_EVENT_JOB, ENGINE, key_id, event_name),
            job_payload={
                "carrier": carrier,
                "key_id": key_id,
                "kind": kind,
                "ref": ref,
                "delivery": sealed,
            },
        ),
        json.dumps(fields, sort_keys=True).encode(),
        response=response,
        started=started,
        meter=meter,
        signed=False,
    )


__all__ = [
    "CARRIER_EVENT_JOB",
    "carrier_fields",
    "plivo_forward_document",
    "plivo_hand_over_document",
    "plivo_stream_document",
    "router",
]
