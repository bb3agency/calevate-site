"""The daily check of our Plivo account: every client number answering through our application and
labelled with our reference, and no application on the account that nobody knows about.

    sweep_plivo_account   daily, IST

Rent leaks and numbers Plivo no longer lists are `workers/number_rental.reconcile_engine_numbers`'s
(our loop lists every Plivo number through `PlivoCarrier.numbers`); this job only looks at the
numbers we hold rows for on our loop (`pipecat:plivo:<digits>` handles). A Bolna number on our
Plivo account answers through Bolna's application and is left alone.

A NUMBER'S APPLICATION. One whose agent answers (`worker/voice_service.answering`, the same
account a call gets) must point at `calevate-calls`, or at its own hold application while the
healer forwards it (`engine/carrier_hold.py`). Anything else is pointed back through the attach
path, which also repairs the application's addresses, and alarmed: something moved it. A number
that answers nothing was detached on purpose (`answer_here(on=False)`) and may point nowhere; one
of those pointing at an application not ours is alarmed and left, since nothing here can tell
what it should ring.

APPLICATIONS. Ours are `calevate-calls` and `calevate-hold-<digits>`. A hold application its
number does not point at is deleted under the hold's lock (`plivo_hygiene.delete_stray_hold`). A
second `calevate-calls` no number uses is deleted, but only when the number list was whole:
deleting one a number still points at would leave that number ringing nothing. Every other
application is alarmed until an operator lists its id in `plivo_known_applications`, and never
deleted.

SUB-ACCOUNTS. Each client is to get its own Plivo sub-account, holding its numbers and
its own `calevate-calls`. Everything above is keyed by account: a number on a sub-account is right
on any `calevate-calls` of that sub-account, and is only reported otherwise, never re-pointed or
relabelled from here (the attach path and the label speak for our main account); a sub-account's
applications are never deleted. Any application named `calevate-calls` is ours, on any account.

Ids and counts in every log line and alarm; no phone number (hard rule 6).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any, Final, Literal
from uuid import UUID

from arq import Retry
from calevate_shared.backoff import ladder_delay_s
from sqlalchemy import text

from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, job_try
from apps.api.core.settings import get_settings
from apps.api.db.session import admin_session, tenant_session
from apps.api.engine.carrier_hold import HOLD_PREFIX, hold_name
from apps.api.engine.carriers import number_at, number_handle
from apps.api.engine.plivo_hygiene import (
    OUR_APPLICATION,
    AccountApplication,
    AccountNumber,
    account_applications,
    account_numbers,
    delete_application,
    delete_stray_hold,
    number_alias,
    our_application_id,
    plivo,
    set_alias,
)
from apps.api.worker.voice_service import answering

log = get_logger(__name__)

_RETRY_AFTER_S: Final = (60, 600)
_DIRECTORY: Final = "SELECT id FROM organizations WHERE deleted_at IS NULL ORDER BY id"
_OUR_PLIVO_NUMBERS: Final = (
    "SELECT id, e164, engine_number_ref FROM phone_numbers WHERE released_at IS NULL "
    "AND starts_with(engine_number_ref, :prefix) ORDER BY created_at, id"
)


@dataclass(frozen=True, slots=True)
class OurNumber:
    number_id: UUID
    tenant_id: UUID
    e164: str
    answers: bool


Routing = Literal["ok", "reattach", "foreign"]


async def _our_numbers() -> dict[str, OurNumber]:
    """Our loop's live Plivo numbers by digits, each read under its tenant's policy."""
    async with admin_session() as directory:
        tenants = [UUID(str(t)) for t in (await directory.execute(text(_DIRECTORY))).scalars()]
    prefix = number_handle("plivo", "")
    ours: dict[str, OurNumber] = {}
    for tenant_id in tenants:
        async with tenant_session(tenant_id) as session:
            rows = (await session.execute(text(_OUR_PLIVO_NUMBERS), {"prefix": prefix})).all()
            for number_id, e164, handle in rows:
                held = number_at(str(handle))
                if held is None:
                    continue
                found = await answering(session, UUID(str(number_id)))
                ours[held[1]] = OurNumber(
                    number_id=UUID(str(number_id)),
                    tenant_id=tenant_id,
                    e164=str(e164),
                    answers=found.refusal is None and found.ref is not None,
                )
    return ours


def routing(
    number: AccountNumber,
    mine: OurNumber,
    *,
    ours: str | None,
    holds: dict[str, AccountApplication],
    sub_calls: dict[str, set[str]],
) -> Routing:
    """What to do about where one of our numbers points. A number on a sub-account is
    right on any `calevate-calls` of that sub-account and is never re-pointed from here: the attach
    path speaks for our main account only."""
    app_id = number.application_id
    if number.subaccount is not None:
        if app_id is not None and app_id in sub_calls.get(number.subaccount, set()):
            return "ok"
        return "foreign" if mine.answers or number.application is not None else "ok"
    if app_id is not None and app_id == ours:
        return "ok"
    held = holds.get(app_id or "")
    if held is not None and held.name == hold_name(mine.e164):
        return "ok"
    if mine.answers:
        return "reattach"
    return "ok" if number.application is None else "foreign"


def _known_applications() -> frozenset[str]:
    return frozenset(i for i in get_settings().plivo_known_applications.split(",") if i)


async def sweep_plivo_account(ctx: dict[str, Any]) -> str:
    line = plivo()
    if not line.ready():
        log.info("plivo_account_sweep_skipped", extra={"reason": "no_keys"})
        return "skipped"
    numbers, whole = await account_numbers()
    applications = await account_applications()
    ours = await our_application_id()
    mine = await _our_numbers()
    holds = {
        a.app_id: a for a in applications if a.name.startswith(HOLD_PREFIX) and a.subaccount is None
    }
    sub_calls: dict[str, set[str]] = {}
    for a in applications:
        if a.name == OUR_APPLICATION and a.subaccount is not None:
            sub_calls.setdefault(a.subaccount, set()).add(a.app_id)
    tally: Counter[str] = Counter()
    failed = 0
    for number in numbers:
        held = mine.get(number.digits)
        if held is None:
            continue
        try:
            alias = number_alias(held.number_id)
            if number.alias != alias and number.subaccount is None:
                await set_alias(number.digits, alias)
                tally["labelled"] += 1
            match routing(number, held, ours=ours, holds=holds, sub_calls=sub_calls):
                case "reattach":
                    await line.answer_here(held.e164, number.digits, on=True)
                    tally["reattached"] += 1
                case "foreign":
                    tally["foreign"] += 1
                case "ok":
                    pass
        except ProblemError as exc:
            failed += 1
            log.error(
                "plivo_number_hygiene_failed",
                extra={"number_id": str(held.number_id), "code": exc.code},
            )
    used = {n.application_id for n in numbers if n.application_id}
    known = _known_applications()
    unknown = sorted(
        a.app_id
        for a in applications
        if a.name != OUR_APPLICATION
        and not a.name.startswith(HOLD_PREFIX)
        and a.app_id not in known
    )
    for application in applications:
        if application.app_id in used or application.subaccount is not None:
            # A sub-account's applications are its own: ours by name, never tidied here.
            continue
        try:
            if application.name.startswith(HOLD_PREFIX):
                tally["stray_holds_deleted"] += int(await delete_stray_hold(application))
            elif application.name == OUR_APPLICATION and application.app_id != ours and whole:
                await delete_application(application.app_id)
                tally["duplicates_deleted"] += 1
        except ProblemError as exc:
            failed += 1
            log.error(
                "plivo_application_hygiene_failed",
                extra={"app_id": application.app_id, "code": exc.code},
            )
    _alarm(tally, unknown)
    summary = {
        "numbers": len(numbers),
        "ours": len(mine),
        "applications": len(applications),
        "unknown_applications": len(unknown),
        "whole": whole,
        "failed": failed,
        **dict(sorted(tally.items())),
    }
    log.info("plivo_account_swept", extra=summary)
    if failed:
        attempt = job_try(ctx)
        if attempt < WORKER_MAX_TRIES:
            raise Retry(defer=ladder_delay_s(_RETRY_AFTER_S, attempt))
        alert(
            "WORKER_TERMINAL",
            "plivo_account_sweep_incomplete",
            detail=(
                f"{failed} number(s) or application(s) on our phone carrier account could not "
                f"be put right after {attempt} attempt(s). The error log lines "
                "plivo_number_hygiene_failed and plivo_application_hygiene_failed name them; "
                "tomorrow's check tries again."
            ),
            count=str(failed),
        )
    return str(summary)


def _alarm(tally: Counter[str], unknown: list[str]) -> None:
    if tally["reattached"]:
        alert(
            "CORE_LOGIC",
            "plivo_number_reattached",
            detail=(
                f"{tally['reattached']} client number(s) whose agent answers were not pointed "
                "at our calls application on the phone carrier account, so their callers were "
                "not reaching us. They have been pointed back. Something moved them: check "
                "the carrier console's recent changes."
            ),
            count=str(tally["reattached"]),
        )
    if tally["foreign"]:
        alert(
            "CORE_LOGIC",
            "plivo_number_foreign_application",
            detail=(
                f"{tally['foreign']} client number(s) point at an application on the phone "
                "carrier account that is not our calls application for their account, so their "
                "calls go somewhere we do not control. Point each at our calls application of "
                "the account it is on if it should answer, else at nothing."
            ),
            count=str(tally["foreign"]),
        )
    if unknown:
        alert(
            "CORE_LOGIC",
            "plivo_application_unknown",
            detail=(
                f"{len(unknown)} application(s) on our phone carrier account were not made by "
                "us and are not on the accepted list. Find out what each is for, delete it in "
                "the carrier console or add its id to plivo_known_applications."
            ),
            count=str(len(unknown)),
            app_ids=",".join(unknown)[:500],
        )


__all__ = ["OurNumber", "routing", "sweep_plivo_account"]
