"""What we last heard on each webhook a vendor calls: the operator's "is it working" facts.

A hint in Redis, never a record: `webhook_inbox_events` says what was processed and
`platform_alerts` what was refused, but neither sees a delivery we verify and then ignore (a
vendor's own test event, an opened email), and that is the first thing an operator looks for
after pasting an address into a vendor's dashboard.

Written on the api's webhook routes only, past the vendor's signature headers. voice-runtime
writes nothing here: its ack budget already pays for one Redis and one Postgres round trip, and
its inbox rows answer the same question (`ops/webhook_status.py`).

`expected_since` is the start of a silence: the first thing we did that the vendor should have
reported back on and has not. Only the vendor's next delivery clears it.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, Literal

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis

log = get_logger(__name__)

Hook = Literal["razorpay", "resend", "whatsapp", "kyc"]

#: The `type` / `event` of our own self-test delivery. Verified and answered like any other and
#: never noted as heard from the vendor, which it was not.
SELF_TEST_EVENT: Final = "whyb.self_test"
#: A note is worth less than the ack it rides on.
_DEADLINE_S: Final = 0.3
#: Long enough to answer "when did we last hear" for a vendor that speaks monthly.
_TTL_S: Final = 400 * 24 * 3600

RECEIVED: Final = "received_at"
REFUSED: Final = "refused_at"
REASON: Final = "refused_reason"
STREAK: Final = "refused_since_received"
EXPECTED: Final = "expected_since"


def note_key(hook: str) -> str:
    return f"whyb:hook:{hook}"


@dataclass(frozen=True, slots=True)
class HookNotes:
    received_at: datetime | None = None
    refused_at: datetime | None = None
    refused_reason: str | None = None
    #: Refusals since the last delivery we accepted.
    refused_in_a_row: int = 0
    expected_since: datetime | None = None


async def note_received(hook: Hook) -> None:
    """A delivery the vendor signed reached us. Ends a silence and a run of refusals."""
    try:
        async with asyncio.timeout(_DEADLINE_S):
            pipe = get_redis().pipeline(transaction=True)
            pipe.hset(note_key(hook), RECEIVED, str(int(time.time())))
            pipe.hdel(note_key(hook), STREAK, EXPECTED)
            pipe.expire(note_key(hook), _TTL_S)
            await pipe.execute()
    except Exception as exc:
        log.warning("hook_note_unwritten", extra={"hook": hook, "error": type(exc).__name__})


async def note_refused(hook: Hook, reason: str) -> None:
    """A delivery carrying the vendor's signature headers was refused. `reason` is our code."""
    try:
        async with asyncio.timeout(_DEADLINE_S):
            pipe = get_redis().pipeline(transaction=True)
            pipe.hset(note_key(hook), mapping={REFUSED: str(int(time.time())), REASON: reason[:64]})
            pipe.hincrby(note_key(hook), STREAK, 1)
            pipe.expire(note_key(hook), _TTL_S)
            await pipe.execute()
    except Exception as exc:
        log.warning("hook_note_unwritten", extra={"hook": hook, "error": type(exc).__name__})


def note_expected(hook: Hook) -> None:
    """We did something the vendor reports back on. Synchronous: the email transport runs on a
    plain thread. The first one since the vendor last spoke starts the clock; later ones do not
    move it."""
    from apps.api.core.alert_admission import sync_redis

    try:
        client = sync_redis()
        client.hsetnx(note_key(hook), EXPECTED, str(int(time.time())))
        client.expire(note_key(hook), _TTL_S)
    except Exception as exc:
        log.warning("hook_note_unwritten", extra={"hook": hook, "error": type(exc).__name__})


def _instant(value: str | None) -> datetime | None:
    return datetime.fromtimestamp(int(value), UTC) if value and value.isdigit() else None


async def read_notes(hook: str) -> HookNotes:
    """Raises when Redis cannot answer: "we could not look" must not read as "never heard"."""
    found: dict[str, str] = await get_redis().hgetall(note_key(hook))  # type: ignore[misc]
    streak = found.get(STREAK, "0")
    return HookNotes(
        received_at=_instant(found.get(RECEIVED)),
        refused_at=_instant(found.get(REFUSED)),
        refused_reason=found.get(REASON),
        refused_in_a_row=int(streak) if streak.isdigit() else 0,
        expected_since=_instant(found.get(EXPECTED)),
    )


def carries_any(headers: Mapping[str, str], *names: str) -> bool:
    """Whether a request carries any of the headers its vendor always sends. Without one it is
    somebody trying addresses, which may be refused and logged and must never alarm."""
    return any(headers.get(name) for name in names)


def refuse_unsigned(hook: str) -> ProblemError:
    log.info("webhook_unsigned", extra={"hook": hook})
    return ProblemError.unauthorized("This was not signed, so it was not taken.")


__all__ = [
    "SELF_TEST_EVENT",
    "Hook",
    "HookNotes",
    "carries_any",
    "note_expected",
    "note_key",
    "note_received",
    "note_refused",
    "read_notes",
    "refuse_unsigned",
]
