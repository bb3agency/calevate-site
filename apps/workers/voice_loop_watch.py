"""Our own call loop, asked every two minutes whether it would take a call (D-1098).

Without this the first sign of a stopped loop is somebody who rang and heard nothing
(`voice_loop_did_not_answer`). Read only while something of ours answers on the loop: while it is
the engine in use, or while an agent or line is kept on it.
"""

from __future__ import annotations

import asyncio
from typing import Any, Final, Literal

from sqlalchemy import text

from apps.api.core.alerting import alert, resolve_alert
from apps.api.core.settings import get_settings
from apps.api.db.session import untenanted_session
from apps.api.engine.health import count_engine_failure
from apps.api.engine.loop_health import LoopHealth, read_loop_health, take_reading
from apps.api.engine.loop_wake import keep_the_stand_in_awake
from apps.api.reliability.loop_reading import ANSWER_READING_S, kept_reading, place_for

#: Every odd minute, between the sweeps of its calls.
WATCH_MINUTES: Final = set(range(1, 60, 2))
#: Before a bad reading is believed. A deploy or a crash is over inside it
#: (`docs/VOICE-WORKER.md`, "When something fails").
SECOND_LOOK_S: Final = 20.0


async def loop_in_use() -> bool:
    """Is our loop the engine in use, or does anything of ours work on it?"""
    return get_settings().engine == "pipecat" or await _carries_agents()


async def _carries_agents() -> bool:
    async with untenanted_session() as session:
        row = await session.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM engine_agent_routes "
                "WHERE active AND left_at IS NULL AND engine = 'pipecat')"
            )
        )
        return bool(row.scalar_one())


Trouble = Literal["down", "secret", "full", "unread"]
#: Pipecat Cloud holds our loop and does not answer our questions about it. The loop may be well
#: (`loop_health`), so calls go on; but one that stopped would be seen only by its callers.
PIPECAT_CLOUD_UNREAD: Final = "pipecat_cloud_unread"


def trouble(health: LoopHealth) -> Trouble | None:
    """What this reading calls for an alarm about. A loop with no address has an alarm of its own
    (`voice_worker_not_configured`)."""
    if health.state == "hosted":
        return "unread"
    if health.state in ("unreachable", "stopping", "absent"):
        return "down"
    if health.state != "running":
        return None
    if health.api == "refused":
        return "secret"
    if health.api == "unreachable":
        # It is up and can open no call, so callers are turned away as `loop_down`, which owes no
        # alarm of its own. Our API may be up, and only the loop's way to it broken.
        return "down"
    return "full" if health.full else None


def _raise(found: Trouble, health: LoopHealth) -> None:
    if found == "down":
        alert(
            "WORKER_STALL",
            "voice_loop_down",
            detail="our call loop does not answer at its address, or answers and takes no calls, "
            "or cannot reach our API. Callers get the business's backup phone or a busy line. "
            "On its server run "
            "scripts/voice-loop-check.sh, which says what is wrong.",
        )
    elif found == "secret":
        alert(
            "WORKER_STALL",
            "voice_loop_secret_refused",
            detail="our call loop holds another secret than the one saved in the console, so every "
            "call is refused. Put the console's value in .env.voice and restart the loop.",
        )
    elif found == "unread":
        alert(
            "WORKER_STALL",
            "pipecat_cloud_unread",
            detail="Pipecat Cloud does not answer our questions about our call loop, so one "
            "that stopped, or is full, would not be seen before its callers. Calls are not held "
            "for it. Check the private key in the Pipecat Cloud panel of the engine's set-up page.",
        )
    else:
        alert(
            "WORKER_STALL",
            "voice_loop_full",
            detail=f"our call loop has {health.calls} calls on and takes {health.max_calls}. The "
            "next caller gets the business's backup phone or a busy line until one ends.",
        )


async def _stood_in() -> bool:
    """Does Pipecat Cloud take the calls our own server does not (`loop_health.take_reading`)?"""
    reading = await kept_reading()
    if reading is None or not reading.younger_than(ANSWER_READING_S):
        return False
    return place_for(get_settings(), reading) != get_settings().voice_worker_runs_on


async def watch_voice_loop(ctx: dict[str, Any]) -> str:
    del ctx
    if not await loop_in_use():
        return "not_in_use"
    health = await read_loop_health(get_settings())
    found = trouble(health)
    if health.state == "absent" and not await _carries_agents():
        # Not made yet, and nobody to miss it; `own_loop_heal` says what is left to do.
        return "not_made"
    if found is None or (found == "unread" and not get_settings().pipecat_cloud_private_key):
        # With no key saved there is nobody to ask; `own_loop_heal` says the key is missing.
        resolve_alert("WORKER_STALL", "voice_loop_stood_in")
        return "ok"
    await asyncio.sleep(SECOND_LOOK_S)
    health = await read_loop_health(get_settings())
    if trouble(health) != found:
        return "passing"
    if found != "secret" and await _stood_in():
        alert(
            "WORKER_STALL",
            "voice_loop_stood_in",
            detail="our own call server is down or full, so new calls go to Pipecat Cloud until it "
            "takes calls again. Callers are answered: one instance is started there and kept "
            "ready, so only who rings in the first moments waits in silence. On the call loop's "
            "server run scripts/voice-loop-check.sh.",
        )
        return "stood_in"
    _raise(found, health)
    return found


#: Between two looks at a loop that seems down: a ringing phone gets a busy line on the strength of
#: this, so one lost request must not be enough.
AGAIN_S: Final = 1.0
READ_SECONDS: Final = {1, 11, 21, 31, 41, 51}


async def _may_ring() -> bool:
    """Can anybody ring our loop: the engine in use, or an agent of ours kept on it, left there
    with a number included."""
    if get_settings().engine == "pipecat":
        return True
    async with untenanted_session() as session:
        row = await session.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM engine_agent_routes "
                "WHERE active AND engine = 'pipecat')"
            )
        )
        return bool(row.scalar_one())


async def read_voice_loop(ctx: dict[str, Any]) -> str:
    """Keep the loop's standing for whoever answers a ringing phone, who may not ask for himself
    (`reliability/loop_reading`)."""
    del ctx
    if not await _may_ring():
        return "not_in_use"
    reading = await take_reading(get_settings())
    if reading.standing == "down":
        await asyncio.sleep(AGAIN_S)
        reading = await take_reading(get_settings())
    await keep_the_stand_in_awake(get_settings(), reading)
    if (
        reading.standing == "down"
        and get_settings().voice_worker_stream_url
        and await _carries_agents()
    ):
        # A loop that is down fails every call and answers no request we could count, so each
        # look counts as one: what opens its outage, and what keeps its lines from being given
        # back to it (`workers/healer._engine_failures`).
        await count_engine_failure("pipecat", kind="unreachable")
    return reading.standing


__all__ = [
    "AGAIN_S",
    "PIPECAT_CLOUD_UNREAD",
    "READ_SECONDS",
    "SECOND_LOOK_S",
    "WATCH_MINUTES",
    "loop_in_use",
    "read_voice_loop",
    "trouble",
    "watch_voice_loop",
]
