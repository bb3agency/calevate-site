"""The phone carriers our own call loop dials and answers on: Plivo and Exotel (D-1097).

`ENGINE=pipecat` needs four things of a carrier: place a call whose audio goes to our loop,
send a ringing number's audio there too, end a call, and rent and route numbers. Each carrier
class here is those four and nothing else, so which one a deployment uses is the console
setting `carrier` and no caller knows.

VERIFIED-VENDOR-DOCS, read 2 Dec 2026, under `own-loop-findings/2026-12-02/`: Plivo
`plivo/voice_api_calls.md`, `plivo/numbers_*.md`, `plivo/account_api_application.md`;
Exotel `exotel/agentstream_connect-voice-ai.md`, `exotel/exophones_api-reference_*.md`.

WHO HANGS UP. Both carriers end a call when its audio stream closes: Plivo because
`keepCallAlive` holds the call for the stream and nothing follows it in the document
(`plivo/voice-agents_audio-streaming_xml_stream.md`, "Keep Call Alive"), Exotel because the
stream is the whole call. So the loop needs no carrier credential: it closes its socket.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Protocol
from urllib.parse import quote, urlencode
from xml.sax.saxutils import escape, quoteattr

import httpx
from calevate_shared.carrier import CALLBACK_SECRET_PARAM
from calevate_shared.config import Settings
from calevate_shared.engine import (
    E164,
    AvailableNumber,
    NumberSearch,
    NumberSpec,
    ProvisionedNumber,
)
from calevate_shared.events import CallStatus
from calevate_shared.voice_session import CarrierName

from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.engine.vendor_http import REQUEST_TIMEOUT_S, EngineRejectedError, vendor_request
from apps.api.reliability.engine_intake_keys import engine_callback_secret, sign_call_claim

#: Where carriers reach voice-runtime, under `Settings.webhook_base_url`.
CARRIER_PATH: Final = "/hooks/v1/carrier"
#: The claim of a call that came in: the carrier's own id, because nothing of ours exists yet.
INBOUND_CLAIM: Final = "in"
#: How long a dialled phone rings before it counts as unanswered.
RING_SECONDS: Final = 30


@dataclass(frozen=True, slots=True)
class CarrierEvent:
    """What a carrier said about one call, in our words."""

    carrier: CarrierName
    carrier_call_id: str
    status: CallStatus
    terminal: bool
    #: Our own id of the call, when the address it posted to carried one.
    engine_call_id: str | None = None
    from_number: str = ""
    to_number: str = ""
    answered_at: datetime | None = None
    ended_at: datetime | None = None
    duration_s: int | None = None
    cause: str = ""


def stream_address(
    cfg: Settings, carrier: CarrierName, *, claim: str, sample_rate: int | None = None
) -> str:
    """The `wss://` address this one call's audio goes to. Pipecat Cloud's gateway and our own
    server take the same path (`pipecat/pipecat-cloud_guides_regions.md`); the claim and its
    signature ride in `body`, which the gateway hands to the loop unread."""
    if not cfg.voice_worker_stream_url:
        raise ProblemError(
            kind="dependency",
            code="voice_worker_not_configured",
            title="Our call service has no address",
            detail="VOICE_WORKER_STREAM_URL is not set, so a call's audio has nowhere to go.",
            remediation="Set the call service address in the ops console.",
        )
    body = base64.urlsafe_b64encode(
        json.dumps({"c": claim, "s": sign_call_claim(claim)}, separators=(",", ":")).encode()
    ).decode()
    query: dict[str, str] = {"body": body}
    if cfg.voice_worker_service_host:
        query["serviceHost"] = cfg.voice_worker_service_host
    if sample_rate is not None:
        query["sample-rate"] = str(sample_rate)
    return f"{cfg.voice_worker_stream_url.rstrip('/')}/ws/{carrier}?{urlencode(query)}"


def plivo_stream_document(address: str) -> str:
    """Plivo's answer: the whole call is one two-way stream."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response>'
        '<Stream bidirectional="true" keepCallAlive="true" '
        f'contentType="audio/x-mulaw;rate=8000">{escape(address)}</Stream></Response>'
    )


