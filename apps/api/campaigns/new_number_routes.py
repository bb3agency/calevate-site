"""`/v1/new-number` (the client's one task) and `/v1/admin/new-numbers` (every client's place and
the one next action) (D-1117).

The two share `new_numbers.read_journey`. The client's answer carries no company's name and none of
a phone company's own words: only the step, our operator's note and its own numbers (D-679).

Sending a business's documents out of this platform is step-up (D-731), bound to the client and to
the platform whose account gets them. Writing to clients takes the ids the operator can see, so one
press never reaches a client that was not on the screen.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Final, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.config import OWN_KEY_ENGINES, OwnKeyEngineName

from apps.api.admin.number_routes import (
    release_confirmation,
    release_number_confirmation,
    release_where_held,
)
from apps.api.admin.service import tenant_exists
from apps.api.campaigns import new_number_papers, new_numbers
from apps.api.campaigns.carrier_accounts import read_carrier_account
from apps.api.campaigns.new_numbers import Journey, Step, Turn
from apps.api.campaigns.number_pricing import attested_price_inr
from apps.api.compliance.audit import write_audit
from apps.api.compliance.kyc_documents import KycDocumentRow
from apps.api.compliance.trial_access import refuse_trial_numbers
from apps.api.core.auth import client_request_ip, record_admin_tenant_read, requires
from apps.api.core.context import Principal
from apps.api.core.deps import admin_db, db
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import permission_meta
from apps.api.core.schemas import Strict
from apps.api.core.stepup import StepUpGate
from apps.api.db.session import tenant_session
from apps.api.engine import acting_on
from apps.api.engine.number_papers import (
    ACCOUNT_NAMES,
    TAKES_PAPERS,
    CertificateKind,
    PapersAccount,
    PapersState,
    PapersStatus,
    WantedPaper,
    number_papers,
)
from apps.api.ops.engine_switch import ENGINE_LABELS

router = APIRouter(prefix="/v1/new-number", tags=["campaigns"])
admin_router = APIRouter(prefix="/v1/admin/new-numbers", tags=["admin"])

Session = Annotated[AsyncSession, Depends(db)]
AdminSession = Annotated[AsyncSession, Depends(admin_db)]
Reader = Annotated[Principal, Depends(requires("org:read"))]
Writer = Annotated[Principal, Depends(requires("org:manage"))]
Operator = Annotated[Principal, Depends(requires("admin:tenants", realm="admin"))]
ConfirmAction = Annotated[str | None, Header(alias="X-Confirm-Action")]

#: More than this many clients in one press is a list nobody read.
MOST_TOLD: Final = 100


def send_papers_confirmation(tenant_id: UUID, engine: str) -> str:
    """Bound to the platform too: it decides which company is handed the documents."""
    return f"send_business_papers:{tenant_id}:{engine}"


# --- the client ------------------------------------------------------------------------------

#: What the client sees of a step. Whatever is ours or the phone company's to do is one thing to
#: it: waiting. `choose`: it is approved and buys its own number on its own screen.
ClientStep = Literal[
    "not_started",
    "business",
    "certificate",
    "waiting",
    "choose",
    "confirm",
    "line",
    "callers",
    "done",
]
_CLIENT_STEP: Final[dict[Step, ClientStep]] = {
    "business": "business",
    "review": "waiting",
    "certificate": "certificate",
    "send": "waiting",
    "approval": "waiting",
    "fix": "waiting",
    "number": "waiting",
    "confirm": "confirm",
    "switch": "waiting",
    "line": "line",
    "callers": "callers",
    "release": "done",
    "done": "done",
}


class ForwardedOut(Strict):
    """A number this business's callers already ring."""

    id: UUID
    e164: str
    #: It sends callers to the new number, and a test has shown it where one can be made.
    reaches_new: bool


class NewNumberOut(Strict):
    step: ClientStep
    #: The new number, once there is one.
    e164: str | None
    #: The numbers it stands in for, while the business still has them.
    old_numbers: list[str]
    #: Our words to this client, when we asked for something.
    note: str | None
    certificate: CertificateKind | None
    forwarded: list[ForwardedOut]
    #: What a number costs this account each month; null until a price is set.
    inr_per_month: str | None


