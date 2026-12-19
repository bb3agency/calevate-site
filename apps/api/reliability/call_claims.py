"""What the address a phone call's audio goes to says about the call (D-1097).

A carrier is told to send a call's audio to our loop at an address we wrote. Anybody the
address passes can read it, so what it says is signed here and checked before a session is
given out, and it carries nothing a stranger could use: our id of the call, or for a call
that came in the phone company's id with the two numbers hidden inside.

Light on purpose: `apps/voice-runtime` writes these on the answer path (hard rule 3), and the
API reads them when the audio arrives.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import struct
import time
from dataclasses import dataclass
from typing import Final
from urllib.parse import urlencode
from uuid import UUID

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from whyb_shared.carrier import CALLBACK_SECRET_PARAM
from whyb_shared.config import Settings
from whyb_shared.loop_places import LoopPlace, address_of
from whyb_shared.voice_session import CarrierName

from apps.api.core.envelope import Kek
from apps.api.core.errors import ProblemError
from apps.api.reliability.engine_intake_keys import (
    call_claim_key,
    engine_callback_secret,
    intake_ring,
    sign_call_claim,
)

#: Where carriers reach voice-runtime, under `Settings.webhook_base_url`.
CARRIER_PATH: Final = "/hooks/v1/carrier"
CARRIERS: Final[tuple[CarrierName, ...]] = ("plivo", "exotel")

#: How long after it was written a claim may open a call for the first time: the longest ring
#: plus the time a carrier takes to connect the audio. A call already open ignores this.
CLAIM_FRESH_S: Final = 300
#: What Exotel carries of an address's parameters, all of them together
#: (`own-loop-findings/2026-12-02/exotel/agentstream_stream-voicebot-applet.md`, "Custom
#: Parameters": three at most, 256 characters in all). Plivo states no such limit.
EXOTEL_QUERY_MAX: Final = 256
#: Exotel's own rate when an address names none (the same page, "Sample Rate").
_DEFAULT_RATE: Final = 8000
#: The most JSON a WebSocket session's `body` may carry, before base64 (`own-loop-findings/
#: 2026-12-11/pipecat-docs/pipecat-cloud/guides/generic-websocket.md:118`).
BODY_MAX: Final = 4096

_NONCE: Final = 8
#: `+` and the fifteen digits E.164 allows. A longer caller id is no number of ours to match.
_NUMBER_MAX: Final = 16
_PLACED: Final = 1
_INBOUND: Final = 2
_HAND_OVER: Final = 3
_CAME_BACK: Final = 4
#: Live forward addresses outlast `CLAIM_FRESH_S` (a hold lasts until lifted), so the kind they
#: were written with stays 5 and the reconnect claim takes the next one.
_FORWARD: Final = 5
_AGAIN: Final = 6


@dataclass(frozen=True, slots=True)
class CallClaim:
    """What a stream address said about its call, its signature already checked."""

    written_at: int
    #: Our id of a call we placed; None for one that came in, and empty for one we placed whose
    #: carrier could only say so (`unnamed_claim`).
    engine_call_id: str | None
    #: The phone company's id, empty when it had not named the call yet.
    carrier_call_id: str = ""
    from_number: str = ""
    to_number: str = ""
    #: The caller is returning from a transfer nobody picked up.
    came_back: bool = False
    #: The stream our loop had them on broke, and they are connected again.
    again: bool = False
    #: Who a live caller is being put through to: the document that dials them, never a stream.
    hands_over: bool = False
    #: Every call to a number goes to `to_number` while a broken agent's line is held
    #: (`engine/carrier_hold.py`). Not about one call, so it is never judged by `fresh`.
    forwards: bool = False

    def fresh(self, now: float | None = None) -> bool:
        age = (time.time() if now is None else now) - self.written_at
        return -60 <= age <= CLAIM_FRESH_S


# --- packing ----------------------------------------------------------------------------------
#
# A claim is bytes, not text: written as text it and its signature came to about 290 characters
# of an address that may hold 256. Kind, time, the ids at their own size, then the numbers.


def _numbers_mask(key: Kek, head: bytes, nonce: bytes) -> Cipher[modes.CTR]:
    """The cipher over a claim's two phone numbers. It hides and does not authenticate: the
    claim's signature covers every byte of it and is checked first (encrypt, then MAC), and a
    second tag would cost 22 of the characters there are."""
    secret = hmac.new(key.material, b"calevate/call-claim-numbers/v2", hashlib.sha256).digest()
    start = hmac.new(secret, head + nonce, hashlib.sha256).digest()[:16]
    return Cipher(algorithms.AES(secret), modes.CTR(start))


_ABSENT, _HEX, _UUID, _OURS, _TEXT = range(5)


def _pack_id(value: str) -> bytes:
    """An id at its own size: our own call's is two UUIDs, Plivo's one, Exotel's 32 hex digits.
    Anything else travels as it is written."""
    if not value:
        return bytes([_ABSENT])
    for shape, packed in ((_OURS, _packed_ref(value)), (_UUID, _packed_uuid(value))):
        if packed is not None:
            return bytes([shape]) + packed
    if re.fullmatch(r"[0-9a-f]{32}", value):
        return bytes([_HEX]) + bytes.fromhex(value)
    raw = value.encode()
    if len(raw) > 200:
        raise ValueError("a call id of more than 200 bytes")
    return bytes([_TEXT, len(raw)]) + raw


def _packed_uuid(value: str) -> bytes | None:
    try:
        held = UUID(value)
    except ValueError:
        return None
    return held.bytes if str(held) == value else None


def _packed_ref(value: str) -> bytes | None:
    """`pipecat:<tenant>:<call>` (`engine/voice_records.call_ref`)."""
    engine, _, rest = value.partition(":")
    tenant, _, call = rest.partition(":")
    parts = (_packed_uuid(tenant), _packed_uuid(call)) if engine == "pipecat" else (None, None)
    return parts[0] + parts[1] if parts[0] and parts[1] else None


def _unpack_id(raw: bytes) -> tuple[str, bytes]:
    """The id at the front of `raw`, and what follows it. Raises on a cut-off one."""
    shape, rest = raw[0], raw[1:]
    if shape == _ABSENT:
        return "", rest
    if shape == _TEXT:
        size = rest[0]
        return rest[1 : 1 + size].decode(), rest[1 + size :]
    size = 32 if shape == _OURS else 16
    body, after = rest[:size], rest[size:]
    if len(body) < size:
        raise ValueError("cut short")
    if shape == _HEX:
        return body.hex(), after
    if shape == _UUID:
        return str(UUID(bytes=body)), after
    return f"pipecat:{UUID(bytes=body[:16])}:{UUID(bytes=body[16:])}", after


def _encoded(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _claim(kind: int, *ids: str, numbers: tuple[str, str] | None = None) -> str:
    head = struct.pack(">BI", kind, int(time.time())) + b"".join(_pack_id(i) for i in ids)
    if numbers is None:
        return _encoded(head)
    nonce = os.urandom(_NONCE)
    hide = _numbers_mask(intake_ring().active, head, nonce).encryptor()
    stated = ",".join(number.replace(",", "")[:_NUMBER_MAX] for number in numbers)
    hidden = hide.update(stated.encode()) + hide.finalize()
    return _encoded(head + nonce + hidden)


def placed_claim(engine_call_id: str, *, carrier_call_id: str = "") -> str:
    return _claim(_PLACED, engine_call_id, carrier_call_id)


def unnamed_claim(carrier_call_id: str) -> str:
    """A call we placed, at an address that cannot carry our id: the one a flow asks for, which is
    the same for every call in it. It is found by the carrier's own id."""
    return _claim(_PLACED, "", carrier_call_id)


