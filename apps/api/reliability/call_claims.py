"""What the address a phone call's audio goes to says about the call (D-1097).

A carrier is told to send a call's audio to our loop at an address we wrote. Anybody the
address passes can read it, so what it says is signed here and checked before a session is
given out, and it carries nothing a stranger could use: our id of the call, or for a call
that came in the phone company's id with the two numbers sealed inside.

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
import time
from dataclasses import dataclass
from typing import Final
from urllib.parse import urlencode

from calevate_shared.carrier import CALLBACK_SECRET_PARAM
from calevate_shared.config import Settings
from calevate_shared.voice_session import CarrierName
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from apps.api.core.envelope import Kek
from apps.api.core.errors import ProblemError
from apps.api.reliability.engine_intake_keys import (
    call_claim_is_ours,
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
_NONCE: Final = 12
_PLACED: Final = "out"
_INBOUND: Final = "in"
_HAND_OVER: Final = "to"


@dataclass(frozen=True, slots=True)
class CallClaim:
    """What a stream address said about its call, its signature already checked."""

    written_at: int
    #: Our id of a call we placed; None for one that came in.
    engine_call_id: str | None
    #: The phone company's id, empty when it had not named the call yet.
    carrier_call_id: str = ""
    from_number: str = ""
    to_number: str = ""

    def fresh(self, now: float | None = None) -> bool:
        age = (time.time() if now is None else now) - self.written_at
        return -60 <= age <= CLAIM_FRESH_S


def _numbers_key(key: Kek) -> bytes:
    return hmac.new(key.material, b"calevate/call-claim-numbers/v1", hashlib.sha256).digest()


def _seal_numbers(from_number: str, to_number: str, *, carrier_call_id: str) -> str:
    nonce = os.urandom(_NONCE)
    sealed = AESGCM(_numbers_key(intake_ring().active)).encrypt(
        nonce, json.dumps([from_number, to_number]).encode(), carrier_call_id.encode()
    )
    return base64.urlsafe_b64encode(nonce + sealed).decode().rstrip("=")


def _open_numbers(sealed: str, *, carrier_call_id: str) -> tuple[str, str] | None:
    try:
        raw = base64.urlsafe_b64decode(sealed + "=" * (-len(sealed) % 4))
    except (binascii.Error, ValueError):
        return None
    ring = intake_ring()
    for key in (ring.active, *ring.retired):
        try:
            body = AESGCM(_numbers_key(key)).decrypt(
                raw[:_NONCE], raw[_NONCE:], carrier_call_id.encode()
            )
            from_number, to_number = json.loads(body)
        except (InvalidTag, ValueError, TypeError):
            continue
        return str(from_number), str(to_number)
    return None


def placed_claim(engine_call_id: str, *, carrier_call_id: str = "") -> str:
    return "|".join((_PLACED, str(int(time.time())), engine_call_id, carrier_call_id))


def inbound_claim(carrier_call_id: str, *, from_number: str, to_number: str) -> str:
    numbers = _seal_numbers(from_number, to_number, carrier_call_id=carrier_call_id)
    return "|".join((_INBOUND, str(int(time.time())), carrier_call_id, numbers))


def hand_over_claim(ref: str, *, to: str, caller_id: str) -> str:
    """Who a live caller is being put through to, sealed for the same reason."""
    numbers = _seal_numbers(caller_id, to, carrier_call_id=ref)
    return "|".join((_HAND_OVER, str(int(time.time())), ref, numbers))


def read_claim(claim: str, signature: str) -> CallClaim | None:
    """The claim, or None for one we did not write."""
    if not call_claim_is_ours(claim, signature):
        return None
    parts = claim.split("|")
    if len(parts) != 4 or not parts[1].isdigit():
        return None
    kind, written_at, named, rest = parts
    if kind == _PLACED:
        return CallClaim(int(written_at), engine_call_id=named, carrier_call_id=rest)
    sealed = kind in (_INBOUND, _HAND_OVER)
    numbers = _open_numbers(rest, carrier_call_id=named) if sealed else None
    if numbers is None:
        return None
    return CallClaim(
        int(written_at),
        engine_call_id=named if kind == _HAND_OVER else None,
        carrier_call_id="" if kind == _HAND_OVER else named,
        from_number=numbers[0],
        to_number=numbers[1],
    )


def stream_address(
    cfg: Settings, carrier: CarrierName, *, claim: str, sample_rate: int | None = None
) -> str:
    """The `wss://` address this one call's audio goes to. Pipecat Cloud's gateway and our own
    server take the same path (`own-loop-findings/2026-12-02/pipecat/
    pipecat-cloud_guides_regions.md`); the claim and its signature ride in `body`, which the
    gateway hands to the loop unread."""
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


def hand_over_address(base: str, carrier: CarrierName, *, ref: str, to: str, caller_id: str) -> str:
    """Where the carrier fetches the document that dials the person."""
    claim = hand_over_claim(ref, to=to, caller_id=caller_id)
    return callback_address(
        base, carrier, "hand-over", ref=ref, claim=claim, signature=sign_call_claim(claim)
    )


def callback_address(
    base: str, carrier: CarrierName, event: str, *, ref: str | None = None, **more: str
) -> str:
    """An address a carrier posts to, carrying the secret that proves it is one of ours."""
    query = {CALLBACK_SECRET_PARAM: engine_callback_secret("pipecat"), **more}
    if ref:
        query["ref"] = ref
    return f"{base.rstrip('/')}{CARRIER_PATH}/{carrier}/{event}?{urlencode(query)}"


__all__ = [
    "CARRIERS",
    "CARRIER_PATH",
    "CLAIM_FRESH_S",
    "CallClaim",
    "callback_address",
    "hand_over_address",
    "inbound_claim",
    "placed_claim",
    "read_claim",
    "stream_address",
]
