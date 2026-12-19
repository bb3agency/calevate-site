"""Who our own loop has on the line now, for whoever is asked what a call does next (D-1122).

A phone company asks that when our loop's stream has closed, and says nothing of why. The loop tells
our API before it closes one itself (`worker/voice_service.leaving`), so a caller still held here
has been lost: the process died, or the line between them broke. They are connected again up to
`own_loop_reconnects` times, and after that their own business's phone is rung.

In Redis, because the one who is asked is `apps/voice-runtime`, inside the time a caller waits. With
nothing here, for whatever reason, the call ends as it did before this existed: the cheap mistake is
a lost caller who rings again, and the dear one a caller called back after a goodbye.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Final

from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis

log = get_logger(__name__)

#: Longer than the longest call with a transfer in it.
_KEPT_S: Final = 5 * 3600
_LOOK_S: Final = 1.0


@dataclass(frozen=True, slots=True)
class HeldCaller:
    #: Our id of the call.
    ref: str
    #: They may be connected again: it has not been done on this call as often as the console
    #: allowed when their present stream opened.
    again: bool
    #: Our loop could not begin this call at all and said so, so another stream would fail alike.
    broke: bool = False


def _key(carrier_call_id: str) -> str:
    return f"whyb:voice:held:{carrier_call_id}"


async def hold(carrier_call_id: str, *, ref: str, again: bool) -> None:
    try:
        async with asyncio.timeout(_LOOK_S):
            await get_redis().set(
                _key(carrier_call_id), f"{'again' if again else 'last'} {ref}", ex=_KEPT_S
            )
    except Exception as exc:  # the call goes ahead, and ends with its stream
        log.warning("caller_not_held", extra={"error": type(exc).__name__})


async def let_go(carrier_call_id: str) -> None:
    """Raises when it cannot be done: whoever asks tries again before closing the stream."""
    async with asyncio.timeout(_LOOK_S):
        await get_redis().delete(_key(carrier_call_id))


async def hand_on(carrier_call_id: str, *, ref: str) -> None:
    """Our loop cannot run this caller's call: when its stream closes they go to the business's
    phone or hear one sentence, and are not connected to the same failure again."""
    async with asyncio.timeout(_LOOK_S):
        await get_redis().set(_key(carrier_call_id), f"broke {ref}", ex=_KEPT_S, xx=True)


async def held(carrier_call_id: str) -> HeldCaller | None:
    try:
        async with asyncio.timeout(_LOOK_S):
            found = str(await get_redis().get(_key(carrier_call_id)) or "")
    except Exception as exc:
        log.warning("held_caller_unread", extra={"error": type(exc).__name__})
        return None
    state, _, ref = found.partition(" ")
    return HeldCaller(ref, again=state == "again", broke=state == "broke") if ref else None


__all__ = ["HeldCaller", "hand_on", "held", "hold", "let_go"]