def came_back_claim(engine_call_id: str, *, carrier_call_id: str) -> str:
    return _claim(_CAME_BACK, engine_call_id, carrier_call_id)


def again_claim(engine_call_id: str, *, carrier_call_id: str) -> str:
    return _claim(_AGAIN, engine_call_id, carrier_call_id)


def inbound_claim(carrier_call_id: str, *, from_number: str, to_number: str) -> str:
    return _claim(_INBOUND, carrier_call_id, numbers=(from_number, to_number))


def hand_over_claim(ref: str, *, to: str, caller_id: str) -> str:
    """Who a live caller is being put through to, hidden for the same reason."""
    return _claim(_HAND_OVER, ref, numbers=(caller_id, to))


def forward_claim(*, to: str) -> str:
    """Where every caller of a held number is put through. The address it rides in lives as long
    as the hold and is withdrawn with it."""
    return _claim(_FORWARD, "", numbers=("", to))


def read_claim(claim: str, signature: str) -> CallClaim | None:
    """The claim, or None for one we did not write."""
    key = call_claim_key(claim, signature)
    if key is None:
        return None
    try:
        raw = base64.urlsafe_b64decode(claim + "=" * (-len(claim) % 4))
        kind, written_at = struct.unpack(">BI", raw[:5])
        named, rest = _unpack_id(raw[5:])
        if kind in (_PLACED, _CAME_BACK, _AGAIN):
            carrier_call_id, _ = _unpack_id(rest)
            return CallClaim(
                written_at,
                engine_call_id=named,
                carrier_call_id=carrier_call_id,
                came_back=kind == _CAME_BACK,
                again=kind == _AGAIN,
            )
        if kind not in (_INBOUND, _HAND_OVER, _FORWARD):
            return None
        head = raw[: len(raw) - len(rest)]
        show = _numbers_mask(key, head, rest[:_NONCE]).decryptor()
        numbers = (show.update(rest[_NONCE:]) + show.finalize()).decode()
        from_number, to_number = numbers.split(",")
    except (binascii.Error, IndexError, struct.error, ValueError):
        return None
    return CallClaim(
        written_at,
        engine_call_id=named if kind == _HAND_OVER else None,
        carrier_call_id="" if kind == _HAND_OVER else named,
        from_number=from_number,
        to_number=to_number,
        hands_over=kind == _HAND_OVER,
        forwards=kind == _FORWARD,
    )


