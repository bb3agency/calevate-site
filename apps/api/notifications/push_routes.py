"""`/v1/notifications/push` — this person's phones and browsers for phone alerts (D-1054).

Reading is `leads:read`, like the bell whose items the alerts are; every change is `leads:write`,
the mutating permission every client role that works the queue holds (D-22). A device is always
the signed-in person's own: an operator viewing the account has none and cannot add one.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Final
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.compliance.audit import write_audit
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import db
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import permission_meta
from apps.api.core.settings import get_settings
from apps.api.notifications import push
from apps.api.notifications.push import (
    PushDeviceIn,
    PushDeviceOut,
    PushPauseIn,
    PushStatusOut,
    PushTestOut,
)
from apps.api.reliability.service import enqueue_outbox_once

#: The worker job that delivers phone alerts (`apps/workers/push_alerts.send_push`).
SEND_PUSH_JOB: Final = "send_push"
PUSH_DEVICE_ADDED_AUDIT: Final = "notification.push_device_added"
PUSH_DEVICE_REMOVED_AUDIT: Final = "notification.push_device_removed"
#: One test per device per this many seconds; a second press is answered `queued: false`.
TEST_EVERY_SECONDS: Final = 60

router = APIRouter(prefix="/v1/notifications/push", tags=["notifications"])

Session = Annotated[AsyncSession, Depends(db)]
Reader = Annotated[Principal, Depends(requires("leads:read", realm="client"))]
Worker = Annotated[Principal, Depends(requires("leads:write", realm="client"))]


def _person(principal: Principal) -> UUID:
    person = principal.client_user_id
    if person is None:
        raise ProblemError.forbidden("Phone alerts belong to a person signed in to this account.")
    return person


@router.get(
    "",
    response_model=PushStatusOut,
    openapi_extra=permission_meta("leads:read"),
    summary="Whether phone alerts can be turned on, the key a browser needs, and my devices",
)
async def get_push(session: Session, principal: Reader) -> PushStatusOut:
    return await push.status(session, user_id=principal.client_user_id, settings=get_settings())


@router.put(
    "/devices",
    response_model=PushDeviceOut,
    openapi_extra=permission_meta("leads:write"),
    summary="Turn phone alerts on for this browser, or refresh its keys",
    description=(
        "Takes the browser's PushSubscription. Refused with `push_unavailable` while phone "
        "alerts are not set up, and `push_endpoint_refused` for an address that is not a known "
        "push service."
    ),
)
async def put_device(
    payload: PushDeviceIn, session: Session, request: Request, principal: Worker
) -> PushDeviceOut:
    assert principal.tenant_id is not None
    person = _person(principal)
    if push.vapid_from(get_settings()) is None:
        raise push.unavailable()
    device = await push.save_device(
        session, tenant_id=principal.tenant_id, user_id=person, payload=payload
    )
    await write_audit(
        session,
        action=PUSH_DEVICE_ADDED_AUDIT,
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="push_subscription",
        object_id=str(device.id),
        ip=client_request_ip(request),
        summary={"label": payload.label or "unnamed"},
    )
    return device


@router.patch(
    "/devices/{device_id}",
    response_model=PushDeviceOut,
    openapi_extra=permission_meta("leads:write"),
    summary="Pause one of my devices for an hour or the rest of today (IST), or resume it",
)
async def pause_device(
    device_id: UUID, payload: PushPauseIn, session: Session, principal: Worker
) -> PushDeviceOut:
    return await push.pause_device(
        session, user_id=_person(principal), device_id=device_id, pause=payload.pause
    )


@router.delete(
    "/devices/{device_id}",
    status_code=204,
    response_class=Response,
    openapi_extra=permission_meta("leads:write"),
    summary="Stop phone alerts on one of my devices",
)
async def delete_device(
    device_id: UUID, session: Session, request: Request, principal: Worker
) -> Response:
    assert principal.tenant_id is not None
    await push.remove_device(session, user_id=_person(principal), device_id=device_id)
    await write_audit(
        session,
        action=PUSH_DEVICE_REMOVED_AUDIT,
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="push_subscription",
        object_id=str(device_id),
        ip=client_request_ip(request),
        summary={},
    )
    return Response(status_code=204)


@router.post(
    "/devices/{device_id}/test",
    response_model=PushTestOut,
    openapi_extra=permission_meta("leads:write"),
    summary="Send a test alert to one of my devices, marked as a test",
)
async def test_device(device_id: UUID, session: Session, principal: Worker) -> PushTestOut:
    assert principal.tenant_id is not None
    person = _person(principal)
    if push.vapid_from(get_settings()) is None:
        raise push.unavailable()
    await push.own_device(session, user_id=person, device_id=device_id)
    bucket = int(datetime.now(UTC).timestamp() // TEST_EVERY_SECONDS)
    queued = await enqueue_outbox_once(
        session,
        job=SEND_PUSH_JOB,
        payload={"tenant_id": str(principal.tenant_id), "test_device_id": str(device_id)},
        dedupe_key=f"push-test:{device_id}:{bucket}",
    )
    return PushTestOut(queued=queued is not None)


__all__ = ["PUSH_DEVICE_ADDED_AUDIT", "PUSH_DEVICE_REMOVED_AUDIT", "SEND_PUSH_JOB", "router"]
