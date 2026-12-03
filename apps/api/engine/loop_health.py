"""Is our own call loop there, has it room, and does it hold our secret (D-1098).

One reading of the loop's `/healthz` (`apps/voice-worker/serve.py`), for the ops console's Check
now, for the watch that raises an alarm (`workers/voice_loop_watch`) and for every dial
(`loop_standing`). It goes through the public address a phone carrier uses, so a broken name,
certificate or vhost shows here too.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal, cast
from urllib.parse import urlsplit, urlunsplit

import httpx
from calevate_shared.config import Settings

from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis

log = get_logger(__name__)

#: Long enough for our own server under load, short enough for a button to answer.
TIMEOUT_S: Final = 5.0

#: How long one reading answers for every dial. The public address takes one question a second
#: from one caller (`infra/nginx/voice.conf.template`, zone `health`), and a campaign dials faster.
READING_KEPT_S: Final = 5
_KEPT_KEY: Final = "calevate:voice_loop:standing"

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
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
            answer = await client.get(health_address(cfg.voice_worker_stream_url))
    except httpx.HTTPError as exc:
        log.warning("voice_loop_unreachable", extra={"reason": type(exc).__name__})
        return LoopHealth("unreachable")
    if answer.status_code != 200:
        return LoopHealth("stopping")
    try:
        facts = answer.json()
        return LoopHealth(
            "running",
            calls=int(facts["calls"]),
            max_calls=int(facts["max_calls"]),
            full=bool(facts["full"]),
            api=str(facts.get("api", "unknown")),
        )
    except (ValueError, KeyError, TypeError):
        # Something other than our loop answers at its address: a proxy's own page, for one.
        return LoopHealth("unreachable")


#: What a dial needs to know. `down` is any reason a person who picked up would hear nothing.
LoopStanding = Literal["takes_calls", "full", "down"]


def standing_of(health: LoopHealth) -> LoopStanding:
    if health.state == "hosted":
        return "takes_calls"
    if health.state != "running" or health.api in ("refused", "unreachable"):
        return "down"
    return "full" if health.full else "takes_calls"


async def loop_standing(cfg: Settings) -> LoopStanding:
    """Would the loop take a call placed now? One reading serves every process for
    `READING_KEPT_S`; without Redis each dial asks for itself."""
    try:
        kept = await get_redis().get(_KEPT_KEY)
        if kept in ("takes_calls", "full", "down"):
            return cast("LoopStanding", kept)
    except Exception as exc:
        log.warning("voice_loop_standing_unread", extra={"error": type(exc).__name__})
    standing = standing_of(await read_loop_health(cfg))
    try:
        await get_redis().set(_KEPT_KEY, standing, ex=READING_KEPT_S)
    except Exception as exc:
        log.warning("voice_loop_standing_unkept", extra={"error": type(exc).__name__})
    return standing


__all__ = [
    "TIMEOUT_S",
    "LoopHealth",
    "LoopStanding",
    "LoopState",
    "health_address",
    "loop_standing",
    "read_loop_health",
    "standing_of",
]
