"""Ending a warm hand-over nobody joined (`engine/plivo_mpc`).

`settle_warm_hand_over` runs for one of three reasons, each idempotent:

* `deadline`: the ringing and the time to take the call are over. A room nobody joined is ended,
  and the person's leg with it, so the caller goes back to the agent.
* `person_gone`: the person's leg ended before they joined: they declined, did not press the key,
  or were never reached. The room is ended at once rather than at the deadline.
* `caller_left`: the caller left the room. A person still ringing or listening is let go.

A person who joined is never touched here: their room ends when either of the two hangs up.
"""

from __future__ import annotations

from typing import Any, Final, Literal, cast, get_args

from arq import Retry
from calevate_shared.backoff import ladder_delay_s

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, job_try
from apps.api.engine.carriers import PlivoCarrier, carrier
from apps.api.engine.plivo_mpc import drop_person, end_room
from apps.api.reliability import warm_hand_over as warm

log = get_logger(__name__)

Why = Literal["deadline", "person_gone", "caller_left"]
_WHYS: Final = frozenset(get_args(Why))


#: Waits between tries, short because the caller is on hold meanwhile.
RETRY_BACKOFF_S: Final[tuple[float, ...]] = (2.0, 6.0)


async def settle_warm_hand_over(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Tried again when the phone company does not answer: the deadline is the last thing that
    ends a room nobody joined, and a caller left in one holds until they hang up."""
    attempt = job_try(ctx)
    try:
        return await _settle(payload)
    except ProblemError as exc:
        if attempt < WORKER_MAX_TRIES:
            raise Retry(defer=ladder_delay_s(RETRY_BACKOFF_S, attempt)) from exc
        raise


async def _settle(payload: dict[str, Any]) -> str:
    name = str(payload.get("room") or "")
    why = str(payload.get("why") or "")
    line = carrier("plivo")
    if warm.call_of_room(name) is None or why not in _WHYS or not isinstance(line, PlivoCarrier):
        return "unknown"
    if await warm.joined_at(name) is not None:
        return "joined"
    if (sub := await warm.account(name)) is not None:
        # The room is the client sub-account's the caller's call was on (D-1126).
        line = await line.acting_as(sub)
    if cast("Why", why) == "caller_left":
        await drop_person(line, name)
        return "person_let_go"
    await warm.mark_unanswered(name)
    if await warm.joined_at(name) is not None:
        return "joined"
    try:
        await drop_person(line, name)
    except ProblemError as exc:
        # Ending the room is what brings the caller back; a leg left ringing ends by itself.
        log.warning("warm_hand_over_person_not_dropped", extra={"code": exc.code})
    await end_room(line, name)
    log.info("warm_hand_over_unanswered", extra={"why": why})
    return "caller_back"


__all__ = ["settle_warm_hand_over"]
