"""Starting a copy of our call loop on Pipecat Cloud before somebody is on the line (D-1146).

With no copy kept ready there, the person we ring picks up and hears nothing while one starts: ten
seconds at the very best (`pipecat-cloud/fundamentals/scaling.md`, "Cold-starts"). Their API has no
way to start one, so a session that carries no call is opened and closed again
(`whyb_shared.loop_knock`), and its copy then waits five minutes for the next one, free.

* A dial (`before_a_dial`) that would find no copy free knocks and waits a little. One that has not
  woken by then is not placed, spends no attempt and is tried again shortly; the copy goes on
  starting for it.
* An owner typing their number into a test-call form (`wake_for_somebody`, from
  `workers/loop_wake`), so the wait is over before they press the button.
* Our own server taking no calls while Pipecat Cloud stands in for it (`keep_the_stand_in_awake`,
  from `workers/voice_loop_watch`): one copy is started as soon as that is read and knocked for
  again before it would end, so only who rings in the first moments waits.
* The console's "Test the call service" (`try_the_call_service`).

Only for copies on Pipecat Cloud: our own server has every place ready. A caller who rings in on a
cold pool still waits: Plivo can play sound before it answers (`<PreAnswer>`), but nowhere says
that a call stays unanswered through the `<Redirect>` this would need, nor that Indian phone
companies pass that sound on, and warns that "some carriers may timeout"
(plivo.com/docs/voice/xml/routing, read 19 Dec 2026).
"""

from __future__ import annotations

import asyncio
import base64
import json
import time
from dataclasses import dataclass, replace
from typing import Any, Final, Literal, cast
from urllib.parse import urlencode

from redis.exceptions import RedisError
from websockets import ConnectionClosed, WebSocketException, connect
from whyb_shared.config import Settings
from whyb_shared.loop_knock import API_SAID, AWAKE, START_LIMIT_S, knock_body

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis
from apps.api.engine.loop_health import read_hosted_health
from apps.api.engine.pipecat_cloud import deployment
from apps.api.engine.vendor_http import LINES_BUSY_CODE
from apps.api.reliability.loop_reading import LoopReading

log = get_logger(__name__)

#: A woken copy waits five minutes for its next session (`pipecat-cloud/guides/
#: capacity-planning.md`, "Agent Cooldown"); believed for a little less.
AWAKE_FOR_S: Final = 240
#: What the console's button waits, which is inside what Cloudflare and nginx give a request.
BUTTON_WAIT_S: Final = 50.0
#: How long our API's answer, which follows the loop's waking, is waited for: the loop's own
#: question takes three seconds at most.
_API_ANSWER_S: Final = 5.0
#: A dialled person may take this much longer than the ringing to reach the loop.
_PICK_UP_S: Final = 15
_LOOK_EVERY_S: Final = 0.25

_AWAKE_KEY: Final = "whyb:voice_loop:awake"
_WAKING_KEY: Final = "whyb:voice_loop:waking"
_RINGING_KEY: Final = "whyb:voice_loop:ringing"
_STAND_IN_KEY: Final = "whyb:voice_loop:stand_in_knock"

#: `slow` had not woken in the time given; `full` is a pool with no room for another copy.
KnockState = Literal["awake", "slow", "full", "unreachable"]
ApiSaid = Literal["ok", "refused", "unreachable", "unknown"]


@dataclass(frozen=True, slots=True)
class Knock:
    state: KnockState
    #: From the knock until the loop said it was awake.
    seconds: float = 0.0
    #: The loop there holds the secret saved here. None when it did not say: an older loop.
    ours: bool | None = None
    #: What our API answered the loop.
    api: ApiSaid = "unknown"

    @property
    def takes_a_call(self) -> bool:
        """Awake, and nothing it said means that whoever picks up hears silence all the same."""
        return (
            self.state == "awake"
            and self.ours is not False
            and self.api not in ("refused", "unreachable")
        )


@dataclass(frozen=True, slots=True)
class Awake:
    """Copies that were woken lately."""

    at: float
    copies: int
    #: Calls that were on then: one more now has taken one of the copies.
    calls: int

    def free(self, calls: int) -> int:
        if time.time() - self.at > AWAKE_FOR_S:
            return 0
        return max(0, self.copies - max(0, calls - self.calls))


def loop_waking_error() -> ProblemError:
    """Nobody was rung. The code of a full line, which every dialler already waits a minute on and
    spends no attempt for; the words are its own. No alarm: a resting loop is not a fault."""
    return ProblemError(
        kind="transient",
        code=LINES_BUSY_CODE,
        title="The call service is starting",
        detail="It had been resting, and starts in about a minute. The call was not placed.",
        remediation="Try again in a minute.",
    )


# --- one knock --------------------------------------------------------------------------------