def plus(number: object) -> str:
    """Both carriers print an Indian number without its `+`, Exotel also with a leading 0. One that
    has its `+` is whole: `+6581234567` is ten digits too, and no Indian mobile."""
    stated = str(number or "").strip()
    digits = "".join(ch for ch in stated if ch.isdigit())
    if not digits:
        return ""
    if digits.startswith("0") and len(digits) == 11:
        digits = f"91{digits[1:]}"
    elif len(digits) == 10 and not stated.startswith("+"):
        digits = f"91{digits}"
    return f"+{digits}"


def stream_address(
    cfg: Settings,
    carrier: CarrierName,
    *,
    claim: str,
    sample_rate: int | None = None,
    place: LoopPlace | None = None,
) -> str:
    """The `wss://` address this one call's audio goes to, with our signed claim on it, at `place`
    or, with none named, where the console says the loop runs.

    * Our own server: `/ws/{carrier}` on its own name, the claim in `body` (Plivo) or `c`.
    * Pipecat Cloud, Plivo: the generic endpoint, `/ws/generic/{agent}.{organization}?body=`
      (`own-loop-findings/2026-12-11/pipecat-docs/pipecat-cloud/guides/generic-websocket.md:
      37-43`). It relays Plivo's messages to the loop untouched, so the loop reads Plivo's
      `start` and frames the audio itself (`voice_worker/carrier.py`), and it documents
      `?body=` as standard base64 JSON, URL-encoded, handed to the loop decoded as `args.body`,
      at most 4 KB of JSON (`:64`, `:118`). The `/ws/plivo` endpoint documents no `body`.
    * Pipecat Cloud, Exotel: `/ws/exotel?serviceHost=` as its guide gives it
      (`.../guides/telephony/exotel-websocket.md:105`). That guide warns query parameters
      "may be stripped" (`:136-138`) and says every message reaches the bot, custom parameters
      included (`:30`), which is where the loop looks for `c` first.

    Base64 is the standard alphabet on both servers: the loop decodes with `urlsafe_b64decode`,
    which reads `+` and `/` too."""
    place = place or cfg.voice_worker_runs_on
    address = address_of(cfg, place)
    if not address:
        raise ProblemError(
            kind="dependency",
            code="voice_worker_not_configured",
            title="Our call service has no address",
            detail="VOICE_WORKER_STREAM_URL is not set, so a call's audio has nowhere to go.",
            remediation="Set the call service address on the engine's set-up page.",
        )
    signature = sign_call_claim(claim)
    base = address.rstrip("/")
    on_cloud = place == "pipecat_cloud"
    if on_cloud and not cfg.voice_worker_service_host:
        raise ProblemError(
            kind="dependency",
            code="voice_worker_not_configured",
            title="Our call service has no name",
            detail="Our call service is set to run hosted and its name there is not saved, so "
            "a call's audio would reach nothing.",
            remediation="Save the call service's hosted name on the engine's set-up page.",
        )
    query: dict[str, str] = {}
    if carrier == "exotel":
        query["c"] = f"{claim}.{signature}"
        if on_cloud:
            query["serviceHost"] = cfg.voice_worker_service_host
        path = "/ws/exotel"
    else:
        held = json.dumps({"c": claim, "s": signature}, separators=(",", ":")).encode()
        if len(held) > BODY_MAX:
            raise ValueError("a call claim outgrew the stream body")
        query["body"] = base64.b64encode(held).decode()
        path = f"/ws/generic/{cfg.voice_worker_service_host}" if on_cloud else "/ws/plivo"
    if sample_rate is not None and sample_rate != _DEFAULT_RATE:
        query["sample-rate"] = str(sample_rate)
    return f"{base}{path}?{urlencode(query)}"


