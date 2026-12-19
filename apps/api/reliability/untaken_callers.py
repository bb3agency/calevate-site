"""Callers our own loop does not take, and the phone they are rung through to (D-1120).

Our loop is down or full, the business already has every place it may have, or the sound could not
be connected. `apps/voice-runtime` decides what the caller hears then, so this is the little it may
read: whether our loop ever had the call, and the phone the business gave for callers its agent
cannot take (`healer/protection`). Asked only on that path, and every read is bounded by the caller
of these functions: an ordinary call is answered without the database (hard rule 3).
"""

from __future__ import annotations

from typing import Final, Literal, get_args
from uuid import UUID

from sqlalchemy import text

from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis
from apps.api.db.session import dialled_number_session, tenant_session, voice_call_session

log = get_logger(__name__)

#: Why we did not take the call. It becomes the call's cause on the client's list, and says that an
#: outage alarm of its own is not owed (`workers/voice_calls`).
Untaken = Literal["loop_down", "loop_full", "business_full"]
#: The phone company says a call is over only once it is, the rung phone's conversation included.
_NOTE_KEPT_S: Final = 6 * 3600

#: The phone of a business whose agent is live on this number. None for a number on hold, a closed
#: or erasing account, an agent switched off by its owner, and one stopped for want of credit:
#: nobody pays for that caller's second leg.
_PHONE_SQL: Final = text(
    "SELECT f.phone_e164 FROM phone_numbers n "
    "JOIN organizations o ON o.id = n.tenant_id AND o.deleted_at IS NULL AND o.status <> 'churned' "
    "JOIN heal_fallback_phones f ON f.tenant_id = n.tenant_id "
    "LEFT JOIN inbound_lines l ON l.id = n.inbound_line_id AND l.archived_at IS NULL "
    "AND l.published_at IS NOT NULL "
    "JOIN agents a ON a.id = COALESCE(l.agent_id, n.agent_id) AND a.status = 'live' "
    "AND a.deleted_at IS NULL AND a.archived_at IS NULL "
    "AND COALESCE(a.inbound_silence_reason, 'healer') = 'healer' "
    "WHERE n.id = :id AND n.released_at IS NULL "
    "AND NOT EXISTS (SELECT 1 FROM phone_number_holds h WHERE h.number_id = n.id "
    "AND h.ended_at IS NULL) "
    "AND NOT EXISTS (SELECT 1 FROM tenant_erasure_requests e WHERE e.tenant_id = n.tenant_id)"
)


async def phone_for(*, caller: str, number: str) -> str | None:
    """Who takes a caller of `number` in our loop's place, or None.

    None too for a caller who shows that same number, or who is that phone: a business phone that
    forwards to us when nobody picks up would bring the same call round for ever."""
    if not number or caller == number:
        return None
    async with dialled_number_session(number) as session:
        found = (
            await session.execute(
                text(
                    "SELECT tenant_id, id FROM phone_numbers "
                    "WHERE e164 = :e AND released_at IS NULL"
                ),
                {"e": number},
            )
        ).first()
    if found is None:
        return None
    async with tenant_session(UUID(str(found[0]))) as session:
        phone = (await session.execute(_PHONE_SQL, {"id": found[1]})).scalar()
    return None if phone is None or phone == caller else str(phone)


async def loop_has_had(carrier_call_id: str) -> bool:
    """Has this caller been with our loop, this time on the line? One who was put through to a
    person and has not been taken back since has not."""
    async with voice_call_session(carrier_call_id) as session:
        row = await session.execute(
            text(
                "SELECT 1 FROM voice_calls WHERE carrier_call_id = :key "
                "AND opened_at IS NOT NULL AND handed_over_at IS NULL LIMIT 1"
            ),
            {"key": carrier_call_id},
        )
        return row.first() is not None


def _key(carrier_call_id: str) -> str:
    return f"whyb:voice:untaken:{carrier_call_id}"


async def note_untaken(carrier_call_id: str, why: Untaken) -> None:
    try:
        await get_redis().set(_key(carrier_call_id), why, ex=_NOTE_KEPT_S, nx=True)
    except Exception as exc:  # the call is kept as one that met no loop, which it is
        log.warning("untaken_call_unnoted", extra={"error": type(exc).__name__})


async def why_untaken(carrier_call_id: str) -> str:
    """The reason noted, or empty."""
    try:
        why = str(await get_redis().get(_key(carrier_call_id)) or "")
    except Exception as exc:
        log.warning("untaken_call_unread", extra={"error": type(exc).__name__})
        return ""
    return why if why in get_args(Untaken) else ""


def _refused_key(carrier_call_id: str) -> str:
    return f"whyb:voice:refused:{carrier_call_id}"


#: Longer than it takes a phone company to ask what comes after the stream.
_REFUSED_KEPT_S: Final = 600


async def note_refused(carrier_call_id: str) -> None:
    """Our API would not open this call, on whichever loop asks."""
    try:
        await get_redis().set(_refused_key(carrier_call_id), "1", ex=_REFUSED_KEPT_S)
    except Exception as exc:
        log.warning("refused_call_unnoted", extra={"error": type(exc).__name__})


async def was_refused(carrier_call_id: str) -> bool:
    """True when it cannot be said: another loop would keep a refused caller waiting in silence
    only to be refused again."""
    try:
        return bool(await get_redis().exists(_refused_key(carrier_call_id)))
    except Exception as exc:
        log.warning("refused_call_unread", extra={"error": type(exc).__name__})
        return True


def _phone_key(carrier_call_id: str) -> str:
    return f"whyb:voice:phone-rung:{carrier_call_id}"


#: The phone was rung and has not been heard of since.
_RUNG: Final = "rung"


async def note_phone_rung(carrier_call_id: str) -> None:
    """The call's record waits for word of that phone, whose leg we pay for."""
    try:
        await get_redis().set(_phone_key(carrier_call_id), _RUNG, ex=_NOTE_KEPT_S, nx=True)
    except Exception as exc:  # its seconds are still costed when they come
        log.warning("phone_rung_unnoted", extra={"error": type(exc).__name__})


async def note_phone_talked(carrier_call_id: str, seconds: int) -> None:
    """Kept for a caller our loop never had, whose call is recorded only once it is over."""
    await get_redis().set(_phone_key(carrier_call_id), str(seconds), ex=_NOTE_KEPT_S)


async def phone_rung(carrier_call_id: str) -> tuple[bool, int | None]:
    """(the business's phone was rung for this caller, the seconds it was on the call once told)."""
    try:
        told = str(await get_redis().get(_phone_key(carrier_call_id)) or "")
    except Exception as exc:
        log.warning("phone_rung_unread", extra={"error": type(exc).__name__})
        return False, None
    return bool(told), int(told) if told.isdigit() else None


__all__ = [
    "Untaken",
    "loop_has_had",
    "note_phone_rung",
    "note_phone_talked",
    "note_refused",
    "note_untaken",
    "phone_for",
    "phone_rung",
    "was_refused",
    "why_untaken",
]