def knock_address(cfg: Settings) -> str:
    where = deployment(cfg)
    body = json.dumps(knock_body((cfg.voice_worker_api_token or "").strip())).encode()
    return (
        f"wss://{where.region}.api.pipecat.daily.co/ws/generic/{where.agent}.{where.organization}"
        f"?{urlencode({'body': base64.b64encode(body).decode()})}"
    )


async def _knock(address: str, all_awake: asyncio.Barrier | None = None) -> Knock:
    """Open one session and read what the loop says. Held open until every copy knocked for has
    answered, so that each is a copy of its own."""
    began = time.monotonic()
    seen = Knock("unreachable")
    try:
        # No pings: nobody is there to answer one while the copy starts.
        async with connect(
            address, open_timeout=START_LIMIT_S, ping_interval=None, close_timeout=2
        ) as socket:
            async with asyncio.timeout(START_LIMIT_S):
                first = json.loads(await socket.recv())
            if first.get("event") != AWAKE:
                return seen
            seen = Knock("awake", time.monotonic() - began, ours=first.get("ours") is True)
            if seen.ours:
                async with asyncio.timeout(_API_ANSWER_S):
                    seen = _with_the_api(seen, json.loads(await socket.recv()))
            if all_awake is not None:
                await all_awake.wait()
    except ConnectionClosed as exc:
        return seen if seen.state == "awake" else _closed(exc, time.monotonic() - began)
    except (
        OSError,
        TimeoutError,
        ValueError,
        WebSocketException,
        asyncio.BrokenBarrierError,
    ) as exc:
        if seen.state != "awake":
            log.warning("loop_knock_unanswered", extra={"error": type(exc).__name__})
    return seen


def _with_the_api(seen: Knock, said: Any) -> Knock:
    word = said.get("said") if isinstance(said, dict) and said.get("event") == API_SAID else None
    known = ("ok", "refused", "unreachable")
    return replace(seen, api=cast("ApiSaid", word) if word in known else "unknown")


def _closed(exc: ConnectionClosed, seconds: float) -> Knock:
    """Closed before a word. An ordinary close is a loop older than the knock, which took it for no
    call: its copy is awake. A full pool is 1011 with their reason (`pipecat-cloud/guides/
    generic-websocket.md`, "When a session cannot start")."""
    code = exc.rcvd.code if exc.rcvd is not None else 1006
    if code == 1000:
        return Knock("awake", seconds)
    reason = exc.rcvd.reason if exc.rcvd is not None else ""
    log.warning("loop_knock_closed", extra={"close_code": code})
    return Knock("full" if code == 1011 and "limit" in reason.lower() else "unreachable")


# --- one waking at a time ---------------------------------------------------------------------


async def kept_awake() -> Awake | None:
    try:
        held = json.loads(await get_redis().get(_AWAKE_KEY) or "null")
        return Awake(**held) if isinstance(held, dict) else None
    except (RedisError, ValueError, TypeError) as exc:
        log.warning("loop_awake_unread", extra={"error": type(exc).__name__})
        return None


async def _keep_awake(copies: int, calls: int) -> None:
    held = {"at": time.time(), "copies": copies, "calls": calls}
    await get_redis().set(_AWAKE_KEY, json.dumps(held), ex=AWAKE_FOR_S)


async def _waking_since() -> float | None:
    held = await get_redis().get(_WAKING_KEY)
    return float(held) if held else None


async def _wake(cfg: Settings, copies: int, calls: int) -> Knock:
    """Knock for `copies` at once and keep what answered. The slowest that woke is the answer."""
    barrier = asyncio.Barrier(copies)

    async def one() -> Knock:
        found = await _knock(knock_address(cfg), barrier)
        if found.state != "awake":
            # The rest must not wait for a copy that is not coming.
            await barrier.abort()
        return found

    try:
        found = await asyncio.gather(*(one() for _ in range(copies)))
        awake = [knock for knock in found if knock.takes_a_call]
        answer = max(awake, key=lambda knock: knock.seconds) if awake else found[0]
        log.info(
            "loop_knocked",
            extra={"asked": copies, "awake": len(awake), "seconds": round(answer.seconds, 1)},
        )
        if awake:
            await _keep_awake(len(awake), calls)
        return answer
    finally:
        await get_redis().delete(_WAKING_KEY)


#: Held so a waking that outlives whoever asked for it is not collected.
_WAKINGS: Final[set[asyncio.Task[Knock]]] = set()


async def _start_waking(cfg: Settings, copies: int, calls: int) -> asyncio.Task[Knock] | None:
    """The waking this process began, or None while another is under way."""
    began = await get_redis().set(
        _WAKING_KEY, str(time.time()), nx=True, ex=int(START_LIMIT_S + _API_ANSWER_S) + 5
    )
    if not began:
        return None
    task = asyncio.create_task(_wake(cfg, copies, calls))
    _WAKINGS.add(task)
    task.add_done_callback(_WAKINGS.discard)
    return task


# --- who asks ---------------------------------------------------------------------------------


