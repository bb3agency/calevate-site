"""Complaints a phone company forwarded about calls from a client's number (TRAI's UCC process).

    GET  /v1/admin/call-complaints                     every client's complaints, proof owed first
    GET  /v1/admin/call-complaints/{id}                one, with the consent we recorded
    POST /v1/admin/call-complaints/{id}/proof          upload the proof to the carrier (step-up)
    POST /v1/admin/call-complaints/callback-address    the address for the carrier's dashboard
    GET  /v1/call-complaints                           the business's own complaints

The proof is a document a person makes from what the business holds (its logo, the date the
complainant agreed, their number); the detail route shows the consent statements we recorded for
that number at that business so they can, and nothing here writes one.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Header, Query, Request, UploadFile
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.compliance import carrier_complaints as complaints
from apps.api.compliance.audit import write_audit
from apps.api.core.auth import client_request_ip, record_admin_tenant_read, requires
from apps.api.core.context import Principal
from apps.api.core.deps import admin_db, db, global_db
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import permission_meta
from apps.api.core.schemas import Instant, Strict
from apps.api.core.settings import get_settings
from apps.api.core.stepup import StepUpGate
from apps.api.db.session import tenant_session
from apps.api.engine.carrier_complaints import PROOF_MAX_BYTES
from apps.api.reliability.call_claims import callback_address

admin_router = APIRouter(prefix="/v1/admin/call-complaints", tags=["admin"])
router = APIRouter(prefix="/v1/call-complaints", tags=["compliance"])

AdminSession = Annotated[AsyncSession, Depends(admin_db)]
GlobalSession = Annotated[AsyncSession, Depends(global_db)]
Session = Annotated[AsyncSession, Depends(db)]
Operator = Annotated[Principal, Depends(requires("admin:tenants", realm="admin"))]
#: As the set-up page's `answer-address`, which shows the same key.
Configurer = Annotated[Principal, Depends(requires("platform:config", realm="admin"))]
Reader = Annotated[Principal, Depends(requires("leads:read"))]

CALLBACK_EVENT = "ucc"


def complaint_proof_confirmation(complaint_id: UUID) -> str:
    return f"complaint_proof:{complaint_id}"


COMPLAINT_ADDRESS_CONFIRMATION = "show_complaint_address"


class ComplaintOut(Strict):
    id: UUID
    status: str
    #: The business's number that made the call, and the complainant's.
    from_number: str
    to_number: str
    call_id: UUID | None
    call_date: date | None
    registered_at: Instant
    proof_due_at: Instant
    proof_sent_at: Instant | None


class AdminComplaintOut(ComplaintOut):
    tenant_id: UUID
    tenant_name: str | None
    tenant_slug: str | None
    reference_id: str
    category: str | None
    rejection_reason: str | None


class ConsentEvidenceOut(Strict):
    purpose: str
    status: str
    source: str | None
    captured_at: Instant
    expires_at: Instant | None
    call_id: UUID | None
    #: A grant inside the six months before the complaint, the safer proof (`OPT_IN_VALID_DAYS`).
    in_window: bool


class AdminComplaintDetailOut(Strict):
    complaint: AdminComplaintOut
    consent: list[ConsentEvidenceOut]


class ComplaintAddressOut(Strict):
    address: str


def _out(view: complaints.ComplaintView) -> ComplaintOut:
    return ComplaintOut(
        id=view.id,
        status=view.status,
        from_number=view.from_e164,
        to_number=view.to_e164,
        call_id=view.call_id,
        call_date=view.call_date,
        registered_at=view.registered_at,
        proof_due_at=view.proof_due_at,
        proof_sent_at=view.proof_sent_at,
    )


def _admin_out(
    view: complaints.ComplaintView, names: dict[UUID, tuple[str, str]]
) -> AdminComplaintOut:
    name, slug = names.get(view.tenant_id, (None, None))
    return AdminComplaintOut(
        **_out(view).model_dump(),
        tenant_id=view.tenant_id,
        tenant_name=name,
        tenant_slug=slug,
        reference_id=view.reference_id,
        category=view.category,
        rejection_reason=view.rejection_reason,
    )


async def _names(directory: AsyncSession, ids: set[UUID]) -> dict[UUID, tuple[str, str]]:
    rows = await directory.execute(
        text("SELECT id, name, slug FROM organizations WHERE id = ANY(:ids)"), {"ids": list(ids)}
    )
    return {UUID(str(r[0])): (str(r[1]), str(r[2])) for r in rows}


@admin_router.get(
    "",
    response_model=list[AdminComplaintOut],
    openapi_extra=permission_meta("admin:tenants"),
    summary="Every client's call complaints, proof owed first",
)
async def list_complaints(
    directory: AdminSession,
    principal: Operator,
    limit: Annotated[int, Query(ge=1, le=complaints.MAX_LIST)] = complaints.MAX_LIST,
) -> list[AdminComplaintOut]:
    del principal
    found = await complaints.every_complaint(limit=limit)
    names = await _names(directory, {c.tenant_id for c in found})
    return [_admin_out(c, names) for c in found]


async def _owned(complaint_id: UUID) -> UUID:
    tenant_id = await complaints.complaint_owner(complaint_id)
    if tenant_id is None:
        raise ProblemError.not_found("Complaint")
    return tenant_id


@admin_router.get(
    "/{complaint_id}",
    response_model=AdminComplaintDetailOut,
    openapi_extra=permission_meta("admin:tenants"),
    summary="One call complaint, with the consent recorded for that number at that business",
)
async def complaint_detail(
    complaint_id: UUID, directory: AdminSession, request: Request, principal: Operator
) -> AdminComplaintDetailOut:
    tenant_id = await _owned(complaint_id)
    names = await _names(directory, {tenant_id})
    async with tenant_session(tenant_id) as scoped:
        view = await complaints.one_complaint(scoped, complaint_id)
        evidence = await complaints.consent_evidence(scoped, view)
        await record_admin_tenant_read(
            scoped, request=request, principal=principal, tenant_id=tenant_id
        )
    return AdminComplaintDetailOut(
        complaint=_admin_out(view, names),
        consent=[
            ConsentEvidenceOut(
                purpose=e.purpose,
                status=e.status,
                source=e.source,
                captured_at=e.captured_at,
                expires_at=e.expires_at,
                call_id=e.call_id,
                in_window=e.in_window,
            )
            for e in evidence
        ],
    )


@admin_router.post(
    "/{complaint_id}/proof",
    response_model=AdminComplaintOut,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Send the proof of the complainant's opt-in to the phone company (step-up, audited)",
    description=(
        "One PDF, PNG or JPEG of at most 10 MB showing the business's logo, the date the person "
        "agreed (within six months before the complaint) and their number. Requires "
        "`X-Confirm-Action: complaint_proof:<id>`."
    ),
)
async def send_complaint_proof(
    complaint_id: UUID,
    directory: AdminSession,
    request: Request,
    principal: Operator,
    step_up: StepUpGate,
    file: Annotated[UploadFile, File()],
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> AdminComplaintOut:
    step_up.require(x_confirm_action, complaint_proof_confirmation(complaint_id))
    # One byte past the limit is enough to know the file is too big without holding all of it.
    content = await file.read(PROOF_MAX_BYTES + 1)
    kind = complaints.check_proof_file(content, file.content_type)
    tenant_id = await _owned(complaint_id)
    names = await _names(directory, {tenant_id})
    async with tenant_session(tenant_id) as scoped:
        view = await complaints.one_complaint(scoped, complaint_id)
    await complaints.send_proof(
        view, file_name=(file.filename or "proof")[:120], content=content, content_type=kind
    )
    async with tenant_session(tenant_id) as scoped:
        sent = await complaints.note_proof_sent(scoped, complaint_id, sent_by=principal.user_id)
        await write_audit(
            scoped,
            action="compliance.complaint_proof_sent",
            actor=principal,
            tenant_id=tenant_id,
            object_type="carrier_complaint",
            object_id=str(complaint_id),
            ip=client_request_ip(request),
            summary={"reference_id": view.reference_id, "type": kind, "bytes": str(len(content))},
        )
    return _admin_out(sent, names)


@admin_router.post(
    "/callback-address",
    response_model=ComplaintAddressOut,
    openapi_extra=permission_meta("platform:config"),
    summary="The address to set on the phone company's complaints dashboard (step-up, audited)",
    description=(
        "It carries the secret that proves a complaint came through our carrier account, so it "
        "is shown only on request. Requires `X-Confirm-Action: show_complaint_address`."
    ),
)
async def show_complaint_address(
    session: GlobalSession,
    request: Request,
    principal: Configurer,
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> ComplaintAddressOut:
    step_up.require(x_confirm_action, COMPLAINT_ADDRESS_CONFIRMATION)
    await write_audit(
        session,
        action="platform.complaint_address_shown",
        actor=principal,
        object_type="carrier",
        object_id="plivo",
        ip=client_request_ip(request),
        summary={"carrier": "plivo"},
    )
    return ComplaintAddressOut(
        address=callback_address(get_settings().webhook_base_url, "plivo", CALLBACK_EVENT)
    )


@router.get(
    "",
    response_model=list[ComplaintOut],
    openapi_extra=permission_meta("leads:read"),
    summary="Complaints about this business's calls, proof owed first",
)
async def own_complaints(
    session: Session,
    principal: Reader,
    limit: Annotated[int, Query(ge=1, le=complaints.MAX_LIST)] = complaints.MAX_LIST,
) -> list[ComplaintOut]:
    del principal
    return [_out(c) for c in await complaints.own_complaints(session, limit=limit)]


__all__ = [
    "COMPLAINT_ADDRESS_CONFIRMATION",
    "admin_router",
    "complaint_proof_confirmation",
    "router",
]
