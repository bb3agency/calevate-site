"""What the phone companies behind our own call loop ask and tell us (D-1097).

Two kinds of request, and the rule for each:

* **A document** (`answer`, `hand-over`, `forward`, `stream-over`, and the warm hand-over's
  `warm-caller`, `warm-hold`, `warm-whisper`, `warm-after`): somebody is on the line
  waiting for it. It is written from the request and the kept reading of our loop, with no
  database and no queue (hard rule 3), and says where this one call's audio goes or who the
  caller is being put through to. Only where our loop does not take the caller is the database
  asked, for at most `UNTAKEN_LOOK_S`: is there a phone to ring instead
  (`reliability/untaken_callers`). Otherwise they hear a busy line or one sentence, and never
  silence. A document that also reports something (the end of the person's leg, a caller put
  through to their business's phone) records it only after the document has been sent.
* **A callback** (`hangup`, `status`, `hand-over-result`, `phone-result`): what became of a
  call. It goes through the inbox every engine's deliveries go through, its body sealed, and a
  worker reads it (`workers/voice_calls`). The warm hand-over's room events (`warm-room`,
  `warm-person`) are answered at once: who joined is kept in Redis, and what needs the phone
  company is queued (`workers/warm_hand_over`).

AUTHENTICITY. The addresses are ones we wrote, and each carries `callback_key`, which only we
and the phone company hold, derived from the intake key. Plivo also signs every request under its
account token, and a Plivo request must carry that signature as well (`_signed_by_plivo`); the
token is the one vendor credential this service holds, kept for it by the workers
(`reliability/carrier_signing`). Exotel signs nothing, so for it the key is the whole check. What
a stream address says about a call is signed on top (`reliability/call_claims`).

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
from typing import Annotated, Any, Final, NoReturn
from urllib.parse import parse_qsl, urlsplit, urlunsplit
from uuid import UUID
from xml.sax.saxutils import escape, quoteattr

from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import enqueue, job_id_for
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.reliability import warm_hand_over as warm
from apps.api.reliability.call_claims import (
    CARRIER_PATH,
    CallClaim,
    again_claim,
    callback_address,
    came_back_claim,
    inbound_claim,
    placed_claim,
    plus,
    read_claim,
    stream_address,
    unnamed_claim,
    waiting_transfer_key,
)
from apps.api.reliability.carrier_signing import plivo_signed, plivo_tokens
from apps.api.reliability.engine_intake_keys import (
    callback_secret_matches,
    intake_ring,
    seal_delivery,
)
from apps.api.reliability.held_callers import HeldCaller, held
from apps.api.reliability.loop_reading import (
    ANSWER_READING_S,
    LoopStanding,
    kept_reading,
    place_for,
)
from apps.api.reliability.service import body_hash, inbox_fast_path_key
from apps.api.reliability.untaken_callers import (
    Untaken,
    loop_has_had,
    note_phone_rung,
    note_untaken,
    phone_for,
    was_refused,
)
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
from whyb_shared import call_words, spoken_lines, voice_lines
from whyb_shared.carrier import CALLBACK_SECRET_PARAM, NOT_TAKEN_MESSAGE
from whyb_shared.loop_places import LoopPlace, cloud_stands_in
from whyb_shared.plivo_signature import NONCE_HEADER
from whyb_shared.voice_session import CarrierName

log = get_logger(__name__)

router = APIRouter(prefix=CARRIER_PATH, tags=["carrier-callbacks"])

ENGINE: Final = "pipecat"
#: `workers/voice_calls.settle_carrier_event`. A literal so `scripts/check_job_wiring` reads it.
CARRIER_EVENT_JOB = "settle_carrier_event"
#: The most spent asking whether a transfer is waiting. Exotel gives our answer five seconds.
TRANSFER_LOOK_S: Final = 1.0
#: The most spent on a caller our loop did not take, who waits on a ringing or a silent line.
UNTAKEN_LOOK_S: Final = 1.5
#: The most spent asking how our loop stands. It is asked of every call that comes in.
READING_LOOK_S: Final = 0.3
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

#: `CallStatus` of a call with nobody left on it: Plivo ends every call so (`engine/carriers`).
_GONE: Final = "completed"

_XML: Final = "application/xml"
_BUSY: Final = '<Hangup reason="busy"/>'
_HANG_UP: Final = f'<?xml version="1.0" encoding="UTF-8"?><Response>{_BUSY}</Response>'

#: A call that has nothing more to do.
_OVER: Final = '<?xml version="1.0" encoding="UTF-8"?><Response><Hangup/></Response>'

#: What a caller hears whom nobody of ours takes, once the phone company has picked up for them.
#: On a line still ringing it is `_HANG_UP` instead, a busy line.
_SORRY: Final = (
    '<?xml version="1.0" encoding="UTF-8"?><Response>'
    f"<Speak>{NOT_TAKEN_MESSAGE}</Speak><Hangup/></Response>"
)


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


def plivo_stream_document(address: str, *, then: str, after_a_moment: bool = False) -> str:
    """Plivo's answer: the whole call is one two-way stream, and what follows it is done "only after
    stream disconnects" ("Keep Call Alive"). `then` is asked at that moment: a stream that closed
    because our loop did not take the caller, or lost them, must not leave them with nothing.
    `after_a_moment`: a loop that died is there again in two seconds (`docs/VOICE-WORKER.md`).

    `contentType` is set rather than left to the default, because Plivo's pages disagree on the
    default (the XML page says L16, the guide mu-law); mu-law 8 kHz is a documented value and is
    what Pipecat's `PlivoFrameSerializer` decodes and sends (`g711.ulaw_to_pcm`,
    `"audio/x-mulaw"` at 8000 Hz) (plivo.com/docs/voice-agents/audio-streaming/xml/stream and
    pipecat `serializers/plivo.py`, read 11 Dec 2026). `statusCallbackUrl` tells us of a stream
    that never connected or broke (`plivo_stream_status`)."""
    wait = '<Wait length="2" silence="true"/>' if after_a_moment else ""
    status = callback_address(get_settings().webhook_base_url, "plivo", "stream-status")
    return (
        f'<?xml version="1.0" encoding="UTF-8"?><Response>{wait}'
        '<Stream bidirectional="true" keepCallAlive="true" '
        'contentType="audio/x-mulaw;rate=8000" '
        f'statusCallbackUrl={quoteattr(status)} statusCallbackMethod="POST">'
        f"{escape(address)}</Stream>"
        f"<Redirect>{escape(then)}</Redirect></Response>"
    )


def plivo_phone_document(
    *,
    to: str,
    caller_id: str,
    result_address: str,
    picked_up: bool,
    sorry: str = NOT_TAKEN_MESSAGE,
) -> str:
    """Ring the business's own phone in our loop's place. Nobody there: what the caller would have
    heard without one. How long they talked is told to `result_address`, as a callback when the
    phone hangs up and as `action` when nobody answered. `redirect="false"`, so the caller's next
    step is in this document and waits on no answer of ours ("Dial Attributes")."""
    cfg = get_settings()
    after = f"<Speak>{escape(sorry)}</Speak><Hangup/>" if picked_up else _BUSY
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response>'
        f'<Dial callerId={quoteattr(caller_id.lstrip("+"))} timeout="{cfg.hand_over_ring_seconds}" '
        f'timeLimit="{cfg.hand_over_max_minutes * 60}" redirect="false" '
        f"action={quoteattr(result_address)} callbackUrl={quoteattr(result_address)}>"
        f"<Number>{escape(to.lstrip('+'))}</Number></Dial>{after}</Response>"
    )


def plivo_hand_over_document(
    *, to: str, caller_id: str, result_address: str, after_address: str
) -> str:
    """Ring the person, showing the number the caller rang. When that is over the phone company
    asks `after_address` what the call does next ("Dial Attributes", `action` and `redirect`)."""
    cfg = get_settings()
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response>'
        f'<Dial callerId={quoteattr(caller_id)} timeout="{cfg.hand_over_ring_seconds}" '
        f'timeLimit="{cfg.hand_over_max_minutes * 60}" redirect="true" '
        f"action={quoteattr(after_address)} callbackUrl={quoteattr(result_address)}>"
        f"<Number>{escape(to)}</Number></Dial></Response>"
    )


def plivo_forward_document(*, to: str) -> str:
    """Ring the person and nothing after: a held number's caller talks to them or the call ends.
    No `callerId`, so the person sees who is calling ("Dial Attributes": the default is the
    caller's own)."""
    cfg = get_settings()
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response>'
        f'<Dial timeout="{cfg.hand_over_ring_seconds}" '
        f'timeLimit="{cfg.hand_over_max_minutes * 60}">'
        f"<Number>{escape(to)}</Number></Dial></Response>"
    )


