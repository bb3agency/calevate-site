"""What the phone companies behind our own call loop ask and tell us (D-1097).

Two kinds of request, and the rule for each:

* **A document** (`answer`, `hand-over`): somebody is on the line waiting for it. It is written
  from the request alone, with no database and no queue (hard rule 3), and says where this one
  call's audio goes or who the caller is being put through to.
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
from apps.api.core.settings import get_settings
from apps.api.reliability.call_claims import (
    CARRIER_PATH,
    callback_address,
    inbound_claim,
    placed_claim,
    read_claim,
    stream_address,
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
from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers
from starlette.formparsers import MultiPartException, MultiPartParser
from webhook_routes import (
    WEBHOOK_ACK,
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
#: Our handle for a call: the engine, the tenant and the call.
_REF: Final = re.compile(r"^pipecat:[0-9a-f-]{36}:[0-9a-f-]{36}$")
_LEG_FIELD: Final = re.compile(r"^Legs\[(\d{1,2})\]\[(\w{1,40})\]$")

#: Which fields name the call and say what happened, for a call and for a transfer
#: (`plivo/voice_xml_routing.md`, "Dial Action URL Parameters" and "Dial Callback URL
#: Parameters"; Exotel's own names beside Plivo's).
_CALL_FIELDS: Final = (("CallUUID", "CallSid", "RequestUUID"), ("CallStatus", "Status"))
_PERSON_FIELDS: Final = (("DialALegUUID", "CallUUID"), ("DialAction", "DialStatus"))

_XML: Final = "application/xml"
_HANG_UP: Final = (
    '<?xml version="1.0" encoding="UTF-8"?><Response><Hangup reason="busy"/></Response>'
)

_RefParam = Annotated[str, Query(max_length=200)]


# --- the two documents ----------------------------------------------------------------------


def plivo_stream_document(address: str) -> str:
    """Plivo's answer: the whole call is one two-way stream. Nothing follows it in the document,
    so the call ends when the loop closes the stream ("Keep Call Alive")."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response>'
        '<Stream bidirectional="true" keepCallAlive="true" '
        f'contentType="audio/x-mulaw;rate=8000">{escape(address)}</Stream></Response>'
    )


def plivo_hand_over_document(*, to: str, caller_id: str, result_address: str) -> str:
    """Ring the person, showing the number the caller rang."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response>'
        f'<Dial callerId={quoteattr(caller_id)} timeout="{PERSON_RING_S}" '
        f'timeLimit="{get_settings().hand_over_max_minutes * 60}" redirect="false" '
        f"action={quoteattr(result_address)} callbackUrl={quoteattr(result_address)}>"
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
        if key not in (CALLBACK_SECRET_PARAM, "ref", "claim", "signature")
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
    request: Request, ref: _RefParam = "", claim: _RefParam = "", signature: _RefParam = ""
) -> Response:
    started = time.perf_counter()
    _admit(request, "plivo")
    who = read_claim(claim, signature)
    if who is None or who.engine_call_id != ref or not who.fresh() or not who.to_number:
        log.warning("carrier_hand_over_unsigned")
        return _measure(Response(_HANG_UP, media_type=_XML), started)
    document = plivo_hand_over_document(
        to=who.to_number.lstrip("+"),
        caller_id=who.from_number.lstrip("+"),
        result_address=callback_address(
            get_settings().webhook_base_url, "plivo", "hand-over-result", ref=ref
        ),
    )
    return _measure(Response(document, media_type=_XML), started)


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
    request: Request, response: Response, ref: _RefParam = ""
) -> dict[str, str]:
    return await _callback(request, response, "plivo", ref, kind="person")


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
    request: Request, response: Response, carrier: CarrierName, ref: str, *, kind: str
) -> dict[str, str]:
    started = time.perf_counter()
    return await measured(
        started,
        ENGINE,
        _receive(request, response, carrier, _known_ref(ref), kind=kind, started=started),
        meter=WEBHOOK_ACK,
    )


async def _receive(
    request: Request,
    response: Response,
    carrier: CarrierName,
    ref: str,
    *,
    kind: str,
    started: float,
) -> dict[str, str]:
    _admit(request, carrier)
    fields = await carrier_fields(request)
    # A transfer's callbacks are told apart by their own words only. Any `CallStatus` beside them
    # is the caller's, the same on each, and would make the one that carries the person's
    # seconds a repeat of the one before it.
    named, stated = _PERSON_FIELDS if kind == "person" else _CALL_FIELDS
    call_id = _word(fields, *named)
    status = _word(fields, *stated).lower()
    if not call_id or not status:
        alert("ROUTE_HANDLER", "webhook_unkeyable", engine=ENGINE)
        return acknowledge_ignored(
            response, started, ENGINE, reason="unusable execution key", meter=WEBHOOK_ACK
        )
    key_id, event_name = f"{carrier}:{call_id}", f"{kind}:{status}"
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
        meter=WEBHOOK_ACK,
        signed=False,
    )


__all__ = [
    "CARRIER_EVENT_JOB",
    "carrier_fields",
    "plivo_hand_over_document",
    "plivo_stream_document",
    "router",
]