async def client_view(session: AsyncSession, journey: Journey) -> NewNumberOut:
    started = journey.task is not None
    new = journey.new_numbers[0] if journey.new_numbers else None
    price = await attested_price_inr(session)
    step = "choose" if journey.buys_for_itself else _CLIENT_STEP[journey.step]
    return NewNumberOut(
        step=step if started else "not_started",
        e164=new.e164 if new and started else None,
        old_numbers=[number.e164 for number in journey.old_numbers],
        note=journey.task.ask_note
        if journey.task and journey.turn == "client" and journey.task.told_step == journey.step
        else None,
        certificate=journey.task.certificate_wanted
        if journey.task and journey.step == "certificate"
        else None,
        forwarded=[
            ForwardedOut(id=line.id, e164=line.e164, reaches_new=journey.reaches_new(line))
            for line in journey.forwarded
        ],
        inr_per_month=str(price.inr_per_month) if price is not None else None,
    )


@router.get(
    "",
    response_model=NewNumberOut,
    openapi_extra=permission_meta("org:read"),
    summary="Where this business stands on the way to its new phone number",
)
async def read_new_number(session: Session, principal: Reader) -> NewNumberOut:
    assert principal.tenant_id is not None
    return await client_view(
        session, await new_numbers.read_journey(session, tenant_id=principal.tenant_id)
    )


@router.post(
    "/start",
    response_model=NewNumberOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Ask for a phone number in the business's own name",
)
async def start_new_number(session: Session, principal: Writer, request: Request) -> NewNumberOut:
    assert principal.tenant_id is not None
    await refuse_trial_numbers(session, tenant_id=principal.tenant_id)
    await new_numbers.start(session, tenant_id=principal.tenant_id)
    await write_audit(
        session,
        action="new_number.asked_for",
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="organization",
        object_id=str(principal.tenant_id),
        ip=client_request_ip(request),
        summary={},
    )
    return await read_new_number(session, principal)


@router.post(
    "/callers-told",
    response_model=NewNumberOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Say that callers have the new number, so the old one may go",
    description=(
        "Refused with `new_number_still_forwards` while an existing number of this business still "
        "forwards to the old one, or its forward to the new one has not been tested."
    ),
)
async def callers_have_it(session: Session, principal: Writer, request: Request) -> NewNumberOut:
    assert principal.tenant_id is not None
    journey = await new_numbers.callers_told(session, tenant_id=principal.tenant_id)
    await write_audit(
        session,
        action="new_number.callers_told",
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="organization",
        object_id=str(principal.tenant_id),
        ip=client_request_ip(request),
        summary={},
    )
    return await client_view(session, journey)


# --- the operator ----------------------------------------------------------------------------


class JourneyNumberOut(Strict):
    id: UUID
    e164: str
    #: Who holds it, as an operator knows them.
    held_by: str
    answers: bool


class JourneyApplicationOut(Strict):
    status: PapersStatus
    #: The phone company's own id for it.
    reference: str | None
    by_hand: bool
    #: The platform sent it with nobody pressing (D-1134).
    by_itself: bool = False
    #: Why it was turned down, in the phone company's words.
    reason: str | None
    sent_at: datetime
    checked_at: datetime | None
    #: The client's own sub-account at the phone company it was filed for (D-1126); None: filed
    #: for our main account.
    account_reference: str | None = None