# --- what both kinds share --------------------------------------------------------------------


async def _admit(request: Request, carrier: CarrierName) -> None:
    """THE credentials of this surface (`scripts/check_public_routes`): our key in the address,
    and for Plivo, which signs, its signature over the request as well."""
    if not request.query_params.get(CALLBACK_SECRET_PARAM):
        # Before the ring is built: an address somebody guessed must not raise the paging
        # alarm for our own key being unusable.
        _reject(carrier, "did not carry our callback key")
    try:
        ring = intake_ring()
    except ProblemError as exc:
        alert("ROUTE_HANDLER", "webhook_intake_unavailable", detail=exc.code, engine=ENGINE)
        raise
    presented = request.query_params.get(CALLBACK_SECRET_PARAM)
    if not callback_secret_matches(ENGINE, presented, ring=ring):
        _reject(carrier, "did not carry our callback key")
    if carrier == "plivo" and not await _signed_by_plivo(request):
        _reject(carrier, "did not carry Plivo's signature over it")


def _reject(carrier: CarrierName, why: str) -> NoReturn:
    alert(
        "ROUTE_HANDLER",
        "webhook_source_rejected",
        detail=f"a {carrier} request {why}",
        engine=ENGINE,
    )
    raise ProblemError.unauthorized("This caller is not permitted to post events.")


async def _signed_by_plivo(request: Request) -> bool:
    """Plivo signs "the final request URL (the full URL with the scheme, port, and query
    string)" and, on a POST, every form field after it (plivo.com/docs/voice/concepts/
    signature-validation and plivo-python `plivo/utils/signature_v3.py`, read 10 Dec 2026).
    The URL is the one we wrote, `webhook_base_url` plus the path, never the Host header,
    which behind our proxy names whatever the client said."""
    try:
        tokens = await plivo_tokens()
    except ProblemError as exc:
        alert("ROUTE_HANDLER", "webhook_intake_unavailable", detail=exc.code, engine=ENGINE)
        raise
    if not tokens:
        # Alarmed by its code on the way out, as every refusal of ours over 500 is.
        raise ProblemError(
            kind="dependency",
            code="carrier_signing_unavailable",
            title="Requests cannot be checked",
            detail="Calls cannot be taken right now. Try again in a minute.",
            status=503,
        )
    base = urlsplit(get_settings().webhook_base_url)
    url = urlunsplit(
        (base.scheme, base.netloc, base.path.rstrip("/") + request.url.path, request.url.query, "")
    )
    readings: list[dict[str, str] | None] = [None]
    if request.method != "GET":
        raw = await _body(request)
        form: dict[str, str] = {}
        for name, value in parse_qsl(raw.decode("utf-8", "replace"), keep_blank_values=True):
            form.setdefault(name, value)
        readings = [form]
        if _content_kind(request.headers) == "application/json":
            readings.append(_json_params(raw))
    return any(
        plivo_signed(tokens, method=request.method, url=url, headers=request.headers, params=p)
        for p in readings
    )


