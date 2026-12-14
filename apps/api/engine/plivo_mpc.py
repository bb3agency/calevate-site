"""The warm hand-over on Plivo: the person hears who is calling and why before they are joined.

The plain transfer (`PlivoCarrier.hand_over`) moves the caller to a `<Dial>`, and the person
hears the caller the moment they pick up. This one moves the caller into a multiparty call of
their own, where they wait, and rings the person into it with a key to press. Before the key the
person hears our words about the call (`confirm_key_sound_url`), and only a person who presses it
joins; the room starts when they do. Nobody joining in time ends the room, and the caller goes on
to what follows it in their document: back to the agent, as after a transfer nobody answered
(`carrier_routes.plivo_warm_after`). The order is Plivo's guide's, caller first and then the
person (plivo.com/docs/voice/use-cases/transfer-to-human-agent/multiparty-call, read
11 Dec 2026).

We keep the person's join out of the caller's hearing by the room not having started, rather
than by holding the caller as the guide does: the guide briefs the person with an AI participant
in the room, and ours speaks before the person enters it, so there is nothing for the caller to
overhear and no hold to undo.

UNPROVEN ON A REAL CALL (`runbooks/carriers.md`): that `confirm_key_sound_url` is fetched as XML
the way `<Dial confirmSound>` is (plivo.com/docs/voice/xml/routing says so for Dial; the
multiparty pages say only "Audio to play before confirm key"); what the person who never presses
the key hears and when Plivo gives up on them (no confirm timeout is documented, so a deadline of
ours ends the room); and the shape of Add Participant's answer. Each is built so being wrong
leaves the caller with the agent, never on a dead line.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Final
from urllib.parse import quote
from uuid import UUID

from calevate_shared.engine import E164

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import enqueue, job_id_for
from apps.api.core.settings import get_settings
from apps.api.engine.carriers import PlivoCarrier
from apps.api.reliability import warm_hand_over as warm

log = get_logger(__name__)

#: `workers/warm_hand_over.settle_warm_hand_over`. A literal for `scripts/check_job_wiring`.
SETTLE_JOB: Final = "settle_warm_hand_over"
#: Beyond the ringing and the time to take the call, for the phone company to tell us.
_DEADLINE_SLACK_S: Final = 10


def _digits(e164: str) -> str:
    return "".join(ch for ch in e164 if ch.isdigit())


def _room(name: str) -> str:
    return f"/MultiPartyCall/name_{quote(name, safe='')}/"


async def put_through(
    line: PlivoCarrier,
    carrier_call_id: str,
    *,
    ref: str,
    call_id: UUID,
    to: E164,
    caller_id: E164,
    number: int,
    whisper: str,
) -> None:
    """Move the caller into their room, then ring the person into it. Raises only for the move, so a
    refusal is the plain hand-over's refusal. A move the phone company did not answer for may have
    been made all the same: whoever finds that it was rings the person with `ring_person`."""
    name = warm.room_name(call_id, number)
    at = warm.addresses(ref, number)
    await warm.keep_whisper(name, whisper)
    if line.subaccount is not None:
        await warm.keep_account(name, line.subaccount)
    safe = quote(carrier_call_id, safe="")
    await line.request(
        "POST",
        f"/Call/{safe}/",
        route="/Call/{id}/",
        json={"legs": "aleg", "aleg_url": at["caller"], "aleg_method": "POST"},
    )
    await ring_person(
        line, carrier_call_id, ref=ref, call_id=call_id, to=to, caller_id=caller_id, number=number
    )


async def ring_person(
    line: PlivoCarrier,
    carrier_call_id: str,
    *,
    ref: str,
    call_id: UUID,
    to: E164,
    caller_id: E164,
    number: int,
) -> None:
    """Ring the person into the room a caller is already waiting in. Never raises for the phone
    company: a person who cannot be rung ends the room, and the caller goes back to the agent."""
    name = warm.room_name(call_id, number)
    at = warm.addresses(ref, number)
    await line.stop_streams(quote(carrier_call_id, safe=""))
    await _ends_by_itself(name, ref)
    try:
        answered = await line.request(
            "POST",
            _room(name) + "Participant/",
            route="/MultiPartyCall/{name}/Participant/",
            json=_person(at, to=to, caller_id=caller_id),
        )
    except ProblemError as exc:
        log.warning("warm_hand_over_person_not_rung", extra={"code": exc.code})
        await warm.mark_unanswered(name)
        try:
            await end_room(line, name)
        except ProblemError as ended:
            # The deadline ends it instead.
            log.warning("warm_hand_over_room_not_ended", extra={"code": ended.code})
        return
    leg = _person_leg(answered)
    if leg:
        await warm.keep_person(name, leg)


def _person(at: dict[str, str], *, to: E164, caller_id: E164) -> dict[str, Any]:
    """Add a Participant, role `agent` (plivo.com/docs/voice/api/multiparty-calls, read
    11 Dec 2026). The room's own settings are sent here too, the same as the caller's document
    gives them, because whichever arrives first makes the room."""
    cfg = get_settings()
    return {
        "role": "agent",
        "from": _digits(caller_id),
        "to": _digits(to),
        "ring_timeout": cfg.hand_over_ring_seconds,
        "max_duration": cfg.hand_over_max_minutes * 60,
        "confirm_key": cfg.warm_hand_over_accept_key,
        "confirm_key_sound_url": at["whisper"],
        "confirm_key_sound_method": "POST",
        "start_mpc_on_enter": True,
        "end_mpc_on_exit": True,
        "enter_sound": "none",
        "exit_sound": "none",
        "wait_music_url": at["hold"],
        "wait_music_method": "POST",
        "status_callback_url": at["room"],
        "status_callback_method": "POST",
        "status_callback_events": "participant-state-changes",
        "call_status_callback_url": at["person"],
        "call_status_callback_method": "POST",
    }


def _person_leg(answered: Any) -> str:
    """The person's call, by whichever name the answer gives it. Add Participant's answer is not
    shown on Plivo's page; its Make Call names a `request_uuid` (a list for several)."""
    if not isinstance(answered, dict):
        return ""
    found = answered.get("request_uuid")
    if isinstance(found, list):
        found = found[0] if found else None
    if not found:
        calls = answered.get("calls")
        first = calls[0] if isinstance(calls, list) and calls else None
        found = first.get("call_uuid") if isinstance(first, dict) else None
    return found if isinstance(found, str) else ""