class JourneyOut(Strict):
    tenant_id: UUID
    client: str
    step: Step
    turn: Turn
    engine: OwnKeyEngineName | None
    #: Where its documents go for a number there, by name.
    account: PapersAccount | None
    account_label: str | None
    #: Its documents are sent from here; else a person files them and records the result.
    sends: bool
    #: Its documents can go now: it is verified and they are with nobody.
    can_send: bool
    kyc_status: str | None
    application: JourneyApplicationOut | None
    #: Its number is, or will be, rented under its own accepted application.
    in_own_name: bool
    new_numbers: list[JourneyNumberOut]
    old_numbers: list[JourneyNumberOut]
    certificate_wanted: CertificateKind | None
    #: The one asked for came, and no documents were sent since.
    certificate_came: bool
    note: str | None
    #: When the client was last written to about the step it is on now.
    told_at: datetime | None
    #: Nothing of it is with a phone company yet, so its number can be planned on another platform.
    can_change_engine: bool


class JourneysOut(Strict):
    clients: list[JourneyOut]
    total: int


class PaperOut(Strict):
    """A certificate on file that would be sent."""

    id: UUID
    kind: str
    filename: str
    content_type: str


class WantedPaperOut(Strict):
    name: str
    certificate: CertificateKind
    must: bool
    on_file: bool


class CarrierAccountOut(Strict):
    """The client's own sub-account at the phone company (D-1126). Operators only."""

    #: The phone company's id for it.
    reference: str
    #: What it is named there: our id for the client.
    name: str
    status: Literal["active", "missing", "closed"]
    created_at: datetime
    checked_at: datetime | None
    closed_at: datetime | None


class JourneyDetailOut(Strict):
    journey: JourneyOut
    #: None until the client's first payment, or its first filing, makes one.
    carrier_account: CarrierAccountOut | None = None
    #: Exactly what is sent, or what a person types at the phone company.
    legal_name: str | None
    owner_name: str | None
    gstin: str | None
    papers: list[PaperOut]
    #: What the account asks for, read from it now. Empty where a person files them.
    wanted: list[WantedPaperOut]


def _numbers_out(numbers: Sequence[new_numbers.HeldNumber]) -> list[JourneyNumberOut]:
    return [
        JourneyNumberOut(
            id=n.id,
            e164=n.e164,
            held_by=ENGINE_LABELS.get(n.engine or "", "the voice platform"),
            answers=n.answers,
        )
        for n in numbers
    ]


def _journey_out(journey: Journey) -> JourneyOut:
    task, application = journey.task, journey.application
    return JourneyOut(
        tenant_id=journey.tenant_id,
        client=journey.client,
        step=journey.step,
        turn=journey.turn,
        engine=cast(OwnKeyEngineName, journey.engine)
        if journey.engine in OWN_KEY_ENGINES
        else None,
        account=journey.account,
        account_label=ACCOUNT_NAMES[journey.account] if journey.account else None,
        sends=journey.account in TAKES_PAPERS,
        can_send=journey.account is not None and _can_send(journey),
        kyc_status=journey.kyc.status,
        application=JourneyApplicationOut(
            status=application.status,
            reference=application.ref,
            by_hand=application.by_hand,
            by_itself=application.filed_by == "itself",
            reason=application.note,
            sent_at=application.sent_at,
            checked_at=application.checked_at,
            account_reference=application.account_ref,
        )
        if application is not None
        else None,
        in_own_name=journey.in_own_name,
        new_numbers=_numbers_out(journey.new_numbers),
        old_numbers=_numbers_out(journey.old_numbers),
        certificate_wanted=task.certificate_wanted if task else None,
        certificate_came=journey.certificate_came,
        note=task.ask_note if task else None,
        told_at=task.told_at if task and task.told_step == journey.step else None,
        can_change_engine=journey.can_change_engine,
    )


@admin_router.get(
    "",
    response_model=JourneysOut,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Every client on the way to its new number, and whose turn it is",
    description=(
        "Every open client that has a number or has started, the ones we can move first. `engine` "
        "plans for a platform where none was chosen for the client yet. Reads no phone company."
    ),
)
async def list_new_numbers(
    session: AdminSession,
    _: Operator,
    engine: Annotated[OwnKeyEngineName | None, Query()] = None,
    limit: int = Query(200, ge=1, le=500),
) -> JourneysOut:
    found = await new_numbers.journeys(session, prefer=new_numbers.engine_choice(engine))
    return JourneysOut(clients=[_journey_out(j) for j in found[:limit]], total=len(found))