def _content_kind(headers: Headers) -> str:
    return headers.get("content-type", "").split(";")[0].strip().lower()


def _json_params(raw: bytes) -> dict[str, str]:
    """A JSON body's top-level scalars as the POST parameters the signature covers. Plivo's
    signature page says how form parameters are signed and not JSON ones; its Go sample reads a
    JSON body into the parameter map (plivo.com/docs/voice/concepts/signature-validation, read
    11 Dec 2026). The stream status examples are JSON, so this reading is tried beside the form
    one: either is still an HMAC under our token over what was sent."""
    try:
        decoded = json.loads(raw or b"{}")
    except (ValueError, RecursionError):
        return {}
    if not isinstance(decoded, dict):
        return {}
    return {
        str(key): value if isinstance(value, str) else json.dumps(value)
        for key, value in decoded.items()
        if value is None or isinstance(value, str | int | float | bool)
    }


async def _body(request: Request) -> bytes:
    """The body, read once: the signature check and the fields both need it."""
    held: bytes | None = getattr(request.state, "carrier_body", None)
    if held is not None:
        return held
    raw = await read_bounded(request, engine=ENGINE, meter=WEBHOOK_ACK)
    if raw is None:
        raise ProblemError(
            kind="validation",
            code="payload_too_large",
            title="Event too large",
            detail="The event body exceeds the accepted size.",
            status=413,
        )
    request.state.carrier_body = raw
    return raw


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
    raw = await _body(request)
    kind = _content_kind(request.headers)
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
    company's with the two numbers sealed. Exotel says which way a call in our flow goes and not
    which of ours it is (`Direction`, `own-loop-findings/2026-12-03/exotel/voicebot-applet.md`): one
    we placed must never be answered as a caller's, with the wrong opening and a second row."""
    if ref:
        return placed_claim(ref, carrier_call_id=call_id)
    if _word(fields, "Direction").lower().startswith("outbound"):
        return unnamed_claim(call_id)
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


# --- callers our loop does not take ----------------------------------------------------------


async def _loop_stands() -> tuple[LoopStanding, LoopPlace]:
    """How our loop stood a moment ago, and where the next call goes: Pipecat Cloud while it stands
    in for our own server. With no young reading, or none in time, the loop is tried where the
    console says it runs."""
    try:
        async with asyncio.timeout(READING_LOOK_S):
            reading = await kept_reading()
    except TimeoutError:
        reading = None
    if reading is None or not reading.younger_than(ANSWER_READING_S):
        return "takes_calls", place_for(get_settings(), None)
    return reading.standing, place_for(get_settings(), reading)


async def _phone_instead(fields: dict[str, Any]) -> tuple[str, str] | None:
    """(the phone to ring, the number that was rung), when the business gave one."""
    caller = plus(_word(fields, "From", "CallFrom"))
    number = plus(_word(fields, "To", "CallTo"))
    try:
        async with asyncio.timeout(UNTAKEN_LOOK_S):
            phone = await phone_for(caller=caller, number=number)
    except Exception as exc:  # they still hear a busy line or our sentence
        log.warning("untaken_caller_phone_unread", extra={"error": type(exc).__name__})
        return None
    return None if phone is None else (phone, number)


async def _ring_the_phone(
    found: tuple[str, str],
    call_id: str,
    *,
    picked_up: bool,
    ref: str = "",
    sorry: str = NOT_TAKEN_MESSAGE,
) -> str:
    """`found` as `_phone_instead` gives it. `ref` for a caller our loop had and lost."""
    if call_id:
        try:
            async with asyncio.timeout(TRANSFER_LOOK_S):
                await note_phone_rung(call_id)
        except TimeoutError:
            log.warning("phone_rung_unnoted", extra={"error": "TimeoutError"})
    return plivo_phone_document(
        to=found[0],
        caller_id=found[1],
        result_address=callback_address(
            get_settings().webhook_base_url, "plivo", "phone-result", ref=ref
        ),
        picked_up=picked_up,
        sorry=sorry,
    )


async def _had(call_id: str) -> bool | None:
    """Has our loop had this person? None when it cannot be said."""
    try:
        async with asyncio.timeout(UNTAKEN_LOOK_S):
            return await loop_has_had(call_id)
    except Exception as exc:
        log.warning("untaken_caller_unread", extra={"error": type(exc).__name__})
        return None


async def _was_ours(call_id: str) -> bool:
    """False when it cannot be said: a sentence too many is better than silence."""
    return bool(await _had(call_id))


async def _plivo_instead(
    fields: dict[str, Any], call_id: str, *, why: Untaken | None = None
) -> str:
    """For a line that is still ringing."""
    if why is not None:
        await note_untaken(call_id, why)
    found = await _phone_instead(fields)
    log.info("caller_not_taken", extra={"reason": why or "no_address", "rung": found is not None})
    if found is not None:
        return await _ring_the_phone(found, call_id, picked_up=False)
    return _HANG_UP


_WHY: Final[dict[LoopStanding, Untaken]] = {"down": "loop_down", "full": "loop_full"}


# --- Plivo --------------------------------------------------------------------------------------