async def _ringing(ref: str, for_s: int) -> int:
    """How many dials are ringing somebody now, this one included. A dial is counted for as long as
    its phone may ring; counted a little too long, it wakes one copy too many."""
    now = time.time()
    async with get_redis().pipeline(transaction=True) as pipe:
        pipe.zremrangebyscore(_RINGING_KEY, 0, now)
        pipe.zadd(_RINGING_KEY, {ref: now + for_s})
        pipe.zcard(_RINGING_KEY)
        pipe.expire(_RINGING_KEY, for_s)
        answered = await pipe.execute()
    return int(answered[2])


async def before_a_dial(cfg: Settings, reading: LoopReading, ref: str) -> None:
    """Return once a copy is free for this dial, or raise `loop_waking_error`.

    The wait is counted from when the waking began and not from this dial, so a campaign's dials do
    not each wait in turn for the same copy."""
    wait_s = cfg.own_loop_wake_wait_seconds
    if reading.free is None or not wait_s:
        return
    try:
        wanted = await _ringing(ref, cfg.own_loop_ring_seconds + _PICK_UP_S)
        if reading.free >= wanted:
            return
        room = max(1, reading.max_calls - reading.calls) if reading.max_calls else wanted
        wanted = min(wanted, room)
        until = None
        while True:
            awake = await kept_awake()
            if awake is not None and awake.free(reading.calls) >= wanted:
                return
            since = await _waking_since()
            until = until or (since or time.time()) + wait_s
            if time.time() >= until:
                await get_redis().zrem(_RINGING_KEY, ref)
                raise loop_waking_error()
            if since is None and (waking := await _start_waking(cfg, wanted, reading.calls)):
                done, _ = await asyncio.wait({waking}, timeout=max(0.0, until - time.time()))
                if done:
                    # One try for each dial: a pool that woke too few would only be asked again.
                    awake = await kept_awake()
                    if awake is not None and awake.free(reading.calls) >= wanted:
                        return
                    until = time.time()
                continue
            await asyncio.sleep(_LOOK_EVERY_S)
    except RedisError as exc:
        # Who else is dialling cannot be said. The call goes out as it did before any of this.
        log.warning("loop_wake_uncounted", extra={"error": type(exc).__name__})


async def wake_for_somebody(cfg: Settings) -> str:
    """Have one copy ready for a call that may come in the next minutes."""
    health = await read_hosted_health(cfg)
    if health.state != "running" or health.free is None or health.free > 0 or health.full:
        return "ready" if health.free else health.state
    awake = await kept_awake()
    if awake is not None and awake.free(health.calls) > 0:
        return "ready"
    waking = await _start_waking(cfg, 1, health.calls)
    return "waking" if waking is None else (await waking).state


async def keep_the_stand_in_awake(cfg: Settings, reading: LoopReading) -> bool:
    """Knock once for the stand-in, at most every `AWAKE_FOR_S` whatever becomes of the knock, for
    as long as it stands in. Also while a copy is ready: its five minutes then begin again, so none
    has to start while somebody waits.

    The bound is the cost: 15 knocks an hour. One that finds its copy ready is a second or two of
    Pipecat Cloud's minute; one that has to start it is at most `START_LIMIT_S`, so an hour in which
    every one did would be 30 minutes."""
    if not reading.stands_in or reading.standing != "takes_calls":
        return False
    try:
        due = await get_redis().set(_STAND_IN_KEY, "1", nx=True, ex=AWAKE_FOR_S)
        return bool(due) and await _start_waking(cfg, 1, reading.calls) is not None
    except RedisError as exc:
        log.warning("loop_stand_in_not_woken", extra={"error": type(exc).__name__})
        return False


@dataclass(frozen=True, slots=True)
class Tried:
    """What the console's button found."""

    knock: Knock
    #: No copy was ready when it was pressed. None when Pipecat Cloud did not say.
    was_cold: bool | None


async def try_the_call_service(cfg: Settings, *, wait_s: float = BUTTON_WAIT_S) -> Tried:
    """Wake the loop and read what it says, with no call. One that does not answer in time goes on
    starting, and its copy is there for the next press."""
    health = await read_hosted_health(cfg)
    cold = None if health.free is None else health.free == 0
    task = asyncio.create_task(_knock(knock_address(cfg)))
    _WAKINGS.add(task)
    task.add_done_callback(_WAKINGS.discard)
    done, _ = await asyncio.wait({task}, timeout=wait_s)
    if not done:
        return Tried(Knock("slow", wait_s), cold)
    found = task.result()
    if found.takes_a_call and cold:
        await _keep_awake(1, health.calls)
    return Tried(found, cold)


__all__ = [
    "AWAKE_FOR_S",
    "BUTTON_WAIT_S",
    "Awake",
    "Knock",
    "Tried",
    "before_a_dial",
    "keep_the_stand_in_awake",
    "kept_awake",
    "knock_address",
    "loop_waking_error",
    "try_the_call_service",
    "wake_for_somebody",
]
