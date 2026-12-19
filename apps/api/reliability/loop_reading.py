"""The last reading of our own call loop, as every process keeps it (D-1120).

`engine/loop_health` takes it over HTTP. It is kept in Redis because the one who answers a ringing
phone (`apps/voice-runtime`) may make no request of its own and must still know whether there is a
loop to send the caller to. Light on purpose: that service imports it.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Final, Literal, cast, get_args

from whyb_shared.config import Settings
from whyb_shared.loop_places import LoopPlace, cloud_stands_in

from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis

log = get_logger(__name__)

#: How long a reading counts for a dial, which can ask again for itself.
DIAL_READING_S: Final = 5
#: How long it counts for a ringing phone. `workers/voice_loop_watch.read_voice_loop` takes a new
#: one every ten seconds, so an older one means nobody is reading and the loop is tried.
ANSWER_READING_S: Final = 30
KEY: Final = "whyb:voice_loop:reading"

#: `down` is any reason a person on the line would hear nothing.
LoopStanding = Literal["takes_calls", "full", "down"]


@dataclass(frozen=True, slots=True)
class LoopReading:
    standing: LoopStanding
    #: Both zero where the loop did not say: Pipecat Cloud, or one that holds another secret.
    calls: int = 0
    max_calls: int = 0
    taken_at: float = 0.0
    #: Where the next call goes. None from a reading older than the question.
    place: LoopPlace | None = None
    #: It is not where the console says the loop runs: Pipecat Cloud takes calls in our server's
    #: place.
    stands_in: bool = False
    #: Copies on Pipecat Cloud with no call on them; None on our own server, and where not said.
    free: int | None = None

    def younger_than(self, seconds: float) -> bool:
        return 0 <= time.time() - self.taken_at <= seconds


def place_for(cfg: Settings, reading: LoopReading | None) -> LoopPlace:
    """Where the next call goes: where the console says the loop runs, or Pipecat Cloud while it
    stands in. A stand-in named by a reading from before the loop was moved is no longer one."""
    if reading is not None and reading.stands_in and cloud_stands_in(cfg):
        return "pipecat_cloud"
    return cfg.voice_worker_runs_on


async def kept_reading() -> LoopReading | None:
    """None when there is none young enough for anybody, or Redis cannot say."""
    try:
        held = json.loads(await get_redis().get(KEY) or "null")
        if not isinstance(held, dict) or held["standing"] not in ("takes_calls", "full", "down"):
            return None
        return LoopReading(
            cast("LoopStanding", held["standing"]),
            calls=int(held["calls"]),
            max_calls=int(held["max_calls"]),
            taken_at=float(held["taken_at"]),
            place=held.get("place") if held.get("place") in get_args(LoopPlace) else None,
            stands_in=held.get("stands_in") is True,
            free=held["free"] if isinstance(held.get("free"), int) else None,
        )
    except Exception as exc:
        log.warning("voice_loop_reading_unread", extra={"error": type(exc).__name__})
        return None


async def keep_reading(reading: LoopReading) -> None:
    held = {
        "standing": reading.standing,
        "calls": reading.calls,
        "max_calls": reading.max_calls,
        "taken_at": reading.taken_at,
        "place": reading.place,
        "stands_in": reading.stands_in,
        "free": reading.free,
    }
    try:
        await get_redis().set(KEY, json.dumps(held), ex=ANSWER_READING_S)
    except Exception as exc:
        log.warning("voice_loop_reading_unkept", extra={"error": type(exc).__name__})


#: Set when something showed our API a secret that is not the loop's. Anybody can ask, so it
#: proves nothing alone: `workers/own_loop_heal` reads it beside a call the loop did not take.
REFUSED_KEY: Final = "whyb:voice_loop:secret_refused"
REFUSED_KEPT_S: Final = 900


async def note_secret_refused() -> None:
    try:
        await get_redis().set(REFUSED_KEY, "1", ex=REFUSED_KEPT_S)
    except Exception as exc:
        log.warning("voice_loop_refusal_unkept", extra={"error": type(exc).__name__})


async def secret_was_refused() -> bool:
    try:
        return bool(await get_redis().exists(REFUSED_KEY))
    except Exception as exc:
        log.warning("voice_loop_refusal_unread", extra={"error": type(exc).__name__})
        return False


__all__ = [
    "ANSWER_READING_S",
    "DIAL_READING_S",
    "KEY",
    "REFUSED_KEPT_S",
    "REFUSED_KEY",
    "LoopReading",
    "LoopStanding",
    "keep_reading",
    "kept_reading",
    "note_secret_refused",
    "place_for",
    "secret_was_refused",
]