class TellIn(Strict):
    #: The clients on the operator's screen, never "all".
    tenant_ids: list[UUID] = Field(min_length=1, max_length=MOST_TOLD)
    engine: OwnKeyEngineName | None = None
    #: Ask one client for this certificate.
    certificate: CertificateKind | None = None
    note: str | None = Field(default=None, max_length=500)


class ClientsToldOut(Strict):
    told: int
    #: Clients it was no longer the turn of.
    passed_over: int


@admin_router.post(
    "/tell",
    response_model=ClientsToldOut,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Write to these clients about what is theirs to do next",
    description=(
        "One email to each account's owners and billing address and one item on its bell, about "
        "the step it is on. `certificate` asks for a further certificate and takes one client. "
        "The note is shown to the client as written."
    ),
)
async def tell_clients(
    payload: TellIn, session: AdminSession, request: Request, principal: Operator
) -> ClientsToldOut:
    if len(payload.tenant_ids) > 1 and (payload.certificate or payload.note):
        raise ProblemError.business_rule(
            "new_number_tell_one",
            "A note or a certificate is asked of one client at a time.",
            remediation="Open that client and write to it there.",
        )
    engine = new_numbers.engine_choice(payload.engine)
    told = 0
    for tenant_id in payload.tenant_ids:
        async with tenant_session(tenant_id) as scoped:
            if not await tenant_exists(scoped, tenant_id):
                raise ProblemError.not_found("Client")
        try:
            async with tenant_session(tenant_id) as scoped:
                journey = await new_numbers.tell_client(
                    scoped,
                    tenant_id=tenant_id,
                    engine=engine,
                    certificate=payload.certificate,
                    note=payload.note,
                )
                await write_audit(
                    scoped,
                    action="new_number.client_told",
                    actor=principal,
                    tenant_id=tenant_id,
                    object_type="organization",
                    object_id=str(tenant_id),
                    ip=client_request_ip(request),
                    summary={"step": journey.step, "certificate": payload.certificate},
                )
        except ProblemError:
            if len(payload.tenant_ids) == 1:
                raise
            continue
        told += 1
    return ClientsToldOut(told=told, passed_over=len(payload.tenant_ids) - told)


def _can_send(journey: Journey) -> bool:
    """Its documents can go now: it is verified and they are with nobody. Whatever its step, since
    a client may have been given a number before they went."""
    return journey.kyc.is_verified and (
        journey.application is None or journey.application.status in new_number_papers.SENDABLE
    )


def _wanted_out(
    wanted: Sequence[WantedPaper], rows: Sequence[KycDocumentRow]
) -> list[WantedPaperOut]:
    held = {row.kind for row in rows}
    return [
        WantedPaperOut(
            name=one.name,
            certificate=one.certificate,
            must=one.must,
            on_file=bool(held & one.kinds),
        )
        for one in wanted
    ]


@admin_router.get(
    "/{tenant_id}",
    response_model=JourneyDetailOut,
    openapi_extra=permission_meta("admin:tenants"),
    summary="One client: what would be sent for it, and what the phone company asks for",
)
async def read_one_new_number(
    tenant_id: UUID,
    session: AdminSession,
    request: Request,
    principal: Operator,
    engine: Annotated[OwnKeyEngineName | None, Query()] = None,
) -> JourneyDetailOut:
    async with tenant_session(tenant_id) as scoped:
        if not await tenant_exists(scoped, tenant_id):
            raise ProblemError.not_found("Client")
        journey = await new_numbers.read_journey(
            scoped, tenant_id=tenant_id, prefer=new_numbers.engine_choice(engine)
        )
        rows = await new_numbers.certificates(scoped, tenant_id=tenant_id)
        own = await read_carrier_account(scoped, tenant_id=tenant_id)
    await record_admin_tenant_read(
        session, request=request, principal=principal, tenant_id=tenant_id
    )
    wanted: Sequence[WantedPaper] = []
    if journey.account and journey.engine and _can_send(journey):
        desk = number_papers(journey.account)
        if desk is not None:
            with acting_on(journey.engine):
                wanted = await desk.wanted()
    more = journey.account != "plivo"
    return JourneyDetailOut(
        journey=_journey_out(journey),
        legal_name=journey.kyc.legal_business_name,
        # Plivo is given the name and the files (`PlivoPapers.send`); the others these two as well.
        owner_name=(new_number_papers.owner_name(journey.kyc) or None) if more else None,
        gstin=journey.kyc.gstin if more and journey.kyc.gst_registered else None,
        papers=[
            PaperOut(id=row.id, kind=row.kind, filename=row.filename, content_type=row.content_type)
            for row in rows
        ],
        wanted=_wanted_out(wanted, rows),
        carrier_account=(
            CarrierAccountOut(
                reference=own.vendor_ref,
                name=own.name,
                status=own.status,
                created_at=own.created_at,
                checked_at=own.checked_at,
                closed_at=own.closed_at,
            )
            if own is not None
            else None
        ),
    )