def plivo_hand_over_document(*, to: E164, caller_id: E164) -> str:
    """Put the caller through to a person, showing the number they rang."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response>'
        f"<Dial callerId={quoteattr(caller_id)}><Number>{escape(to)}</Number></Dial></Response>"
    )


def callback_address(base: str, carrier: CarrierName, event: str, *, ref: str | None = None) -> str:
    query = {CALLBACK_SECRET_PARAM: engine_callback_secret("pipecat")}
    if ref:
        query["ref"] = ref
    return f"{base.rstrip('/')}{CARRIER_PATH}/{carrier}/{event}?{urlencode(query)}"


def _instant(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _seconds(value: object) -> int | None:
    text = str(value).strip() if value is not None else ""
    return int(text) if text.isdigit() else None


def _digits(e164: str) -> str:
    return "".join(ch for ch in e164 if ch.isdigit())


def _plus(number: object) -> str:
    """Both carriers print an Indian number without its `+`, Exotel also with a leading 0."""
    digits = _digits(str(number or ""))
    if not digits:
        return ""
    if digits.startswith("0") and len(digits) == 11:
        digits = f"91{digits[1:]}"
    elif len(digits) == 10:
        digits = f"91{digits}"
    return f"+{digits}"


#: `CallStatus` on a Plivo callback (`plivo/voice_api_calls.md`), and Exotel's `Status`
#: (`exotel/agentstream_connect-voice-ai.md`).
_STATUSES: Final[dict[str, CallStatus]] = {
    "queued": "queued",
    "ringing": "ringing",
    "in-progress": "in_progress",
    "answered": "in_progress",
    "completed": "completed",
    "busy": "busy",
    "no-answer": "no_answer",
    "timeout": "no_answer",
    "cancel": "failed",
    "canceled": "failed",
    "failed": "failed",
}
_OVER: Final = frozenset({"completed", "busy", "no_answer", "failed", "voicemail"})


def read_event(
    carrier: CarrierName, fields: Mapping[str, Any], *, ref: str | None
) -> CarrierEvent | None:
    """One status callback; None when it names no call or no status we know."""
    if carrier == "plivo":
        call_id = str(fields.get("CallUUID") or fields.get("RequestUUID") or "")
        stated = str(fields.get("CallStatus") or "").lower()
        duration = _seconds(fields.get("BillDuration")) or _seconds(fields.get("Duration"))
        answered, ended = _instant(fields.get("AnswerTime")), _instant(fields.get("EndTime"))
        cause = str(fields.get("HangupCauseName") or fields.get("HangupCause") or "")
    else:
        call_id = str(fields.get("CallSid") or "")
        stated = str(fields.get("Status") or fields.get("CallStatus") or "").lower()
        duration = _seconds(fields.get("ConversationDuration")) or _seconds(
            fields.get("DialCallDuration")
        )
        answered, ended = _instant(fields.get("StartTime")), _instant(fields.get("EndTime"))
        cause = ""
    status = _STATUSES.get(stated)
    if not call_id or status is None:
        return None
    if status == "completed" and carrier == "plivo" and answered is None and not duration:
        # Plivo ends an unanswered ring as `completed` when the far end cancels it.
        status = "no_answer"
    return CarrierEvent(
        carrier=carrier,
        carrier_call_id=call_id,
        status=status,
        terminal=status in _OVER,
        engine_call_id=ref,
        from_number=_plus(fields.get("From") or fields.get("CallFrom")),
        to_number=_plus(fields.get("To") or fields.get("CallTo")),
        answered_at=answered,
        ended_at=ended,
        duration_s=duration,
        cause=cause[:64],
    )


class Carrier(Protocol):
    name: CarrierName
    #: A live caller can be put through to a person's phone.
    hands_over: bool

    def ready(self) -> bool: ...

    async def dial(self, *, to: E164, caller_id: E164, ref: str, time_limit_s: int) -> str: ...

    async def hang_up(self, carrier_call_id: str) -> bool: ...

    async def hand_over(self, carrier_call_id: str, *, to: E164, caller_id: E164) -> None: ...

    async def search(self, query: NumberSearch) -> Sequence[AvailableNumber]: ...

    async def buy(self, spec: NumberSpec) -> ProvisionedNumber: ...

    async def release(self, e164: E164, ref: str) -> None: ...

    async def numbers(self) -> Sequence[ProvisionedNumber]: ...

    async def answer_here(self, e164: E164, ref: str, *, on: bool) -> None: ...


def _not_ready(name: str, *keys: str) -> ProblemError:
    return ProblemError(
        kind="dependency",
        code="carrier_not_configured",
        title="The phone line is not connected",
        detail=f"Our {name} account is not set up here: {', '.join(keys)} missing.",
        remediation=f"Add the {name} credentials in the ops console, then try again.",
    )


def _unusable(what: str) -> ProblemError:
    return ProblemError(
        kind="dependency",
        code="engine_bad_response",
        title="The phone company returned an unusable answer",
        detail=what,
        failure_stage="CORE_LOGIC",
    )


class _Http:
    def __init__(self, client: httpx.AsyncClient | None) -> None:
        self._given = client
        self._client: httpx.AsyncClient | None = client
        self._auth: tuple[str, str] | None = None

    def for_auth(self, base: str, auth: tuple[str, str]) -> httpx.AsyncClient:
        if self._given is not None:
            return self._given
        if self._client is None or self._auth != auth:
            # A key saved in the console reaches the next call without a restart.
            self._client = httpx.AsyncClient(base_url=base, auth=auth, timeout=REQUEST_TIMEOUT_S)
            self._auth = auth
        return self._client


class PlivoCarrier:
    name: CarrierName = "plivo"
    hands_over = True

    _BASE: Final = "https://api.plivo.com"
    #: The one voice application our numbers point at; made on first use, found by name.
    _APPLICATION: Final = "calevate-calls"

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._http = _Http(client)

    def ready(self) -> bool:
        cfg = get_settings()
        return bool(cfg.plivo_auth_id and cfg.plivo_auth_token)

    async def _request(self, method: str, path: str, *, route: str, **kwargs: Any) -> Any:
        cfg = get_settings()
        if not cfg.plivo_auth_id or not cfg.plivo_auth_token:
            raise _not_ready("Plivo", "PLIVO_AUTH_ID", "PLIVO_AUTH_TOKEN")
        return await vendor_request(
            self._http.for_auth(self._BASE, (cfg.plivo_auth_id, cfg.plivo_auth_token)),
            method,
            f"/v1/Account/{cfg.plivo_auth_id}{path}",
            engine="pipecat",
            route=f"plivo:{route}",
            **kwargs,
        )

    async def dial(self, *, to: E164, caller_id: E164, ref: str, time_limit_s: int) -> str:
        base = get_settings().webhook_base_url
        answered = await self._request(
            "POST",
            "/Call/",
            route="/Call/",
            json={
                "from": _digits(caller_id),
                "to": _digits(to),
                "answer_url": callback_address(base, "plivo", "answer", ref=ref),
                "answer_method": "POST",
                "hangup_url": callback_address(base, "plivo", "hangup", ref=ref),
                "hangup_method": "POST",
                "ring_timeout": RING_SECONDS,
                "time_limit": time_limit_s,
            },
        )
        call_id = answered.get("request_uuid")
        if isinstance(call_id, list):
            call_id = call_id[0] if call_id else None
        if not isinstance(call_id, str) or not call_id:
            raise _unusable("The phone company accepted a call without naming it.")
        return call_id

    async def hang_up(self, carrier_call_id: str) -> bool:
        """End a call that is ringing or live; False when it was already over. A dial still
        queued is cancelled through its request (`voice_api_calls.md`, "Cancel a Request")."""
        safe = quote(carrier_call_id, safe="")
        for path in (f"/Call/{safe}/", f"/Request/{safe}/"):
            try:
                await self._request("DELETE", path, route=path.replace(safe, "{id}"))
            except EngineRejectedError as exc:
                if not exc.object_absent:
                    raise
            else:
                return True
        return False

    async def hand_over(self, carrier_call_id: str, *, to: E164, caller_id: E164) -> None:
        """Move the caller's leg to a document that dials the person."""
        address = callback_address(
            get_settings().webhook_base_url,
            "plivo",
            "hand-over",
            ref=f"{_digits(to)}.{_digits(caller_id)}",
        )
        safe = quote(carrier_call_id, safe="")
        await self._request(
            "POST",
            f"/Call/{safe}/",
            route="/Call/{id}/",
            json={"legs": "aleg", "aleg_url": address, "aleg_method": "POST"},
        )

    async def search(self, query: NumberSearch) -> Sequence[AvailableNumber]:
        params: dict[str, Any] = {"country_iso": query.country, "services": "voice", "limit": 20}
        if query.pattern:
            params["pattern"] = query.pattern
        found = await self._request("GET", "/PhoneNumber/", route="/PhoneNumber/", params=params)
        return [
            AvailableNumber(
                e164=_plus(row.get("number")),
                provider="plivo",
                region=str(row.get("city") or row.get("region") or "") or None,
            )
            for row in found.get("objects") or ()
            if isinstance(row, dict) and row.get("voice_enabled") and not row.get("restriction")
        ]

    async def buy(self, spec: NumberSpec) -> ProvisionedNumber:
        """An Indian number is rented under an accepted business application; with none named
        Plivo takes the account's own (`numbers_phone-numbers.md`, "Compliance Errors")."""
        assert spec.e164 is not None
        number = _digits(spec.e164)
        await self._request(
            "POST",
            f"/PhoneNumber/{number}/",
            route="/PhoneNumber/{number}/",
            json={"app_id": await self._application()},
        )
        return ProvisionedNumber(
            e164=spec.e164, provider="plivo", engine_number_ref=number, engine_owned=True
        )

    async def release(self, e164: E164, ref: str) -> None:
        number = _digits(e164)
        await self._request(
            "DELETE", f"/Number/{number}/", route="/Number/{number}/", absent_is_success=True
        )

    async def numbers(self) -> Sequence[ProvisionedNumber]:
        held: list[ProvisionedNumber] = []
        offset = 0
        while True:
            page = await self._request(
                "GET", "/Number/", route="/Number/", params={"limit": 20, "offset": offset}
            )
            rows = [r for r in page.get("objects") or () if isinstance(r, dict)]
            held.extend(
                ProvisionedNumber(
                    e164=_plus(row.get("number")),
                    provider="plivo",
                    engine_number_ref=_digits(str(row.get("number"))),
                    engine_owned=True,
                )
                for row in rows
                if row.get("voice_enabled")
            )
            offset += len(rows)
            total = (page.get("meta") or {}).get("total_count")
            if not rows or not isinstance(total, int) or offset >= total:
                return held

    async def answer_here(self, e164: E164, ref: str, *, on: bool) -> None:
        number = _digits(e164)
        await self._request(
            "POST",
            f"/Number/{number}/",
            route="/Number/{number}/",
            json={"app_id": await self._application() if on else None},
        )

    async def _application(self) -> str:
        """The application whose answer address is ours, its addresses brought up to date."""
        base = get_settings().webhook_base_url
        wanted = {
            "answer_url": callback_address(base, "plivo", "answer"),
            "answer_method": "POST",
            "hangup_url": callback_address(base, "plivo", "hangup"),
            "hangup_method": "POST",
        }
        page = await self._request(
            "GET",
            "/Application/",
            route="/Application/",
            params={"app_name": self._APPLICATION, "limit": 20},
        )
        for row in page.get("objects") or ():
            if isinstance(row, dict) and row.get("app_name") == self._APPLICATION:
                app_id = str(row.get("app_id"))
                if any(row.get(k) != v for k, v in wanted.items()):
                    await self._request(
                        "POST",
                        f"/Application/{app_id}/",
                        route="/Application/{id}/",
                        json=wanted,
                    )
                return app_id
        made = await self._request(
            "POST",
            "/Application/",
            route="/Application/",
            json={"app_name": self._APPLICATION, **wanted},
        )
        app_id = made.get("app_id")
        if not app_id:
            raise _unusable("The phone company made an application without naming it.")
        return str(app_id)