@router.api_route("/plivo/answer", methods=["GET", "POST"], include_in_schema=False)
async def plivo_answer(request: Request, ref: _RefParam = "") -> Response:
    started = time.perf_counter()
    await _admit(request, "plivo")
    fields = await carrier_fields(request)
    call_id = _word(fields, "CallUUID")
    ours = _known_ref(ref)
    document = _HANG_UP
    standing, place = await _loop_stands()
    if call_id and standing != "takes_calls":
        # Somebody we rang is let go at once. Every dial asked the loop first (`engine/pipecat`),
        # so it has gone since.
        document = _OVER if ours else await _plivo_instead(fields, call_id, why=_WHY[standing])
    elif call_id:
        try:
            document = plivo_stream_document(
                stream_address(
                    get_settings(), "plivo", claim=_claim(fields, ours, call_id), place=place
                ),
                then=_stream_over_address(ours, tried=place),
            )
        except ProblemError as exc:
            _not_answerable("plivo", exc)
            if not ours:
                document = await _plivo_instead(fields, call_id)
    return _measure(Response(document, media_type=_XML), started)


def _stream_over_address(ref: str = "", *, again: int = 0, tried: LoopPlace | None = None) -> str:
    """`ref` for a call we placed, whose person is nobody's caller. `again`: how many times this
    call's caller has been connected again, this stream included. `tried`: where the stream goes,
    said only while another place could take the call if that one does not."""
    more = {"again": str(again)} if again else {}
    if tried == "own_server" and cloud_stands_in(get_settings()):
        more["tried"] = tried
    return callback_address(
        get_settings().webhook_base_url, "plivo", "stream-over", ref=ref, **more
    )


#: The count in the address, written by `_stream_over_address`.
_AgainParam = Annotated[str, Query(pattern=r"^\d?$")]
_TriedParam = Annotated[str, Query(pattern=r"^(own_server)?$")]


@router.api_route("/plivo/stream-over", methods=["GET", "POST"], include_in_schema=False)
async def plivo_stream_over(
    request: Request,
    tasks: BackgroundTasks,
    ref: _RefParam = "",
    again: _AgainParam = "",
    tried: _TriedParam = "",
) -> Response:
    """A stream has closed and the person is still there. Our loop said it was leaving them: the
    call is finished. It lost them: they are connected again, up to `own_loop_reconnects` times. It
    never had them: it was gone, had no room, or our API would not open the call."""
    started = time.perf_counter()
    await _admit(request, "plivo")
    fields = await carrier_fields(request)
    call_id = _word(fields, "CallUUID")
    document = _OVER
    if call_id and _word(fields, "CallStatus").lower() != _GONE:
        document = await _after_stream(
            fields,
            call_id,
            _known_ref(ref),
            made=int(again or 0),
            tasks=tasks,
            next_place="pipecat_cloud" if tried and cloud_stands_in(get_settings()) else None,
        )
    return _measure(Response(document, media_type=_XML), started)


async def _after_stream(
    fields: dict[str, Any],
    call_id: str,
    ours: str,
    *,
    made: int,
    tasks: BackgroundTasks,
    next_place: LoopPlace | None = None,
) -> str:
    """`made`: the times this caller was connected again before. It is counted here, in the address
    the phone company is given, and not only by our API, because a stream that dies before our API
    has opened it is counted by nobody else: a loop that takes callers and drops each at once would
    otherwise be handed the same one for ever.

    `next_place`: Pipecat Cloud, when the stream was to our own server and that one may stand in. A
    caller our server never had is sent there at once, before any reading says our server is down;
    one it lost is given back to it first, because a loop that died is there again in two
    seconds."""
    lost = await held(call_id)
    if lost is None and ours and next_place is None:
        return _OVER
    had = await _had(call_id) if lost is None else None
    if had:
        return _OVER
    # Only where it is certain: a person whose call was finished is never connected again.
    if had is False and next_place is not None and not await was_refused(call_id):
        try:
            address = stream_address(
                get_settings(), "plivo", claim=_claim(fields, ours, call_id), place=next_place
            )
        except ProblemError as exc:
            _not_answerable("plivo", exc)
        else:
            log.info("caller_sent_to_stand_in", extra={"reason": "stream_closed"})
            return plivo_stream_document(address, then=_stream_over_address(ours))
    if lost is None and ours:
        return _OVER
    allowed = get_settings().own_loop_reconnects
    if lost is not None and lost.broke:
        # The call's report raises its own alarm, which names what broke.
        log.warning("caller_not_connected_again", extra={"error": "loop_could_not_begin"})
    elif lost is not None and (not lost.again or made >= allowed):
        _reconnects_used_up(allowed)
    elif lost is not None and (now := await _loop_stands())[0] == "takes_calls":
        place = next_place if made and next_place is not None else now[1]
        try:
            claim = again_claim(lost.ref, carrier_call_id=call_id)
            document = plivo_stream_document(
                stream_address(get_settings(), "plivo", claim=claim, place=place),
                then=_stream_over_address(ours, again=made + 1, tried=place),
                after_a_moment=True,
            )
        except (ProblemError, ValueError) as exc:
            log.warning("caller_not_connected_again", extra={"error": type(exc).__name__})
        else:
            log.info("caller_connected_again", extra={"times": made + 1})
            return document
    if ours:
        # Somebody we rang: the business's own phone is for its callers.
        return _OVER
    found = await _phone_instead(fields)
    log.info("caller_not_taken", extra={"reason": "stream_closed", "rung": found is not None})
    if found is None:
        return _SORRY
    if lost is not None:
        tasks.add_task(_note_phoned, "plivo", call_id, lost)
    return await _ring_the_phone(
        found, call_id, picked_up=True, ref=lost.ref if lost is not None else ""
    )