class ChangeEngineIn(Strict):
    engine: OwnKeyEngineName


@admin_router.put(
    "/{tenant_id}/engine",
    response_model=JourneyOut,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Plan this client's number on another platform, before anything was filed (audited)",
    description=(
        "Refused with `new_number_already_under_way` once its documents were sent or it has a "
        "number. The client is told nothing: no message to it names a platform."
    ),
)
async def change_number_engine(
    tenant_id: UUID, payload: ChangeEngineIn, request: Request, principal: Operator
) -> JourneyOut:
    engine = new_numbers.engine_choice(payload.engine)
    assert engine is not None
    async with tenant_session(tenant_id) as scoped:
        if not await tenant_exists(scoped, tenant_id):
            raise ProblemError.not_found("Client")
        journey = await new_numbers.change_engine(scoped, tenant_id=tenant_id, engine=engine)
        await write_audit(
            scoped,
            action="new_number.engine_changed",
            actor=principal,
            tenant_id=tenant_id,
            object_type="organization",
            object_id=str(tenant_id),
            ip=client_request_ip(request),
            summary={"engine": engine},
        )
        return _journey_out(journey)


class SendPapersIn(Strict):
    engine: OwnKeyEngineName


@admin_router.post(
    "/{tenant_id}/application",
    response_model=JourneyOut,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Send this client's documents to the phone company its number is rented from",
    description=(
        "The verified legal name and the certificates on file, and the owner's name and GST "
        "number where the account needs them, go to that one company. Needs "
        "`X-Confirm-Action: send_business_papers:<tenant_id>:<engine>` and a fresh second factor. "
        "`number_papers_refused` means nothing was filed; a lost answer is finished by pressing "
        "Check, never by filing twice."
    ),
)
async def send_application(
    tenant_id: UUID,
    payload: SendPapersIn,
    request: Request,
    principal: Operator,
    step_up: StepUpGate,
    x_confirm_action: ConfirmAction = None,
) -> JourneyOut:
    step_up.require(x_confirm_action, send_papers_confirmation(tenant_id, payload.engine))
    async with tenant_session(tenant_id) as scoped:
        if not await tenant_exists(scoped, tenant_id):
            raise ProblemError.not_found("Client")
        # Committed before anything leaves us, so no document is ever sent unrecorded.
        await write_audit(
            scoped,
            action="new_number.papers_send_requested",
            actor=principal,
            tenant_id=tenant_id,
            object_type="organization",
            object_id=str(tenant_id),
            ip=client_request_ip(request),
            summary={"engine": payload.engine},
        )

    async def sent(scoped: AsyncSession, account: PapersAccount) -> None:
        await write_audit(
            scoped,
            action="new_number.papers_sent",
            actor=principal,
            tenant_id=tenant_id,
            object_type="organization",
            object_id=str(tenant_id),
            ip=client_request_ip(request),
            summary={"account": account},
        )

    return _journey_out(
        await new_number_papers.send_papers(
            tenant_id, engine=new_numbers.engine_choice(payload.engine), audit=sent
        )
    )


