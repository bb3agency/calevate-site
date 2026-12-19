"""Is our own call loop there, has it room, and does it hold our secret (D-1098).

One reading, for the ops console's Check now, for the watch that raises an alarm
(`workers/voice_loop_watch`) and for every dial (`loop_reading`).

* On our own server: the loop's `/healthz` (`apps/voice-worker/serve.py`), through the public
  address a phone carrier uses, so a broken name, certificate or vhost shows here too.
* On Pipecat Cloud: the agent (`getService`) and its active sessions (`getSessions`). One
  session is one call and one instance (`pipecat-cloud/fundamentals/scaling.md:25-31`), so the
  calls are the active sessions and the most is `autoScaling.maxReplicas`; past it the gateway
  closes the next stream with 1011 (`guides/generic-websocket.md:126`), which the dial gate
  then never reaches. When Pipecat Cloud cannot be asked (no key, or its API failing) the
  reading is `hosted`: the loop itself may be fine, and calls are not stopped for a control
  plane we could not read. An agent it says does not exist is `absent`, and takes no call.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Final, Literal
from urllib.parse import urlsplit, urlunsplit

import httpx
from whyb_shared.config import Settings
from whyb_shared.loop_places import LoopPlace, address_of, cloud_stands_in

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.engine.pipecat_cloud import PipecatCloud, deployment, runs_on_pipecat_cloud
from apps.api.engine.vendor_http import EngineRejectedError
from apps.api.reliability.loop_reading import (
    ANSWER_READING_S,
    DIAL_READING_S,
    LoopReading,
    LoopStanding,
    keep_reading,
    kept_reading,
)

log = get_logger(__name__)

#: Long enough for our own server under load, short enough for a button to answer.
TIMEOUT_S: Final = 5.0
#: Between the two looks at our own server before a call is sent to Pipecat Cloud in its place.
STAND_IN_AFTER_S: Final = 1.0

#: `hosted` is Pipecat Cloud when its API could not be read. `stopping` is a loop that answers
#: and takes no calls.
#: `absent` is an agent not made yet on a Pipecat Cloud that answered.
LoopState = Literal["unset", "hosted", "absent", "unreachable", "stopping", "running"]


@dataclass(frozen=True, slots=True)
class LoopHealth:
    state: LoopState
    calls: int = 0
    max_calls: int = 0
    full: bool = False
    #: What our API makes of the loop's secret, as the loop was told: `ok`, `refused`,
    #: `unreachable`, or `unknown` from a loop that has not asked yet.
    api: str = "unknown"
    #: On Pipecat Cloud, the copies that are up with no call on them. 0 is a cold pool: the next
    #: call waits while one starts (`engine/loop_wake`). None where nothing starts for a call, and
    #: where it was not said.
    free: int | None = field(default=None, compare=False)
    #: Our code for why Pipecat Cloud could not be read, for a `hosted` reading.
    why: str = field(default="", compare=False)


def health_address(stream_url: str) -> str:
    parts = urlsplit(stream_url)
    scheme = "https" if parts.scheme == "wss" else "http"
    return urlunsplit((scheme, parts.netloc, "/healthz", "", ""))


async def read_hosted_health(cfg: Settings, cloud: PipecatCloud | None = None) -> LoopHealth:
    """The agent and its active sessions on Pipecat Cloud. `api` stays `unknown`: what the loop
    makes of our secret is said only on its first request, where `worker/voice_routes` notes a
    refusal for `workers/own_loop_heal`."""
    try:
        cloud = cloud or PipecatCloud(cfg)
        agent = deployment(cfg).agent
        async with asyncio.timeout(TIMEOUT_S):
            status = await cloud.get_service(agent)
            active = await cloud.get_sessions(agent, status="active", limit=1)
    except TimeoutError:
        # A dial waits on this answer.
        log.warning("voice_loop_hosted_unread", extra={"code": "timeout"})
        return LoopHealth("hosted", why="timeout")
    except ProblemError as exc:
        if isinstance(exc, EngineRejectedError) and exc.object_absent:
            return LoopHealth("absent")
        log.warning("voice_loop_hosted_unread", extra={"code": exc.code})
        return LoopHealth("hosted", why=exc.code)
    if not status.available:
        return LoopHealth("stopping")
    most = status.max_agents or 0
    up = status.ready_replicas
    return LoopHealth(
        "running",
        calls=active.total,
        max_calls=most,
        full=most > 0 and active.total >= most,
        free=None if up is None else max(0, up - active.total),
    )


async def read_loop_health(cfg: Settings, place: LoopPlace | None = None) -> LoopHealth:
    """The loop at `place`, or with none named where the console says it runs."""
    place = place or cfg.voice_worker_runs_on
    address = address_of(cfg, place)
    if not address:
        return LoopHealth("unset")
    if place == "pipecat_cloud":
        return await read_hosted_health(cfg)
    secret = (cfg.voice_worker_api_token or "").strip()
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
            answer = await client.get(
                health_address(address),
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


def missing_loop_keys(cfg: Settings) -> list[str]:
    """The settings our loop cannot take a call without and that are not saved, whichever engine
    is selected. Pipecat Cloud's own key among them: without it a stopped loop is not seen."""
    # Imported here: `pipecat` reads this module.
    from apps.api.engine.pipecat import needed_keys

    wanted = [*needed_keys()]
    if runs_on_pipecat_cloud(cfg):
        wanted.append("pipecat_cloud_private_key")
    return [key for key in wanted if not str(getattr(cfg, key) or "").strip()]