def _reconnects_used_up(allowed: int) -> None:
    alert(
        "ROUTE_HANDLER",
        "voice_reconnects_used_up",
        detail=f"a caller's line to our call service broke again after being connected again "
        f"{allowed} time(s), the most the console allows in one call, so they were put through to "
        "their business's phone or told the call cannot go on. Several of these together mean the "
        "call service keeps losing calls: check its health and its restarts.",
        episode="voice_reconnects_used_up",
        carrier="plivo",
    )


async def _note_phoned(carrier: CarrierName, call_id: str, lost: HeldCaller) -> None:
    """From now on no agent is on this call, though the phone company still has it. Noted after
    the document has gone, like `_note_person_leg`."""
    told = {
        "CallUUID" if carrier == "plivo" else "CallSid": call_id,
        "CallStatus": "in-progress",
        "phoned_at": str(int(time.time())),
    }
    try:
        await _take_in(
            told,
            Response(),
            carrier,
            lost.ref,
            kind="phoned",
            started=time.perf_counter(),
            meter=_AFTER_THE_DOCUMENT,
        )
    except Exception as exc:
        # The call is then charged for longer than the agent was on it, so it is said.
        alert("ROUTE_HANDLER", "voice_phoned_unnoted", detail=type(exc).__name__, carrier=carrier)


@router.api_route("/plivo/hand-over", methods=["GET", "POST"], include_in_schema=False)
async def plivo_hand_over(
    request: Request,
    ref: _RefParam = "",
    claim: _RefParam = "",
    signature: _RefParam = "",
    transfer: _TransferParam = "1",
) -> Response:
    started = time.perf_counter()
    await _admit(request, "plivo")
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
    await _admit(request, "plivo")
    who = read_claim(claim, signature)
    if who is None or not who.forwards or not who.to_number:
        log.warning("carrier_forward_unsigned")
        return _measure(Response(_HANG_UP, media_type=_XML), started)
    document = plivo_forward_document(to=who.to_number.lstrip("+"))
    return _measure(Response(document, media_type=_XML), started)


def _trouble_line() -> str:
    """The loop's own "something behind the call failed" line, in English: no agent's language is
    known here, and Plivo's `<Speak>` voice is not one of ours."""
    return voice_lines.said("trouble", voice_lines.ENGLISH).text


@router.api_route("/plivo/answer-fallback", methods=["GET", "POST"], include_in_schema=False)
async def plivo_answer_fallback(request: Request) -> Response:
    """Plivo asks the application's `fallback_answer_url` when our answer address failed or did not
    answer in time (plivo.com/docs/account/api/application, read 11 Dec 2026), so nothing here
    may depend on the loop or on the address that just failed. A caller whose business gave a
    phone is put through to it; anybody else hears one line and the call ends."""
    started = time.perf_counter()
    await _admit(request, "plivo")
    fields = await carrier_fields(request)
    alert(
        "ROUTE_HANDLER",
        "voice_answer_fallback_used",
        detail="a call's answer address failed or was too slow, and the phone company used the "
        "fallback: the caller was put through to their business's phone or heard the trouble "
        "line. Check voice-runtime's health and its answer timings.",
        carrier="plivo",
    )
    line = _trouble_line()
    found = None
    if not _word(fields, "Direction").lower().startswith("outbound"):
        found = await _phone_instead(fields)
    log.info("caller_answered_by_fallback", extra={"rung": found is not None})
    if found is not None:
        document = await _ring_the_phone(
            found, _word(fields, "CallUUID"), picked_up=True, sorry=line
        )
    else:
        document = (
            '<?xml version="1.0" encoding="UTF-8"?><Response>'
            f"<Speak>{escape(line)}</Speak><Hangup/></Response>"
        )
    return _measure(Response(document, media_type=_XML), started)


#: Stream status events, as Plivo's pages name them. The reference and guide say `started`,
#: `stopped`, `failed`; the best-practices page says `StartStream`, `StopStream`, `DroppedStream`
#: and `DegradedStream` (a slow socket filling the 40 s buffer to 30, 60 or 90%)
#: (plivo.com/docs/voice-agents/audio-streaming/concepts/audio-streaming-reference and
#: .../best-practices, read 11 Dec 2026). Both spellings are taken until a real one is seen.
_STREAM_FINE: Final = frozenset({"started", "stopped", "startstream", "stopstream"})
_STREAM_BROKE: Final = frozenset({"failed", "droppedstream"})
_STREAM_SLOW: Final = frozenset({"degradedstream"})
#: Plivo repeats callbacks; one stream's event is alarmed once ("stream: StreamID + event",
#: plivo.com/docs/voice/concepts/callbacks).
_STREAM_SEEN_S: Final = 24 * 3600


