"""Is our own call loop there, has it room, and does it hold our secret (D-1098).

One reading of the loop's `/healthz` (`apps/voice-worker/serve.py`), for the ops console's Check
now and for the watch that raises an alarm (`workers/voice_loop_watch`). It goes through the
public address a phone carrier uses, so a broken name, certificate or vhost shows here too.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal
from urllib.parse import urlsplit, urlunsplit

import httpx
from calevate_shared.config import Settings

from apps.api.core.logging import get_logger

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


__all__ = ["TIMEOUT_S", "LoopHealth", "LoopState", "health_address", "read_loop_health"]
