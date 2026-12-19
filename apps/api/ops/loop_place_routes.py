"""Where our call loop runs, and moving it in one action (D-1140).

    GET  /v1/ops/loop-place               where new calls go now, what is saved for each of its two
                                          places, what each costs, and how our own server stands
    POST /v1/ops/loop-place/check         ask one place everything a call would need of it (audited)
    POST /v1/ops/loop-place               move new calls to the other place (step-up, audited)

A move is three settings that mean one thing: where the loop runs, its address, and the address kept
for the place it leaves. They change in one transaction, after the same check a person can press
beforehand, or not at all. Calls in progress stay where they are: an address is written when a call
is answered, and nothing looks it up again.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any, Final

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.config import Settings
from whyb_shared.loop_places import (
    LoopPlace,
    address_of,
    cloud_stands_in,
    pipecat_cloud_reachable,
)

from apps.api.billing.engine_minutes import client_rungs
from apps.api.billing.loop_hosting import COMPARED_AT, LoopHosting, loop_hosting
from apps.api.billing.rates import ROUNDING, VOICE_TIER_LABELS
from apps.api.compliance.audit import write_audit
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import global_db
from apps.api.core.errors import ProblemError
from apps.api.core.platform_config import committed_value
from apps.api.core.rbac import permission_meta
from apps.api.core.settings import get_settings
from apps.api.core.stepup import StepUpGate
from apps.api.engine.loop_check import CheckStep, Step, check_place
from apps.api.ops.config_service import audit_config_write, current_revision, propagate, set_value
from apps.api.ops.engine_switch_routes import operator_id
from apps.api.reliability.loop_reading import ANSWER_READING_S, kept_reading, place_for
from apps.api.reliability.voice_server import ServerReport, kept_report

router = APIRouter(prefix="/v1/ops/loop-place", tags=["ops"])

GlobalSession = Annotated[AsyncSession, Depends(global_db, scope="function")]
Operator = Annotated[Principal, Depends(requires("platform:config", realm="admin"))]

_PAISA: Final = Decimal("0.01")
_PLACES: Final[tuple[LoopPlace, ...]] = ("own_server", "pipecat_cloud")


def move_confirmation(to: LoopPlace) -> str:
    """Names the place, so a captured header cannot move calls anywhere else."""
    return f"move_call_loop:{to}"


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class LoopPlaceOut(_Out):
    place: LoopPlace
    in_use: bool
    #: Where calls would reach it; null while not saved.
    address: str | None
    #: Everything a call needs to reach it is saved.
    set_up: bool


class HostingAtOut(_Out):
    """What hosting a minute comes to in each place, at so many minutes a month."""

    minutes: int
    server_inr_per_min: str | None
    #: With one copy kept ready.
    cloud_inr_per_min: str | None


class LoopHostingOut(_Out):
    #: The first row is this month's: agents' minutes on calls, over every client.
    at: list[HostingAtOut]
    #: The figures in force, null while not recorded.
    server_inr_month: str | None
    cloud_inr_per_min: str | None
    cloud_ready_inr_month: str | None
    #: From these minutes a month our own server is the cheaper; 0 when it always is.
    breakeven_minutes: int | None
    #: "Clear" and "Studio" where the recorded minute still holds hosting: recorded again without
    #: it, Pipecat Cloud's minute is added only to the calls that ran there.
    prices_with_hosting: list[str]


class VoiceServerOut(_Out):
    """What our own server last said of itself."""

    disk_percent: int
    steal_percent: int
    memory_free_mb: int
    cpus: int
    certificate_until: datetime | None
    version: str
    told_at: datetime


class LoopPlacesOut(_Out):
    runs_on: LoopPlace
    #: Where the next call goes: not `runs_on` while Pipecat Cloud stands in.
    next_call: LoopPlace
    #: Pipecat Cloud would take calls if our own server did not.
    stand_in_ready: bool
    places: list[LoopPlaceOut]
    hosting: LoopHostingOut
    server: VoiceServerOut | None


class LoopCheckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    place: LoopPlace


class LoopCheckStepOut(_Out):
    step: Step
    ok: bool
    said: str


class LoopCheckOut(_Out):
    place: LoopPlace
    ok: bool
    #: Only the version failed, so a move may be made despite it.
    only_version: bool
    steps: list[LoopCheckStepOut]


class LoopMoveIn(LoopCheckIn):
    reason: str = Field(min_length=3, max_length=500)
    #: Move though the loop there is another version. Each side ignores what it does not know of the
    #: other, so calls run; nothing else that fails can be passed over.
    despite_version: bool = False


def _money(value: Decimal | None) -> str | None:
    """To the paisa: these are compared by eye and metered by nobody."""
    return None if value is None else format(value.quantize(_PAISA, rounding=ROUNDING), "f")


def _set_up(cfg: Settings, place: LoopPlace) -> bool:
    if place == "pipecat_cloud":
        return pipecat_cloud_reachable(cfg)
    return address_of(cfg, place) is not None


def _hosting_out(held: LoopHosting) -> LoopHostingOut:
    rungs = client_rungs("pipecat") or {}
    compared = [held.at(minutes) for minutes in (held.minutes, *COMPARED_AT)]
    return LoopHostingOut(
        at=[
            HostingAtOut(
                minutes=int(row.minutes),
                server_inr_per_min=_money(row.server_inr_per_min),
                cloud_inr_per_min=_money(row.cloud_inr_per_min),
            )
            for row in compared
        ],
        server_inr_month=_money(held.server_inr_month),
        cloud_inr_per_min=_money(held.cloud_inr_per_min),
        cloud_ready_inr_month=_money(held.cloud_ready_inr_month),
        breakeven_minutes=None if held.breakeven_minutes is None else int(held.breakeven_minutes),
        prices_with_hosting=[VOICE_TIER_LABELS[rungs[key]] for key in held.prices_with_hosting],
    )


def _server_out(report: ServerReport | None) -> VoiceServerOut | None:
    if report is None:
        return None
    return VoiceServerOut(
        disk_percent=report.disk_percent,
        steal_percent=report.steal_percent,
        memory_free_mb=report.memory_free_mb,
        cpus=report.cpus,
        certificate_until=report.certificate_until,
        version=report.version,
        told_at=datetime.fromtimestamp(report.told_at, UTC),
    )


@router.get(
    "",
    response_model=LoopPlacesOut,
    openapi_extra=permission_meta("platform:config"),
    summary="Where our call loop runs, its other place, and what each costs",
)
async def loop_places(session: GlobalSession, _: Operator) -> LoopPlacesOut:
    cfg = get_settings()
    reading = await kept_reading()
    young = reading if reading is not None and reading.younger_than(ANSWER_READING_S) else None
    return LoopPlacesOut(
        runs_on=cfg.voice_worker_runs_on,
        next_call=place_for(cfg, young),
        stand_in_ready=cloud_stands_in(cfg),
        places=[
            LoopPlaceOut(
                place=place,
                in_use=place == cfg.voice_worker_runs_on,
                address=address_of(cfg, place),
                set_up=_set_up(cfg, place),
            )
            for place in _PLACES
        ],
        hosting=_hosting_out(await loop_hosting(session, at=datetime.now(UTC))),
        server=_server_out(await kept_report()),
    )


def _check_out(place: LoopPlace, steps: list[CheckStep]) -> LoopCheckOut:
    failed = [step.step for step in steps if not step.ok]
    return LoopCheckOut(
        place=place,
        ok=not failed,
        only_version=failed == ["version"],
        steps=[LoopCheckStepOut.model_validate(step) for step in steps],
    )


async def _checked(payload: LoopCheckIn, _: Operator) -> LoopCheckOut:
    """Asked before the route holds a database session: Pipecat Cloud may take a minute."""
    return _check_out(payload.place, await check_place(get_settings(), payload.place))


Checked = Annotated[LoopCheckOut, Depends(_checked)]


@router.post(
    "/check",
    response_model=LoopCheckOut,
    openapi_extra=permission_meta("platform:config"),
    summary="Would a call sent to this place be taken? (audited)",
    description=(
        "Opens the address a call would get, signed as the phone company signs it, with a call "
        "nobody is on. Rings nobody and changes nothing. On Pipecat Cloud it starts one instance, "
        "which takes ten seconds or more and is billed as a minute."
    ),
)
async def check_loop_place(
    payload: LoopCheckIn,
    found: Checked,
    session: GlobalSession,
    request: Request,
    principal: Operator,
) -> LoopCheckOut:
    await _audit(session, request, principal, "platform.loop_place_checked", found)
    return found


async def _audit(
    session: AsyncSession, request: Request, principal: Principal, action: str, found: LoopCheckOut
) -> None:
    failed = [step.step for step in found.steps if not step.ok]
    await write_audit(
        session,
        action=action,
        actor=principal,
        object_type="call_loop",
        object_id=found.place,
        ip=client_request_ip(request),
        summary={"place": found.place, "failed": failed},
    )


def _may_move(step_up: StepUpGate, payload: LoopMoveIn, confirm: str | None) -> Settings:
    step_up.require(confirm, move_confirmation(payload.place))
    cfg = get_settings()
    if cfg.voice_worker_runs_on == payload.place:
        raise ProblemError.conflict(
            "loop_already_there",
            "New calls already go there.",
            remediation="Nothing to do.",
        )
    return cfg


async def _ready_to_move(
    payload: LoopMoveIn,
    _: Operator,
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> LoopCheckOut:
    """Confirmed first, then checked, both before the route holds a session."""
    cfg = _may_move(step_up, payload, x_confirm_action)
    found = _check_out(payload.place, await check_place(cfg, payload.place))
    if found.ok or (found.only_version and payload.despite_version):
        return found
    failed = next(step for step in found.steps if not step.ok)
    raise ProblemError.business_rule(
        "loop_place_not_ready",
        failed.said,
        remediation="Put that right, press Check, then move the calls. Nothing was changed.",
    )


#: The settings a move writes, and what it decided from.
_MOVED: Final = ("voice_worker_stream_url", "voice_worker_standby_url", "voice_worker_runs_on")


async def _still_as_checked(session: AsyncSession, cfg: Settings) -> None:
    """One move at a time, and only from the settings the check was made on: it may have taken a
    minute, and another operator's change in it would be undone here."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended('platform:call_loop_move', 0))")
    )
    for key in _MOVED:
        if await committed_value(session, key) != getattr(cfg, key):
            raise ProblemError.conflict(
                "loop_place_changed",
                "Where the call loop runs was changed while this was being checked.",
                remediation="Read the page again, then move the calls if it is still wanted.",
            )


