"""Recordings held at Plivo, and deleting one (WP5).

    GET    /v1/ops/carrier-recordings        every recording Plivo added in the last 29 days
    GET    /v1/ops/carrier-recordings/{id}   one, to look at before it is deleted (audited)
    DELETE /v1/ops/carrier-recordings/{id}   delete it at Plivo for good; step-up
                                             `delete_carrier_recording:<id>`, audited

We never ask Plivo to record, so `plivo_recordings_found` raises when the daily sweep finds
one. Deletion is irreversible, so it is never automatic: an operator looks at the recording
here and deletes it. Nothing here returns a recording's link or its phone numbers.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.compliance.audit import audited_vendor_act, write_audit
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import global_db
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import permission_meta
from apps.api.core.stepup import StepUpGate
from apps.api.engine.carriers import carrier
from apps.api.engine.plivo_reads import (
    CarrierRecording,
    delete_recording,
    get_recording,
    list_recordings,
)

router = APIRouter(prefix="/v1/ops/carrier-recordings", tags=["ops"])

GlobalSession = Annotated[AsyncSession, Depends(global_db, scope="function")]
Operator = Annotated[Principal, Depends(requires("ops:manage", realm="admin"))]
RecordingId = Annotated[str, Path(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9-]+$")]


def delete_confirmation(recording_id: str) -> str:
    """The step-up string, bound to one recording."""
    return f"delete_carrier_recording:{recording_id}"


class CarrierRecordingOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recording_id: str
    #: Plivo's id for the call it recorded, to find in our calls and in Plivo's console.
    call_id: str | None
    added_at: str | None
    duration_s: int | None
    file_format: str | None
    #: `normal` for a call, `conference` for a conference.
    kind: str | None


class CarrierRecordingsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: False when no Plivo keys are saved, so nothing could be listed.
    connected: bool
    recordings: list[CarrierRecordingOut]
    #: Plivo's own count for the window, which may exceed the rows listed.
    total: int
    as_of: str


def _out(row: CarrierRecording) -> CarrierRecordingOut:
    return CarrierRecordingOut(
        recording_id=row.recording_id,
        call_id=row.call_id,
        added_at=row.added_at.isoformat() if row.added_at else None,
        duration_s=row.duration_s,
        file_format=row.file_format,
        kind=row.kind,
    )


def _not_found() -> ProblemError:
    return ProblemError(
        kind="not_found",
        code="carrier_recording_not_found",
        title="No such recording",
        detail="The phone company holds no recording with this id.",
        remediation="Reload the list: it may already have been deleted.",
    )


def _require_plivo() -> None:
    if not carrier("plivo").ready():
        raise ProblemError(
            kind="dependency",
            code="carrier_not_configured",
            title="The phone line is not connected",
            detail="Our phone carrier's account keys are not saved, so its recordings cannot "
            "be read.",
            remediation="Save the phone carrier's account keys, then try again.",
        )


@router.get(
    "",
    response_model=CarrierRecordingsOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Recordings Plivo holds from the last 29 days (no links, no numbers)",
)
async def list_carrier_recordings(_: Operator) -> CarrierRecordingsOut:
    now = datetime.now(UTC)
    if not carrier("plivo").ready():
        return CarrierRecordingsOut(connected=False, recordings=[], total=0, as_of=now.isoformat())
    listed = await list_recordings(now=now)
    return CarrierRecordingsOut(
        connected=True,
        recordings=[_out(row) for row in listed.recordings],
        total=listed.total,
        as_of=now.isoformat(),
    )


@router.get(
    "/{recording_id}",
    response_model=CarrierRecordingOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="One recording Plivo holds, to look at before deleting it (audited)",
)
async def read_carrier_recording(
    recording_id: RecordingId, session: GlobalSession, request: Request, principal: Operator
) -> CarrierRecordingOut:
    _require_plivo()
    found = await get_recording(recording_id)
    if found is None:
        raise _not_found()
    # A recording of a client's call, opened one at a time: the ledger names it the way the
    # delete does, rather than coalescing it into a per-tenant read row.
    await write_audit(
        session,
        action="platform.carrier_recording_read",
        actor=principal,
        object_type="carrier_recording",
        object_id=found.recording_id,
        ip=client_request_ip(request),
        summary={"carrier": "plivo", "call_id": found.call_id, "kind": found.kind},
    )
    return _out(found)


@router.delete(
    "/{recording_id}",
    response_model=CarrierRecordingOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Delete one recording at Plivo for good (step-up confirmed, audited)",
    description=(
        "Irreversible. Requires `X-Confirm-Action: delete_carrier_recording:<id>`. The request "
        "is on the audit log before Plivo is asked and the deletion once Plivo has answered, so "
        "a failed delete reads as a request with no deletion."
    ),
)
async def delete_carrier_recording(
    recording_id: RecordingId,
    request: Request,
    principal: Operator,
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> CarrierRecordingOut:
    step_up.require(x_confirm_action, delete_confirmation(recording_id))
    _require_plivo()
    found = await get_recording(recording_id)
    if found is None:
        raise _not_found()

    async def delete() -> None:
        if not await delete_recording(found.recording_id, subaccount=found.subaccount):
            raise _not_found()

    await audited_vendor_act(
        delete,
        action="platform.carrier_recording_deleted",
        actor=principal,
        object_type="carrier_recording",
        object_id=found.recording_id,
        ip=client_request_ip(request),
        summary={"carrier": "plivo", "call_id": found.call_id, "kind": found.kind},
    )
    return _out(found)


__all__ = ["delete_confirmation", "router"]
