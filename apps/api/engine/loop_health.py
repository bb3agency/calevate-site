"""Is our own call loop there, has it room, and does it hold our secret (D-1098).

One reading of the loop's `/healthz` (`apps/voice-worker/serve.py`), for the ops console's Check
now, for the watch that raises an alarm (`workers/voice_loop_watch`) and for every dial
(`loop_reading`). It goes through the public address a phone carrier uses, so a broken name,
certificate or vhost shows here too.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Final, Literal
from urllib.parse import urlsplit, urlunsplit

import httpx
from calevate_shared.config import Settings

from apps.api.core.logging import get_logger
from apps.api.reliability.loop_reading import (
    DIAL_READING_S,
    LoopReading,
    LoopStanding,
    keep_reading,
    kept_reading,
)

log = get_logger(__name__)

#: Long enough for our own server under load, short enough for a button to answer.
TIMEOUT_S: Final = 5.0

#: `hosted` is Pipecat Cloud, which starts a copy for each call and has nothing to ask between
#: them. `stopping` is a loop that answers and takes no calls.
LoopState = Literal["unset", "hosted", "unreachable", "stopping", "running"]


@dataclass(frozen=True, slots=True)
class LoopHealth:
    state: LoopState
    calls: int = 0
    max_calls: int = 0
    full: bool = False
    #: What our API makes of the loop's secret, as the loop was told: `ok`, `refused`,
    #: `unreachable`, or `unknown` from a loop that has not asked yet.
    api: str = "unknown"


def health_address(stream_url: str) -> str:
    parts = urlsplit(stream_url)
    scheme = "https" if parts.scheme == "wss" else "http"
    return urlunsplit((scheme, parts.netloc, "/healthz", "", ""))


async def read_loop_health(cfg: Settings) -> LoopHealth:
    if not cfg.voice_worker_stream_url:
        return LoopHealth("unset")
    if cfg.voice_worker_service_host:
        return LoopHealth("hosted")
    secret = (cfg.voice_worker_api_token or "").strip()
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
            answer = await client.get(
                health_address(cfg.voice_worker_stream_url),
                headers={"Authorization": f"Bearer {secret}"} if secret else {},
            )
    except httpx.HTTPError as exc:
        log.warning("voice_loop_unreachable", extra={"reason": type(exc).__name__})
        return LoopHealth("unreachable")
    if answer.status_code != 200:
        return LoopHealth("stopping")
    try:
        facts = answer.json()
        if facts["status"] != "ok":
            return LoopHealth("stopping")
        # The counts are for our secret only, so a loop that holds another one says none: `api`
        # then says what is wrong.
        return LoopHealth(
            "running",
            calls=int(facts.get("calls", 0)),
            max_calls=int(facts.get("max_calls", 0)),
            full=bool(facts.get("full", False)),
            api=str(facts.get("api", "unknown")),
        )
    except (ValueError, KeyError, TypeError):
        # Something other than our loop answers at its address: a proxy's own page, for one.
        return LoopHealth("unreachable")


def standing_of(health: LoopHealth) -> LoopStanding:
    if health.state == "hosted":
        return "takes_calls"
    if health.state != "running" or health.api in ("refused", "unreachable"):
        return "down"
    return "full" if health.full else "takes_calls"


async def take_reading(cfg: Settings) -> LoopReading:
    """Ask the loop now, and keep what it said for every process."""
    health = await read_loop_health(cfg)
    reading = LoopReading(
        standing_of(health), calls=health.calls, max_calls=health.max_calls, taken_at=time.time()
    )
    await keep_reading(reading)
    return reading


async def loop_reading(cfg: Settings) -> LoopReading:
    """What a dial goes by. One answer serves them all for a few seconds: the public address takes
    one question a second from one caller (`infra/nginx/voice.conf.template`, zone `health`), and a
    campaign dials faster."""
    kept = await kept_reading()
    if kept is not None and kept.younger_than(DIAL_READING_S):
        return kept
    return await take_reading(cfg)


__all__ = [
    "TIMEOUT_S",
    "LoopHealth",
    "LoopState",
    "health_address",
    "loop_reading",
    "read_loop_health",
    "standing_of",
    "take_reading",
]
