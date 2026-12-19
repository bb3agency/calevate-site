"""Would a call sent to our loop at one place be taken? Asked by a call nobody is on.

Reading the loop's health proves it runs. A move needs more: that the address opens a stream, that
the phone company's signature reaches our API whole, that the loop there holds our secret, and that
it is the version this release speaks to. So the address a real call would get is opened as Plivo
opens it, signed with our own Plivo token. The loop asks our API for that call as for any other; the
API finds no such call and refuses it, which is the answer wanted, and leaves here what it saw
(`note_check`, from `worker/voice_service.open_session`).

On Pipecat Cloud this starts one instance, for which a minute is billed, and waits while it starts.
"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import suppress
from dataclasses import dataclass
from typing import Final, Literal

from websockets import WebSocketException, connect
from whyb_shared.config import Settings
from whyb_shared.loop_places import LoopPlace, address_of, shared_build
from whyb_shared.plivo_signature import (
    MAIN_SIGNATURE_HEADER,
    NONCE_HEADER,
    SIGNATURE_HEADER,
    signature,
)
from whyb_shared.voice_session import OpenSession

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis
from apps.api.db.base import uuid7
from apps.api.engine import voice_records as records
from apps.api.engine.loop_health import LoopHealth, read_loop_health
from apps.api.reliability.call_claims import placed_claim, stream_address

log = get_logger(__name__)

#: What our API calls a call nobody is on.
CHECK_PREFIX: Final = "whyb-check-"
#: The refusal that means every step before it passed (`worker/voice_service._take`).
PASSED: Final = "call_unknown"
#: How long the answer is waited for. A cold instance on Pipecat Cloud takes about ten seconds at
#: best (`pipecat-cloud/fundamentals/scaling.md:151-155`), and longer is known.
WAIT_S: Final[dict[LoopPlace, float]] = {"own_server": 12.0, "pipecat_cloud": 60.0}
_KEPT_S: Final = 120
_LOOK_EVERY_S: Final = 0.25

Step = Literal["address", "answers", "opens", "secret", "signature", "version"]


@dataclass(frozen=True, slots=True)
class CheckStep:
    step: Step
    ok: bool
    said: str


@dataclass(frozen=True, slots=True)
class _Seen:
    reason: str
    place: str
    build: str


def _key(carrier_call_id: str) -> str:
    return f"whyb:voice:loop-check:{carrier_call_id}"


def is_check(carrier_call_id: str) -> bool:
    return carrier_call_id.startswith(CHECK_PREFIX)


async def note_check(request: OpenSession, reason: str) -> None:
    seen = {"reason": reason, "place": request.place or "", "build": request.build}
    await get_redis().set(_key(request.carrier_call_id), json.dumps(seen), ex=_KEPT_S)


async def _seen(call_id: str) -> _Seen | None:
    held = await get_redis().get(_key(call_id))
    return _Seen(**json.loads(held)) if held else None


def _headers(cfg: Settings, url: str) -> dict[str, str]:
    """As Plivo signs the request that opens a stream (`worker/voice_service._carrier_signed`)."""
    nonce = uuid7().hex
    made = signature(cfg.plivo_auth_token or "", "GET", url, nonce)
    return {SIGNATURE_HEADER: made, MAIN_SIGNATURE_HEADER: made, NONCE_HEADER: nonce}


async def _ring(cfg: Settings, place: LoopPlace) -> tuple[bool, _Seen | None]:
    """(the stream opened, what our API saw of the call)."""
    call_id = f"{CHECK_PREFIX}{uuid7().hex}"
    claim = placed_claim(records.call_ref(uuid7(), uuid7()), carrier_call_id=call_id)
    url = stream_address(cfg, "plivo", claim=claim, place=place)
    until = time.monotonic() + WAIT_S[place]
    opened = False
    try:
        async with connect(
            url, additional_headers=_headers(cfg, url), open_timeout=WAIT_S[place], close_timeout=2
        ) as socket:
            opened = True
            start = {"callId": call_id, "streamId": call_id}
            await socket.send(json.dumps({"event": "start", "start": start}))
            while time.monotonic() < until:
                if (seen := await _seen(call_id)) is not None:
                    return True, seen
                # Read so that the loop's own closing is noticed; nothing it sends is wanted.
                with suppress(TimeoutError):
                    await asyncio.wait_for(socket.recv(), _LOOK_EVERY_S)
    except (OSError, TimeoutError, WebSocketException) as exc:
        log.warning("loop_check_closed", extra={"place": place, "error": type(exc).__name__})
    return opened, await _seen(call_id)


_WHERE: Final[dict[LoopPlace, str]] = {
    "own_server": "our own server",
    "pipecat_cloud": "Pipecat Cloud",
}


def _answers(health: LoopHealth, place: LoopPlace) -> CheckStep:
    if health.state == "running":
        return CheckStep("answers", True, f"{health.calls} of {health.max_calls} calls in use.")
    said = {
        "unreachable": "Nothing answers at its address.",
        "stopping": "It answers and takes no calls.",
        "hosted": "Pipecat Cloud could not be asked. Check its private key.",
    }.get(health.state, f"The loop is not on {_WHERE[place]} yet.")
    return CheckStep("answers", False, said)


async def check_place(cfg: Settings, place: LoopPlace) -> list[CheckStep]:
    """Every step a call would take, in order, and no further than the first that fails."""
    if not address_of(cfg, place):
        return [CheckStep("address", False, f"The address on {_WHERE[place]} is not saved.")]
    if not (cfg.plivo_auth_token or "").strip():
        return [
            CheckStep("address", False, "Plivo's token is not saved, so no call can be signed.")
        ]
    try:
        stream_address(cfg, "plivo", claim="", place=place)
    except ProblemError as exc:
        return [CheckStep("address", False, exc.detail or exc.title)]
    steps = [CheckStep("address", True, "Saved.")]
    health = await read_loop_health(cfg, place)
    steps.append(_answers(health, place))
    if not steps[-1].ok:
        return steps
    if health.api == "refused":
        return [*steps, CheckStep("secret", False, "It holds another secret than ours.")]
    opened, seen = await _ring(cfg, place)
    if not opened:
        return [*steps, CheckStep("opens", False, "A call's stream does not open there.")]
    steps.append(CheckStep("opens", True, "A call's stream opens."))
    if seen is None:
        said = "It never asked us about the call: it holds another secret, or cannot reach our API."
        return [*steps, CheckStep("secret", False, said)]
    steps.append(CheckStep("secret", True, "It holds our secret."))
    if seen.reason != PASSED:
        said = "Plivo's signature did not arrive whole, so every call would be refused."
        if seen.reason != "carrier_unsigned":
            said = f"Our API refused the call ({seen.reason})."
        return [*steps, CheckStep("signature", False, said)]
    steps.append(CheckStep("signature", True, "A signed call is let in."))
    return [*steps, _version(seen, place)]


def _version(seen: _Seen, place: LoopPlace) -> CheckStep:
    if seen.build == shared_build() and seen.place == place:
        return CheckStep("version", True, "The same version as this release.")
    return CheckStep("version", False, "An older version than this release. Deploy the loop there.")


__all__ = [
    "CHECK_PREFIX",
    "PASSED",
    "WAIT_S",
    "CheckStep",
    "Step",
    "check_place",
    "is_check",
    "note_check",
]
