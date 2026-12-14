"""The routes behind the phone swipe and the desktop ⋯ menu (D-869). `crm/swipe.py` says
which existing routes the other actions use and why.

Permissions follow the siblings: marking a call is `leads:write` (the call list's own edit,
the same holder as a lead's status); sending a message is `leads:dispatch`, the permission
that governs contacting someone, with an `Idempotency-Key` REQUIRED because a message
cannot be taken back. Every change is audited.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.compliance.audit import write_audit
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import db
from apps.api.core.rbac import permission_meta
from apps.api.crm import swipe
from apps.api.crm.lead_message import WHATSAPP_ROUTE, send_lead_whatsapp
from apps.api.reliability.service import (
    require_idempotency_key,
)

router = APIRouter(prefix="/v1", tags=["crm"])

Session = Annotated[AsyncSession, Depends(db)]
Writer = Annotated[Principal, Depends(requires("leads:write"))]
Dispatcher = Annotated[Principal, Depends(requires("leads:dispatch"))]
Reader = Annotated[Principal, Depends(requires("leads:read"))]


def _require_key(request: Request, what: str) -> str:
    return require_idempotency_key(
        request.headers.get("Idempotency-Key"),
        title=f"{what} needs an Idempotency-Key header",
        detail="A repeat of the same attempt is answered rather than done twice.",
    )


@router.put(
    "/calls/{call_id}/follow-up",
    response_model=swipe.CallFollowUpOut,
    openapi_extra=permission_meta("leads:write"),
    summary="Mark a call resolved or needs-you, or clear the mark (undo with expected_state)",
)
async def put_call_follow_up(
    call_id: UUID,
    payload: swipe.CallFollowUpIn,
    session: Session,
    principal: Writer,
    request: Request,
) -> swipe.CallFollowUpOut:
    out = await swipe.set_call_follow_up(
        session,
        call_id,
        state=payload.state,
        expected=("expected_state" in payload.model_fields_set, payload.expected_state),
        user_id=principal.client_user_id,
    )
    if out.changed:
        await write_audit(
            session,
            action="call.follow_up_marked",
            actor=principal,
            tenant_id=principal.tenant_id,
            object_type="call",
            object_id=str(call_id),
            ip=client_request_ip(request),
            summary={"state": out.state, "previous": out.previous_state},
        )
    return out


@router.get(
    "/leads/{lead_id}/whatsapp",
    response_model=swipe.WhatsAppOptionsOut,
    openapi_extra=permission_meta("leads:read"),
    summary="Can this lead be sent a WhatsApp follow-up now, and with which approved messages",
)
async def whatsapp_options(
    lead_id: UUID,
    session: Session,
    principal: Reader,
    agent_id: Annotated[
        UUID | None, Query(description="The agent the gate asks as; see `contact_agent`.")
    ] = None,
) -> swipe.WhatsAppOptionsOut:
    assert principal.tenant_id is not None
    return await swipe.whatsapp_options(
        session, tenant_id=principal.tenant_id, lead_id=lead_id, agent_id=agent_id
    )


@router.post(
    "/leads/{lead_id}/whatsapp",
    response_model=swipe.WhatsAppSendOut,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Send an approved WhatsApp message to this lead — consent-gated, idempotent",
)
async def send_whatsapp(
    lead_id: UUID,
    payload: swipe.WhatsAppSendIn,
    session: Session,
    principal: Dispatcher,
    request: Request,
) -> swipe.WhatsAppSendOut:
    """`crm/lead_message.send_lead_whatsapp`, which Pip's `lead_whatsapp_send` calls too."""
    return await send_lead_whatsapp(
        session,
        principal=principal,
        lead_id=lead_id,
        payload=payload,
        idempotency_key=_require_key(request, "Sending a WhatsApp message"),
        ip=client_request_ip(request),
    )


__all__ = ["WHATSAPP_ROUTE", "router"]