async def _ends_by_itself(name: str, ref: str) -> None:
    """The room is ended when nobody has joined by the end of the ringing and the time to take
    the call, whatever the phone company says or does not say meanwhile."""
    cfg = get_settings()
    wait = cfg.hand_over_ring_seconds + cfg.warm_hand_over_accept_seconds + _DEADLINE_SLACK_S
    try:
        await enqueue(
            SETTLE_JOB,
            {"room": name, "ref": ref, "why": "deadline"},
            job_id=job_id_for(SETTLE_JOB, name, "deadline"),
            _defer_by=timedelta(seconds=wait),
        )
    except Exception as exc:
        # The person's own ending still ends the room; this is for one that never says.
        log.warning("warm_hand_over_deadline_unqueued", extra={"error": type(exc).__name__})


async def end_room(line: PlivoCarrier, name: str) -> None:
    """End a Multiparty Call: the caller, who came in by XML, goes on to the next element of
    their document. A room already over is no failure."""
    await line.request(
        "DELETE", _room(name), route="/MultiPartyCall/{name}/", absent_is_success=True
    )


async def drop_person(line: PlivoCarrier, name: str) -> None:
    """End the person's leg if it is still ringing or listening."""
    leg = await warm.person(name)
    if leg:
        await line.hang_up(leg)


__all__ = ["SETTLE_JOB", "drop_person", "end_room", "put_through", "ring_person"]
