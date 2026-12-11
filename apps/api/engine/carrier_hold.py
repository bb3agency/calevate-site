"""A number on our own Plivo account forwarded to a person while its agent is broken, and given
back exactly as it was (D-701, D-1097).

A number Bolna answers on our account answers through whatever Plivo `application` it points at
(`own-loop-findings/2026-12-02/plivo/numbers_account-phone-numbers.md`, the `application`
attribute and "Update an Account Phone Number", `app_id`). The hold points it at an application
of our own whose answer address is a document that rings the person
(`voice-runtime/carrier_routes.plivo_forward`, `<Dial>` per `plivo/voice_xml_routing.md`), which
happens before Bolna or any agent hears the call: unlike the agent-level hold
(`engine/bolna_line.forward_line`) it does not depend on the broken part.

WHAT IT POINTED AT BEFORE IS KEPT IN THE HOLD ITSELF. The hold's application is made before the
number is moved, and its answer address carries the previous application's id (`was`). So every
state a crash can leave is readable from Plivo alone: no hold application (nothing done), one
the number does not point at yet (the move is made again), one it points at (held), and a
number put back whose application is still there (it is deleted). A copy in our database could
disagree with the number after a rolled-back transaction; this cannot. One writer at a time per
number (`agent_lock.writing_agent`), so a hold and a restore never interleave.

A number whose `application` is not the URI of an application (a Zentrunk trunk, say: `app_id`
also takes a trunk id) is not held: nothing here could prove the put-back equal to what was
there, and its callers get the agent-level hold instead.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final
from urllib.parse import parse_qs, urlsplit

from calevate_shared.engine import E164

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.engine.agent_lock import writing_agent
from apps.api.engine.carriers import PlivoCarrier, carrier
from apps.api.engine.vendor_http import EngineRejectedError
from apps.api.reliability.call_claims import callback_address, forward_claim
from apps.api.reliability.engine_intake_keys import sign_call_claim

log = get_logger(__name__)

#: The hold's application is found by this name and the number's digits.
HOLD_PREFIX: Final = "calevate-hold-"
#: The answer address's parameter that keeps the application the number answered through.
WAS_PARAM: Final = "was"
#: `was` for a number that answered through no application.
_NONE: Final = "none"
_APPLICATION_URI: Final = re.compile(r"/Application/([A-Za-z0-9_-]+)/?$")


def _plivo() -> PlivoCarrier:
    plivo = carrier("plivo")
    if not isinstance(plivo, PlivoCarrier):
        raise TypeError("the Plivo carrier is not installed")
    return plivo


def hold_name(e164: E164) -> str:
    return f"{HOLD_PREFIX}{''.join(ch for ch in e164 if ch.isdigit())}"


def forward_address(to: E164, *, was: str) -> str:
    claim = forward_claim(to=to)
    return callback_address(
        get_settings().webhook_base_url,
        "plivo",
        "forward",
        claim=claim,
        signature=sign_call_claim(claim),
        **{WAS_PARAM: was},
    )


def _was_of(application: Mapping[str, Any]) -> str | None:
    found = parse_qs(urlsplit(str(application.get("answer_url") or "")).query).get(WAS_PARAM)
    return found[0] if found else None


def application_id(uri: str | None) -> str | None:
    """The id in a number's `application` URI; None for none, or for a trunk id."""
    if uri is None:
        return None
    matched = _APPLICATION_URI.search(uri)
    return matched.group(1) if matched else None


def _lost_record() -> ProblemError:
    return ProblemError(
        kind="dependency",
        code="carrier_hold_record_lost",
        title="The number's own answering could not be read back",
        detail="The phone company's record of what this number answered through before the "
        "hold is gone, so it cannot be put back by itself.",
        remediation="Point the number at the voice platform's application in the phone "
        "company's console, then delete the application named calevate-hold.",
    )


def ready() -> bool:
    return _plivo().ready()


async def hold_number(e164: E164, *, to: E164) -> bool:
    """Ring `to` for every call to `e164`. False when the number is not on our account or answers
    through something this could not put back; it is then left alone. Safe to repeat: a later
    call keeps what the first one recorded, and moves the number to the person named now."""
    plivo, name = _plivo(), hold_name(e164)
    async with writing_agent("plivo", name):
        try:
            current, owner = await plivo.number_record(e164)
        except EngineRejectedError as exc:
            if exc.object_absent:
                return False
            raise
        # A client's number lives in its own sub-account, whose numbers link only to its own
        # applications (D-1126), so the hold is made there.
        held = await plivo.application_named(name, subaccount=owner)
        if held is None:
            was = application_id(current)
            if current is not None and was is None:
                log.warning("carrier_hold_unknown_answering", extra={"carrier": "plivo"})
                return False
            app_id = await plivo.save_application(
                name,
                answer_url=forward_address(to, was=was or _NONE),
                app_id=None,
                subaccount=owner,
            )
        else:
            was = _was_of(held)
            if was is None:
                raise _lost_record()
            app_id = await plivo.save_application(
                name, answer_url=forward_address(to, was=was), app_id=str(held["app_id"])
            )
        await plivo.point_number(e164, app_id)
    log.info("carrier_number_held", extra={"carrier": "plivo"})
    return True


async def release_number(e164: E164) -> bool:
    """Give the number back the answering it had before `hold_number`. False when it was not
    held. A number somebody re-pointed during the hold keeps what they chose."""
    plivo, name = _plivo(), hold_name(e164)
    async with writing_agent("plivo", name):
        try:
            answering, owner = await plivo.number_record(e164)
        except EngineRejectedError as exc:
            if not exc.object_absent:
                raise
            answering, owner = None, None
        held = await plivo.application_named(name, subaccount=owner)
        if held is None:
            return False
        was = _was_of(held)
        if was is None:
            raise _lost_record()
        app_id = str(held["app_id"])
        current = application_id(answering)
        if current == app_id:
            await plivo.point_number(e164, None if was == _NONE else was)
        await plivo.delete_application(app_id)
    log.info("carrier_number_released", extra={"carrier": "plivo"})
    return True


__all__ = [
    "HOLD_PREFIX",
    "WAS_PARAM",
    "application_id",
    "forward_address",
    "hold_name",
    "hold_number",
    "ready",
    "release_number",
]