def hand_over_address(
    base: str, carrier: CarrierName, *, ref: str, to: str, caller_id: str, number: int
) -> str:
    """Where the carrier fetches the document that dials the person. `number` is which transfer of
    the call this is, given back with everything said about it."""
    claim = hand_over_claim(ref, to=to, caller_id=caller_id)
    return callback_address(
        base,
        carrier,
        "hand-over",
        ref=ref,
        claim=claim,
        signature=sign_call_claim(claim),
        transfer=str(number),
    )


def waiting_transfer_key(carrier_call_id: str) -> str:
    """Where a transfer waits for a carrier that asks who to ring only once our loop has left the
    call (`engine/carriers.ExotelCarrier.hand_over`)."""
    return f"voice:transfer:{carrier_call_id}"


def callback_address(
    base: str, carrier: CarrierName, event: str, *, ref: str | None = None, **more: str
) -> str:
    """An address a carrier posts to, carrying the secret that proves it is one of ours."""
    query = {CALLBACK_SECRET_PARAM: engine_callback_secret("pipecat"), **more}
    if ref:
        query["ref"] = ref
    return f"{base.rstrip('/')}{CARRIER_PATH}/{carrier}/{event}?{urlencode(query)}"


__all__ = [
    "BODY_MAX",
    "CARRIERS",
    "CARRIER_PATH",
    "CLAIM_FRESH_S",
    "EXOTEL_QUERY_MAX",
    "CallClaim",
    "again_claim",
    "callback_address",
    "came_back_claim",
    "forward_claim",
    "hand_over_address",
    "hand_over_claim",
    "inbound_claim",
    "placed_claim",
    "plus",
    "read_claim",
    "stream_address",
    "unnamed_claim",
    "waiting_transfer_key",
]
