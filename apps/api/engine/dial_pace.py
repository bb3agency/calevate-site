"""Spacing our dials on a carrier to the calls per second its account allows.

Plivo's India accounts place 2 calls a second by default, account-wide; a Make Call above that
is accepted and QUEUED, then dialled as the rate drops, so it rings later than we asked
(VERIFIED-VENDOR-DOCS, read 11 Dec 2026: `https://www.plivo.com/docs/voice/concepts/
account-limits.md`, "India data region" and "Queued. The request is accepted and dialed as your
rate drops"). A late ring is not harmless on our side: the call's record, its ring timer and the
campaign's pacing all start at the request. So each dial takes the next slot of a schedule
shared by every process through Redis, and waits for it.

A SCHEDULE RATHER THAN A WINDOW COUNTER. A per-second counter lets a whole second's dials go in
the same millisecond at the window's edge, twice in a row; one slot every `1/cps` seconds never
sends two closer than that, which is what the carrier measures.

A dial whose slot is further off than `MAX_WAIT_S` takes none and is refused as
`engine_rate_limited`, which spends no campaign attempt: a request handler must not sleep for a
queue. It goes out on a later dispatch tick (a lead's call is booked as a call-back due now). It is
`DialsQueuedError`, our own queue and not the carrier's refusal, so it holds no other dial: one
client's burst of new leads must not stop every other client's calls.

Without Redis the dial goes ahead unpaced: the carrier queues rather than refuses above the
rate, so the cost of an outage here is late rings, not lost calls.

Outbound only: inbound calls are not ours to pace and never pass through here.
"""

from __future__ import annotations

import asyncio
import math
from typing import Final

from calevate_shared.voice_session import CarrierName

from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis
from apps.api.engine.vendor_http import DialsQueuedError

log = get_logger(__name__)

#: Every carrier's schedule lives under this.
KEY_PREFIX = "calevate:dial_pace"

#: The longest a dial waits for its slot before it is refused instead.
MAX_WAIT_S: Final = 5.0

#: The next free slot, as Redis's own clock in milliseconds, so every process agrees on now.
_RESERVE_LUA: Final = """
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local free = tonumber(redis.call('GET', KEYS[1]) or '0')
local at = math.max(now, free)
local wait = at - now
if wait > tonumber(ARGV[2]) then
  return -wait
end
local after = at + tonumber(ARGV[1])
redis.call('SET', KEYS[1], after, 'PX', after - now + 1000)
return wait
"""


def pace_key(carrier: CarrierName) -> str:
    return f"{KEY_PREFIX}:{carrier}"


async def take_dial_slot(carrier: CarrierName, calls_per_second: int) -> float:
    """Wait for this dial's slot. Returns the seconds waited; raises when it is too far off."""
    spacing_ms = math.ceil(1000 / calls_per_second)
    try:
        wait_ms = int(
            await get_redis().eval(  # type: ignore[misc]
                _RESERVE_LUA,
                1,
                pace_key(carrier),
                str(spacing_ms),
                str(int(MAX_WAIT_S * 1000)),
            )
        )
    except Exception as exc:
        log.warning(
            "dial_pace_unavailable", extra={"carrier": carrier, "error": type(exc).__name__}
        )
        return 0.0
    if wait_ms < 0:
        log.warning("dial_pace_backlog", extra={"carrier": carrier, "wait_ms": -wait_ms})
        raise DialsQueuedError(retry_after_s=-wait_ms / 1000)
    if wait_ms:
        await asyncio.sleep(wait_ms / 1000)
    return wait_ms / 1000


__all__ = ["KEY_PREFIX", "MAX_WAIT_S", "pace_key", "take_dial_slot"]