@router.post(
    "",
    response_model=LoopPlacesOut,
    openapi_extra=permission_meta("platform:config"),
    summary="Send new calls to the loop's other place (step-up confirmed, audited)",
    description=(
        "Checks the place first and refuses if a call would not be taken there. Changes where the "
        "loop runs, its address and the address kept for the place it leaves, together. Calls in "
        "progress finish where they are. Requires `X-Confirm-Action: move_call_loop:<place>`."
    ),
)
async def move_loop(
    payload: LoopMoveIn,
    found: Annotated[LoopCheckOut, Depends(_ready_to_move)],
    session: GlobalSession,
    request: Request,
    principal: Operator,
    tasks: BackgroundTasks,
) -> LoopPlacesOut:
    cfg = get_settings()
    await _still_as_checked(session, cfg)
    # `address_of` is what was just checked; what is left behind is kept for the way back.
    kept = (address_of(cfg, payload.place), cfg.voice_worker_stream_url, payload.place)
    changes: dict[str, Any] = dict(zip(_MOVED, kept, strict=True))
    for key, value in changes.items():
        result = await set_value(
            session,
            key=key,
            value=value,
            note=payload.reason,
            actor_id=operator_id(principal),
            expected_revision=await current_revision(session, key),
        )
        if result.recorded:
            await audit_config_write(
                session,
                result,
                actor=principal,
                ip=client_request_ip(request),
                action="platform.config_set",
                reason=payload.reason,
            )
    await _audit(session, request, principal, "platform.call_loop_moved", found)
    tasks.add_task(propagate)
    moved = cfg.model_copy(update=changes)
    return LoopPlacesOut(
        runs_on=payload.place,
        next_call=payload.place,
        stand_in_ready=cloud_stands_in(moved),
        places=[
            LoopPlaceOut(
                place=place,
                in_use=place == payload.place,
                address=address_of(moved, place),
                set_up=_set_up(moved, place),
            )
            for place in _PLACES
        ],
        hosting=_hosting_out(await loop_hosting(session, at=datetime.now(UTC))),
        server=_server_out(await kept_report()),
    )


__all__ = ["move_confirmation", "router"]