def standing_of(health: LoopHealth) -> LoopStanding:
    if health.state == "hosted":
        return "takes_calls"
    if health.state != "running" or health.api in ("refused", "unreachable"):
        return "down"
    return "full" if health.full else "takes_calls"


async def _where_calls_go(cfg: Settings) -> tuple[LoopPlace, LoopHealth]:
    """The loop the next call is sent to: the one in use, or Pipecat Cloud's while our own server
    takes no calls and that one does. Our own server is asked a second time first, because a caller
    sent to the stand-in may wait in silence while an instance starts."""
    place = cfg.voice_worker_runs_on
    health = await read_loop_health(cfg)
    if standing_of(health) == "takes_calls" or not cloud_stands_in(cfg):
        return place, health
    if standing_of(health) == "down":
        await asyncio.sleep(STAND_IN_AFTER_S)
        health = await read_loop_health(cfg)
        if standing_of(health) == "takes_calls":
            return place, health
    other = await read_loop_health(cfg, "pipecat_cloud")
    if standing_of(other) != "takes_calls":
        return place, health
    return "pipecat_cloud", other


async def take_reading(cfg: Settings) -> LoopReading:
    """Ask the loop now, and keep what it said for every process.

    Pipecat Cloud not answering once says nothing about the loop there: what it said a moment ago is
    gone by instead, so a call is neither refused nor held up for it, and a pool known to be cold is
    still woken."""
    place, health = await _where_calls_go(cfg)
    if health.state == "hosted":
        before = await kept_reading()
        if (
            before is not None
            and before.standing == "takes_calls"
            and before.place == place
            and before.younger_than(ANSWER_READING_S)
        ):
            return before
    reading = LoopReading(
        standing_of(health),
        calls=health.calls,
        max_calls=health.max_calls,
        taken_at=time.time(),
        place=place,
        stands_in=place != cfg.voice_worker_runs_on,
        free=health.free,
    )
    await keep_reading(reading)
    return reading


#: The question being asked of the loop now, for every dial of this process.
_asking: asyncio.Task[LoopReading] | None = None


async def loop_reading(cfg: Settings) -> LoopReading:
    """What a dial goes by. One answer serves them all for a few seconds: the public address takes
    one question a second from one caller (`infra/nginx/voice.conf.template`, zone `health`), and a
    campaign dials faster. Dials that find no young answer at the same moment wait for one question
    between them: asked apart, the address refuses some, which reads as a loop that is down."""
    global _asking
    here = asyncio.get_running_loop()
    while True:
        seen = _asking
        kept = await kept_reading()
        if kept is not None and kept.younger_than(DIAL_READING_S):
            return kept
        if _asking is not None and not _asking.done() and _asking.get_loop() is here:
            return await asyncio.shield(_asking)
        if _asking is seen:
            _asking = here.create_task(take_reading(cfg))
            return await asyncio.shield(_asking)
        # Another dial asked and was answered while this one was looking: its answer is kept.


__all__ = [
    "STAND_IN_AFTER_S",
    "TIMEOUT_S",
    "LoopHealth",
    "LoopState",
    "health_address",
    "loop_reading",
    "missing_loop_keys",
    "read_hosted_health",
    "read_loop_health",
    "standing_of",
    "take_reading",
]