class ExotelCarrier:
    name: CarrierName = "exotel"
    #: A call placed straight into a stream cannot be put through to a person
    #: (`exotel/agentstream_connect-voice-ai.md`, "When to use").
    hands_over = False

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._http = _Http(client)

    def ready(self) -> bool:
        cfg = get_settings()
        return bool(cfg.exotel_account_sid and cfg.exotel_api_key and cfg.exotel_api_token)

    async def _request(
        self, method: str, path: str, *, route: str, version: str = "v1/Accounts", **kwargs: Any
    ) -> Any:
        cfg = get_settings()
        if not (cfg.exotel_account_sid and cfg.exotel_api_key and cfg.exotel_api_token):
            raise _not_ready("Exotel", "EXOTEL_ACCOUNT_SID", "EXOTEL_API_KEY", "EXOTEL_API_TOKEN")
        return await vendor_request(
            self._http.for_auth(
                f"https://{cfg.exotel_api_host}", (cfg.exotel_api_key, cfg.exotel_api_token)
            ),
            method,
            f"/{version}/{cfg.exotel_account_sid}{path}",
            engine="pipecat",
            route=f"exotel:{route}",
            **kwargs,
        )

    async def dial(self, *, to: E164, caller_id: E164, ref: str, time_limit_s: int) -> str:
        cfg = get_settings()
        answered = await self._request(
            "POST",
            "/Calls/connect",
            route="/Calls/connect",
            data={
                "From": to,
                "CallerId": caller_id,
                "StreamUrl": stream_address(cfg, "exotel", claim=ref, sample_rate=8000),
                "StreamType": "bidirectional",
                "TimeLimit": str(time_limit_s),
                "CustomField": ref[:128],
                "StatusCallback": callback_address(
                    cfg.webhook_base_url, "exotel", "status", ref=ref
                ),
                "StatusCallbackEvents[]": ["answered", "terminal"],
            },
        )
        call_id = (answered.get("Call") or {}).get("Sid")
        if not isinstance(call_id, str) or not call_id:
            raise _unusable("The phone company accepted a call without naming it.")
        return call_id

    async def hang_up(self, carrier_call_id: str) -> bool:
        """Exotel documents no way to end one of these calls from outside; closing the stream
        ends a live one, and a ringing one stops at its ring limit."""
        return False

    async def hand_over(self, carrier_call_id: str, *, to: E164, caller_id: E164) -> None:
        raise ProblemError.business_rule(
            "carrier_cannot_hand_over",
            "This phone line cannot put a caller through to a person.",
        )

    async def search(self, query: NumberSearch) -> Sequence[AvailableNumber]:
        params = {"Contains": query.pattern} if query.pattern else {}
        found = await self._request(
            "GET",
            f"/AvailablePhoneNumbers/{query.country}/Landline",
            route="/AvailablePhoneNumbers/{country}/{type}",
            version="v2_beta/Accounts",
            params=params,
        )
        return [
            AvailableNumber(
                e164=_plus(row.get("phone_number")),
                provider="exotel",
                region=str(row.get("region") or "") or None,
            )
            for row in found.get("data") or ()
            if isinstance(row, dict) and row.get("phone_number")
        ]

    async def buy(self, spec: NumberSpec) -> ProvisionedNumber:
        bought = await self._request(
            "POST",
            "/IncomingPhoneNumbers",
            route="/IncomingPhoneNumbers",
            version="v2_beta/Accounts",
            data={"PhoneNumber": spec.e164},
        )
        ref = bought.get("sid")
        if not isinstance(ref, str) or not ref:
            raise _unusable("The number was bought without an identifier. Do not buy it again.")
        return ProvisionedNumber(
            e164=_plus(bought.get("phone_number")) or str(spec.e164),
            provider="exotel",
            engine_number_ref=ref,
            engine_owned=True,
        )

    async def release(self, e164: E164, ref: str) -> None:
        await self._request(
            "DELETE",
            f"/IncomingPhoneNumbers/{quote(ref, safe='')}",
            route="/IncomingPhoneNumbers/{sid}",
            version="v2_beta/Accounts",
            absent_is_success=True,
        )

    async def numbers(self) -> Sequence[ProvisionedNumber]:
        found = await self._request(
            "GET",
            "/IncomingPhoneNumbers",
            route="/IncomingPhoneNumbers",
            version="v2_beta/Accounts",
        )
        return [
            ProvisionedNumber(
                e164=_plus(row.get("phone_number")),
                provider="exotel",
                engine_number_ref=str(row["sid"]),
                engine_owned=True,
            )
            for row in found.get("data") or found.get("incoming_phone_numbers") or ()
            if isinstance(row, dict) and row.get("sid") and row.get("phone_number")
        ]

    async def answer_here(self, e164: E164, ref: str, *, on: bool) -> None:
        """Point the number at the flow whose Voicebot step asks us for the stream address.
        That one flow is made by hand once, because Exotel has no API that makes it."""
        flow = (get_settings().exotel_flow_id or "").strip()
        if on and not flow:
            raise _not_ready("Exotel", "EXOTEL_FLOW_ID")
        await self._request(
            "PUT",
            f"/IncomingPhoneNumbers/{quote(ref, safe='')}",
            route="/IncomingPhoneNumbers/{sid}",
            version="v2_beta/Accounts",
            data={"VoiceUrl": f"https://my.exotel.com/exoml/start/{flow}" if on else ""},
        )


_CARRIERS: dict[CarrierName, Carrier] = {}


def carrier(name: CarrierName | None = None) -> Carrier:
    """The carrier our loop uses, or one named by a call made on it."""
    wanted = name or get_settings().carrier
    if wanted not in _CARRIERS:
        _CARRIERS[wanted] = PlivoCarrier() if wanted == "plivo" else ExotelCarrier()
    return _CARRIERS[wanted]


def install_carrier(instance: Carrier | None) -> None:
    """Test seam: a carrier over a mock transport, or none."""
    _CARRIERS.clear()
    if instance is not None:
        _CARRIERS[instance.name] = instance


__all__ = [
    "CARRIER_PATH",
    "INBOUND_CLAIM",
    "Carrier",
    "CarrierEvent",
    "ExotelCarrier",
    "PlivoCarrier",
    "callback_address",
    "carrier",
    "install_carrier",
    "plivo_hand_over_document",
    "plivo_stream_document",
    "read_event",
    "stream_address",
]