@admin_router.post(
    "/{tenant_id}/application/check",
    response_model=JourneyOut,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Ask the phone company now where this client's application stands",
)
async def check_application(tenant_id: UUID, request: Request, principal: Operator) -> JourneyOut:
    async with tenant_session(tenant_id) as scoped:
        if not await tenant_exists(scoped, tenant_id):
            raise ProblemError.not_found("Client")
        journey = await new_numbers.read_journey(scoped, tenant_id=tenant_id)
    if journey.account is not None:
        await new_number_papers.check_papers(tenant_id, account=journey.account)
    async with tenant_session(tenant_id) as scoped:
        after = await new_numbers.read_journey(scoped, tenant_id=tenant_id)
        await write_audit(
            scoped,
            action="new_number.application_checked",
            actor=principal,
            tenant_id=tenant_id,
            object_type="organization",
            object_id=str(tenant_id),
            ip=client_request_ip(request),
            summary={"before": journey.step, "after": after.step},
        )
        return _journey_out(after)


class RecordApplicationIn(Strict):
    engine: OwnKeyEngineName
    status: Literal["submitted", "accepted", "rejected"]
    #: The phone company's id for it. Needed to rent a number where it has one.
    reference: str | None = Field(default=None, pattern=r"^[A-Za-z0-9._:/-]{1,128}$")
    reason: str | None = Field(default=None, max_length=1000)


@admin_router.put(
    "/{tenant_id}/application",
    response_model=JourneyOut,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Record an application filed by hand, and what became of it",
)
async def record_application(
    tenant_id: UUID, payload: RecordApplicationIn, request: Request, principal: Operator
) -> JourneyOut:
    async with tenant_session(tenant_id) as scoped:
        if not await tenant_exists(scoped, tenant_id):
            raise ProblemError.not_found("Client")
        journey = await new_number_papers.record_by_hand(
            scoped,
            tenant_id=tenant_id,
            engine=new_numbers.engine_choice(payload.engine),
            state=PapersState(status=payload.status, ref=payload.reference, note=payload.reason),
        )
        await write_audit(
            scoped,
            action="new_number.application_recorded",
            actor=principal,
            tenant_id=tenant_id,
            object_type="organization",
            object_id=str(tenant_id),
            ip=client_request_ip(request),
            summary={"status": payload.status, "account": journey.account},
        )
        return _journey_out(journey)


@admin_router.post(
    "/{tenant_id}/numbers/{number_id}/release",
    response_model=JourneyOut,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Give the old number up, once the new one has taken over",
    description=(
        "Refused with `number_is_the_last_that_answers` until the new number answers and the "
        "client said its callers have it, as every release is. Its rent stops."
    ),
)
async def release_old_number(
    tenant_id: UUID,
    number_id: UUID,
    request: Request,
    principal: Operator,
    step_up: StepUpGate,
    x_confirm_action: ConfirmAction = None,
) -> JourneyOut:
    knowingly, confirmation = release_confirmation(
        x_confirm_action, tenant_id, number_id, release_number_confirmation
    )
    step_up.require(x_confirm_action, confirmation)
    async with tenant_session(tenant_id) as scoped:
        if not await tenant_exists(scoped, tenant_id):
            raise ProblemError.not_found("Client")
        await new_numbers.assert_replaced(scoped, tenant_id=tenant_id, number_id=number_id)
        await release_where_held(scoped, tenant_id, number_id, keep=False, knowingly=knowingly)
        await write_audit(
            scoped,
            action="number.released",
            actor=principal,
            tenant_id=tenant_id,
            object_type="phone_number",
            object_id=str(number_id),
            ip=client_request_ip(request),
            summary={"kept": "False", "replaced": "True", "last": str(knowingly)},
        )
        return _journey_out(await new_numbers.read_journey(scoped, tenant_id=tenant_id))


__all__ = ["admin_router", "client_view", "router", "send_papers_confirmation"]