@router.api_route("/plivo/stream-status", methods=["GET", "POST"], include_in_schema=False)
async def plivo_stream_status(request: Request) -> Response:
    """What became of a call's audio stream. A stream that never connected or broke is alarmed;
    the caller is looked after by what follows the stream (`plivo_stream_over`), so this only
    tells us. Every event is logged by ids alone; an event of a name we do not know is logged,
    never refused."""
    started = time.perf_counter()
    await _admit(request, "plivo")
    fields = await carrier_fields(request)
    event = _word(fields, "Event")
    call_id = _word(fields, "CallUUID")
    stream_id = _word(fields, "StreamID", "StreamId", "stream_id")
    reason = _word(fields, "StatusReason")
    erred = bool(_word(fields, "Error"))
    said = {"call_id": call_id, "stream_id": stream_id, "event": event, "reason": reason}
    kind = event.lower()
    if kind in _STREAM_BROKE or (kind in _STREAM_FINE and erred):
        if await _first_word_of(stream_id or call_id, kind):
            alert(
                "ROUTE_HANDLER",
                "voice_stream_failed",
                detail="a call's audio stream did not connect to our call service, or broke "
                "during the call. The caller was handed on by what follows the stream."
                + (f" Plivo's reason: {reason}." if reason else ""),
                carrier="plivo",
                carrier_call_id=call_id,
            )
        log.warning("carrier_stream_broke", extra=said)
    elif kind in _STREAM_SLOW:
        log.warning("carrier_stream_slow", extra=said)
    elif kind in _STREAM_FINE:
        log.info("carrier_stream_event", extra=said)
    else:
        log.warning("carrier_stream_event_unknown", extra=said)
    return _measure(Response(status_code=200), started)


async def _first_word_of(stream: str, kind: str) -> bool:
    """Is this the first time this stream's event is told? True when it cannot be said: an alarm
    twice is better than none."""
    if not stream:
        return True
    try:
        async with asyncio.timeout(READING_LOOK_S):
            first = await get_redis().set(
                f"whyb:voice:stream_event:{stream}:{kind}", "1", ex=_STREAM_SEEN_S, nx=True
            )
    except (RedisError, TimeoutError) as exc:
        log.warning("carrier_stream_event_unkept", extra={"error": type(exc).__name__})
        return True
    return bool(first)


#: `workers/new_numbers.check_number_application_now`. A literal for `scripts/check_job_wiring`.
PAPERS_JOB = "check_number_application_now"


@router.api_route("/plivo/papers", methods=["GET", "POST"], include_in_schema=False)
async def plivo_papers(request: Request, application: _RefParam = "") -> Response:
    """Plivo tells us a business application's status changed. Its pages do not name the fields it
    sends (plivo.com/docs/numbers/compliance, read 11 Dec 2026), so none is read: `application` is
    the alias we filed it under and wrote into this address ourselves (`PlivoPapers.send`). The
    reading itself is a worker's, as the quarter-hourly one is; this only makes it sooner. With no
    alias, every open application is read."""
    started = time.perf_counter()
    await _admit(request, "plivo")
    nonce = keyable(request.headers.get(NONCE_HEADER, "")) or ""
    try:
        await enqueue(
            PAPERS_JOB,
            {"application": application},
            job_id=job_id_for(PAPERS_JOB, application or "all", nonce),
        )
    except (RedisError, OSError) as exc:
        # The quarter-hourly reading still comes.
        log.warning("number_application_callback_unqueued", extra={"error": type(exc).__name__})
    log.info("number_application_callback", extra={"named": bool(application)})
    return _measure(Response(status_code=200), started)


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
    await _admit(request, "plivo")
    fields = await carrier_fields(request)
    call_id = _word(fields, "DialALegUUID", "CallUUID")
    status = _word(fields, "DialStatus").lower()
    document = _OVER
    if call_id and status in _COMES_BACK and _known_ref(ref):
        document = _SORRY
        try:
            standing, place = await _loop_stands()
            if standing == "takes_calls":
                document = plivo_stream_document(
                    stream_address(
                        get_settings(),
                        "plivo",
                        claim=came_back_claim(ref, carrier_call_id=call_id),
                        place=place,
                    ),
                    then=_stream_over_address(),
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


# --- Plivo: the warm hand-over (`engine/plivo_mpc`) ------------------------------------------

#: `workers/warm_hand_over.settle_warm_hand_over`. A literal for `scripts/check_job_wiring`.
WARM_JOB = "settle_warm_hand_over"
#: The multiparty call's events we act on (plivo.com/docs/voice/xml/multiparty-call, "Status
#: Callback Events", read 11 Dec 2026). Roles are compared in lower case: the object spells them
#: `Agent`, the API takes `agent`.
_JOINED: Final = "participantjoin"
_LEFT: Final = "participantexit"
#: A call status that says a leg is over (`plivo/voice_api_calls.md`, `CallStatus`), under either
#: spelling of a cancel.
_LEG_OVER: Final = call_words.Live(
    lambda: frozenset(w.lower() for w in call_words.words("carrier_routes._LEG_OVER"))
)


def _room_of(ref: str, transfer: str) -> str:
    """The room a warm hand-over's addresses are about; empty for a ref that is not ours."""
    known = _known_ref(ref)
    if not known:
        return ""
    return warm.room_name(UUID(known.rsplit(":", 1)[1]), int(transfer))


def plivo_warm_caller_document(*, room: str, hold: str, room_events: str, after: str) -> str:
    """The caller waits in their room, which starts only when the person joins it, so the caller
    hears nothing of the person until then; the room ends when the caller leaves it. Then what
    follows the room asks `after` what the call does next (plivo.com/docs/voice/xml/
    multiparty-call, read 11 Dec 2026: a participant added by XML goes on to the next element)."""
    cfg = get_settings()
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response>'
        f'<MultiPartyCall role="Customer" maxDuration="{cfg.hand_over_max_minutes * 60}" '
        'startMpcOnEnter="false" endMpcOnExit="true" enterSound="none" exitSound="none" '
        f"waitMusicUrl={quoteattr(hold)} "
        f'statusCallbackUrl={quoteattr(room_events)} statusCallbackMethod="POST" '
        'statusCallbackEvents="participant-state-changes">'
        f"{escape(room)}</MultiPartyCall><Redirect>{escape(after)}</Redirect></Response>"
    )


