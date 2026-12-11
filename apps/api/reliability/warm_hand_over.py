"""What one warm hand-over on Plivo keeps between its requests (`engine/plivo_mpc`).

A warm hand-over is a room of the phone company's (a multiparty call) with the caller waiting in
it and a person rung into it, who hears who is calling and why before they join. Its requests
come from four directions: our API starts it, the phone company asks voice-runtime for the
caller's document, the words the person hears and what the caller does after it, and tells it
who joined and left; a worker ends it when the person never joins. They share what they must
know here, in Redis, because the ones who ask are inside the time somebody on the line waits.

Every key is the room's name, which is ours: the call and which transfer of it this is. The
words the person hears carry what the caller said, so they are sealed at rest like a delivery.
With nothing here the caller is treated as not put through: they come back to the agent, which
is the cheap mistake beside a dead line.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Final
from uuid import UUID

from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings, tenant_id_list
from apps.api.reliability.call_claims import callback_address
from apps.api.reliability.engine_intake_keys import open_delivery, seal_delivery

log = get_logger(__name__)

_ENGINE: Final = "pipecat"
_LOOK_S: Final = 1.0
#: Past the longest conversation a transfer may have, so a person who joined is still known as
#: joined when the caller's room ends (`hand_over_max_minutes`, at most 240).
_KEPT_S: Final = 5 * 3600
_NAME: Final = re.compile(r"^cv-([0-9a-f]{32})-(\d)$")
#: What the caller's waiting ended as, when it was not the person joining.
UNANSWERED: Final = "unanswered"


def room_name(call_id: UUID, number: int) -> str:
    """Unique per account among live rooms, as the phone company requires: one call's one
    transfer. Letters, digits and hyphens only."""
    return f"cv-{call_id.hex}-{number}"


def call_of_room(name: str) -> tuple[UUID, int] | None:
    matched = _NAME.match(name)
    return None if matched is None else (UUID(matched.group(1)), int(matched.group(2)))


def addresses(ref: str, number: int) -> dict[str, str]:
    """Where the phone company asks or tells us about one warm hand-over, each carrying our key
    (`carrier_routes`, the `warm-*` routes)."""
    base = get_settings().webhook_base_url
    return {
        kind: callback_address(base, "plivo", f"warm-{kind}", ref=ref, transfer=str(number))
        for kind in ("caller", "hold", "whisper", "room", "person", "after")
    }


def warm_for(tenant_id: UUID) -> bool:
    """Is this business's hand-over the warm one? Off unless an operator named it."""
    return tenant_id in tenant_id_list(
        get_settings().warm_hand_over_tenant_ids, unreadable="warm_hand_over_tenant_unparseable"
    )


def _key(name: str, what: str) -> str:
    return f"calevate:voice:warm:{name}:{what}"


async def _set(name: str, what: str, value: str) -> bool:
    try:
        async with asyncio.timeout(_LOOK_S):
            await get_redis().set(_key(name, what), value, ex=_KEPT_S)
    except Exception as exc:  # each reader has its own answer for nothing being there
        log.warning("warm_hand_over_unkept", extra={"what": what, "error": type(exc).__name__})
        return False
    return True


async def _get(name: str, what: str) -> str | None:
    try:
        async with asyncio.timeout(_LOOK_S):
            found = await get_redis().get(_key(name, what))
    except Exception as exc:
        log.warning("warm_hand_over_unread", extra={"what": what, "error": type(exc).__name__})
        return None
    return None if found is None else str(found)


async def keep_whisper(name: str, words: str) -> None:
    sealed = seal_delivery(words, engine=_ENGINE, execution_id=name, event_name="whisper")
    await _set(name, "whisper", json.dumps(sealed))


async def whisper(name: str) -> str | None:
    kept = await _get(name, "whisper")
    if kept is None:
        return None
    try:
        return open_delivery(json.loads(kept), engine=_ENGINE, execution_id=name).decode()
    except Exception as exc:
        log.warning("warm_hand_over_unread", extra={"what": "whisper", "error": type(exc).__name__})
        return None


async def keep_person(name: str, carrier_call_id: str) -> None:
    """The phone company's id of the person's leg, so it can be ended while it rings."""
    await _set(name, "person", carrier_call_id)


async def person(name: str) -> str | None:
    return await _get(name, "person")


async def keep_account(name: str, subaccount: str) -> None:
    """The client sub-account the room was made on (D-1126), so it is ended as that account."""
    await _set(name, "account", subaccount)


async def account(name: str) -> str | None:
    return await _get(name, "account")


async def note_joined(name: str) -> None:
    """The person took the call. The first word of it is kept: the phone company repeats its
    callbacks, and the conversation's length runs from the first."""
    try:
        async with asyncio.timeout(_LOOK_S):
            await get_redis().set(_key(name, "joined"), str(int(time.time())), ex=_KEPT_S, nx=True)
    except Exception as exc:
        log.warning("warm_hand_over_unkept", extra={"what": "joined", "error": type(exc).__name__})


async def joined_at(name: str) -> int | None:
    found = await _get(name, "joined")
    return int(found) if found and found.isdigit() else None


async def mark_unanswered(name: str) -> bool:
    """The person is not taking it: said before the room is ended, so whoever is told the caller
    left it knows why. False when the person joined first, or it could not be said."""
    try:
        async with asyncio.timeout(_LOOK_S):
            redis = get_redis()
            if await redis.exists(_key(name, "joined")):
                return False
            await redis.set(_key(name, "ended"), UNANSWERED, ex=_KEPT_S)
    except Exception as exc:
        log.warning("warm_hand_over_unkept", extra={"what": "ended", "error": type(exc).__name__})
        return False
    return True


async def unanswered(name: str) -> bool:
    return await _get(name, "ended") == UNANSWERED


__all__ = [
    "UNANSWERED",
    "addresses",
    "call_of_room",
    "joined_at",
    "keep_person",
    "keep_whisper",
    "mark_unanswered",
    "note_joined",
    "person",
    "room_name",
    "unanswered",
    "warm_for",
    "whisper",
]