@router.api_route("/plivo/warm-caller", methods=["GET", "POST"], include_in_schema=False)
async def plivo_warm_caller(
    request: Request, ref: _RefParam = "", transfer: _TransferParam = "1"
) -> Response:
    started = time.perf_counter()
    await _admit(request, "plivo")
    room = _room_of(ref, transfer)
    document = _OVER
    if room:
        at = warm.addresses(ref, int(transfer))
        document = plivo_warm_caller_document(
            room=room, hold=at["hold"], room_events=at["room"], after=at["after"]
        )
    return _measure(Response(document, media_type=_XML), started)


@router.api_route("/plivo/warm-hold", methods=["GET", "POST"], include_in_schema=False)
async def plivo_warm_hold(request: Request) -> Response:
    """What the caller hears while the person is rung. A hold address "must return XML with
    Play, Speak, or Wait elements", not the audio itself (the guide above)."""
    started = time.perf_counter()
    await _admit(request, "plivo")
    cfg = get_settings()
    music = cfg.warm_hand_over_hold_music_url
    sound = (
        f'<Play loop="0">{escape(music)}</Play>'
        if music
        else f'<Wait length="{cfg.hand_over_ring_seconds + cfg.warm_hand_over_accept_seconds}"/>'
    )
    document = f'<?xml version="1.0" encoding="UTF-8"?><Response>{sound}</Response>'
    return _measure(Response(document, media_type=_XML), started)


@router.api_route("/plivo/warm-whisper", methods=["GET", "POST"], include_in_schema=False)
async def plivo_warm_whisper(
    request: Request, ref: _RefParam = "", transfer: _TransferParam = "1"
) -> Response:
    """What the person hears before pressing the key, said twice so a first "hello?" does not
    cover it. Lost words still tell them a caller is waiting and which key takes the call."""
    started = time.perf_counter()
    await _admit(request, "plivo")
    room = _room_of(ref, transfer)
    words = (await warm.whisper(room) if room else None) or spoken_lines.lines("whisper")[
        voice_lines.ENGLISH
    ].format(about="", key=get_settings().warm_hand_over_accept_key)
    document = (
        '<?xml version="1.0" encoding="UTF-8"?><Response>'
        f'<Speak loop="2">{escape(words)}</Speak></Response>'
    )
    return _measure(Response(document, media_type=_XML), started)


@router.post("/plivo/warm-room", include_in_schema=False)
async def plivo_warm_room(
    request: Request,
    tasks: BackgroundTasks,
    ref: _RefParam = "",
    transfer: _TransferParam = "1",
) -> Response:
    """Who joined and who left the room. The person joining is kept, so the caller's leaving is
    known as a conversation; the caller leaving is the end of the person's part, noted after the
    answer, and lets go of a person who never joined."""
    started = time.perf_counter()
    await _admit(request, "plivo")
    fields = await carrier_fields(request)
    room = _room_of(ref, transfer)
    event = _word(fields, "EventName").lower()
    role = _word(fields, "ParticipantRole").lower()
    if room and event == _JOINED and role == "agent":
        await warm.note_joined(room)
    elif room and event == _LEFT and role == "customer":
        joined = await warm.joined_at(room)
        if joined is not None:
            status, talked = "completed", str(max(0, int(time.time()) - joined))
        else:
            status = "no-answer" if await warm.unanswered(room) else "cancel"
            talked = ""
            await _settle_warm(room, ref, "caller_left")
        caller = _word(fields, "ParticipantCallUUID")
        person = {"DialALegUUID": caller, "DialStatus": status, "transfer": transfer}
        if talked:
            person["DialBLegDuration"] = talked
        tasks.add_task(_note_person_leg, person, _known_ref(ref))
    log.info("carrier_warm_room_event", extra={"event": event, "role": role})
    return _measure(Response(status_code=200), started)


@router.post("/plivo/warm-person", include_in_schema=False)
async def plivo_warm_person(
    request: Request, ref: _RefParam = "", transfer: _TransferParam = "1"
) -> Response:
    """The person's own leg. Over before they joined, the caller should not wait for the deadline:
    a worker ends the room, and does nothing if they joined after all."""
    started = time.perf_counter()
    await _admit(request, "plivo")
    fields = await carrier_fields(request)
    room = _room_of(ref, transfer)
    if room and _word(fields, "CallStatus", "Status").lower() in _LEG_OVER():
        await _settle_warm(room, ref, "person_gone")
    return _measure(Response(status_code=200), started)


async def _settle_warm(room: str, ref: str, why: str) -> None:
    try:
        await enqueue(
            WARM_JOB,
            {"room": room, "ref": ref, "why": why},
            job_id=job_id_for(WARM_JOB, room, why),
        )
    except (RedisError, OSError) as exc:
        # Its deadline still comes.
        log.warning("warm_hand_over_unqueued", extra={"why": why, "error": type(exc).__name__})


@router.api_route("/plivo/warm-after", methods=["GET", "POST"], include_in_schema=False)
async def plivo_warm_after(
    request: Request, ref: _RefParam = "", transfer: _TransferParam = "1"
) -> Response:
    """The caller's room has ended and they are still on the line. They talked to the person: the
    call ends. Nobody joined, or it cannot be said: they go back to the agent, as after a plain
    transfer nobody picked up (`plivo_hand_over_after`)."""
    started = time.perf_counter()
    await _admit(request, "plivo")
    fields = await carrier_fields(request)
    call_id = _word(fields, "CallUUID")
    room = _room_of(ref, transfer)
    document = _OVER
    live = _word(fields, "CallStatus").lower() != _GONE
    if call_id and room and live and await warm.joined_at(room) is None:
        document = _SORRY
        try:
            standing, place = await _loop_stands()
            if standing == "takes_calls":
                document = plivo_stream_document(
                    stream_address(
                        get_settings(),
                        "plivo",
                        claim=came_back_claim(_known_ref(ref), carrier_call_id=call_id),
                        place=place,
                    ),
                    then=_stream_over_address(),
                )
        except ProblemError as exc:
            _not_answerable("plivo", exc)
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
    request: Request, response: Response, ref: _RefParam = "", transfer: _TransferParam = "1"
) -> dict[str, str]:
    return await _callback(request, response, "plivo", ref, kind="person", transfer=transfer)


#: The words that say how long the business's phone was on the call: its hang-up, which carries the
#: seconds, or that nobody took it. `completed` carries no seconds, so it waits for the hang-up.
_PHONE_TOLD: Final = _COMES_BACK | {"cancel", "canceled", "hangup"}


@router.post(
    "/plivo/phone-result",
    status_code=202,
    response_model=WebhookAckOut,
    response_model_exclude_none=True,
    include_in_schema=False,
)
async def plivo_phone_result(
    request: Request, response: Response, ref: _RefParam = ""
) -> dict[str, str]:
    """The business's own phone, rung in our loop's place: its leg is ours to pay for."""
    started = time.perf_counter()
    await _admit(request, "plivo")
    fields = await carrier_fields(request)
    if _word(fields, *_PERSON_FIELDS[1]).lower() not in _PHONE_TOLD:
        return acknowledge_ignored(
            response, started, ENGINE, reason="the phone's leg is not over", meter=WEBHOOK_ACK
        )
    return await _take_in(
        fields,
        response,
        "plivo",
        _known_ref(ref),
        kind="phone",
        started=started,
        meter=WEBHOOK_ACK,
    )


# --- Exotel -------------------------------------------------------------------------------------


@router.api_route("/exotel/answer", methods=["GET", "POST"], include_in_schema=False)
async def exotel_answer(request: Request) -> Response:
    """The Voicebot step asks where this call's audio goes."""
    started = time.perf_counter()
    await _admit(request, "exotel")
    fields = await carrier_fields(request)
    call_id = _word(fields, "CallSid")
    if not call_id:
        raise ProblemError(
            kind="validation",
            code="carrier_call_unnamed",
            title="No call was named",
            detail="The phone company did not say which call this is.",
        )
    standing, place = await _loop_stands()
    if standing != "takes_calls":
        # An address is all this step can be given. Ours refuses the stream at once, and the flow
        # goes on to its Connect step (`exotel_hand_over`), or ends.
        await note_untaken(call_id, _WHY[standing])
    try:
        address = stream_address(
            get_settings(),
            "exotel",
            claim=_claim(fields, "", call_id),
            sample_rate=8000,
            place=place,
        )
    except ProblemError as exc:
        _not_answerable("exotel", exc)
        raise
    return _measure(JSONResponse({"url": address}), started)


@router.get("/exotel/hand-over", include_in_schema=False)
async def exotel_hand_over(request: Request, tasks: BackgroundTasks) -> Response:
    """The Connect step after our Voicebot asks who to ring, on every call that reaches it. Our
    API left a name only if the agent was putting the caller through. A caller our loop never took
    is put through to the phone the business gave; anybody else gets "an empty destination", which
    dials nobody and ends the call
    (`own-loop-findings/2026-12-03/exotel/connect-applet-for-agent-handover.md`)."""
    started = time.perf_counter()
    await _admit(request, "exotel")
    fields = await carrier_fields(request)
    call_id = _word(fields, "CallSid")
    to, shown, ref = "", "", ""
    if (who := await _waiting_transfer(call_id)) is not None:
        to, shown, ref = who.to_number, who.from_number, who.engine_call_id or ""
    elif call_id and not _word(fields, "Direction").lower().startswith("outbound"):
        # Its flow cannot open a second stream for a caller our loop lost, so their business's phone
        # is rung for them as for one it never had.
        lost = await held(call_id)
        if (lost is not None or not await _was_ours(call_id)) and (
            found := await _phone_instead(fields)
        ) is not None:
            to, shown = found
            if lost is not None:
                # Its flow says nothing when a call that came in is over, so what it says of this
                # phone is how ours ends.
                ref = lost.ref
                tasks.add_task(_note_phoned, "exotel", call_id, lost)
    if not to:
        return _measure(JSONResponse({"destination": {"numbers": []}}), started)
    cfg = get_settings()
    return _measure(
        JSONResponse(
            {
                "fetch_after_attempt": False,
                "destination": {"numbers": [to]},
                "outgoing_phone_number": shown,
                "record": False,
                "max_ringing_duration": cfg.hand_over_ring_seconds,
                "max_conversation_duration": min(
                    cfg.hand_over_max_minutes * 60, _EXOTEL_TALK_MAX_S
                ),
                "music_on_hold": {"type": "operator_tone"},
                "dial_passthru_event_url": callback_address(
                    cfg.webhook_base_url, "exotel", "hand-over-result", ref=ref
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
    await _admit(request, "exotel")
    fields = await carrier_fields(request)
    if not _known_ref(ref):
        return acknowledge_ignored(
            response, started, ENGINE, reason="rung in our loop's place", meter=WEBHOOK_ACK
        )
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
        await _admit(request, carrier)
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
    named, stated = _PERSON_FIELDS if kind in ("person", "phone") else _CALL_FIELDS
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
    "PAPERS_JOB",
    "WARM_JOB",
    "carrier_fields",
    "plivo_forward_document",
    "plivo_hand_over_document",
    "plivo_phone_document",
    "plivo_stream_document",
    "plivo_warm_caller_document",
    "router",
]
