"""The client's own phone numbers on the voice platform: status, search, buy, release (D-1097).

A client buys its numbers here, in its own business name: verify the business (KYC, D-692),
have its business details approved, then pick a city, search, see OUR monthly price, buy, and
point the number at an agent. Every gate is `engine_number_purchase.purchase_readiness`, the
same one the admin console reads. The business details are sent for the client
(`papers_by_itself`, or our team from New numbers), and this screen reads where they stand
(`own_numbers`).

WHITE-LABEL. Nothing a client reads here names the voice platform, its plans or its
prices: the price is the attested WHYB Voice rate, never the vendor's `monthlyPrice`.

`org:manage` for anything that spends money; `org:read` for
the screens, so support impersonating a client can read them.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.billing.first_payment import has_paid
from apps.api.billing.number_rental import RentalOutcome
from apps.api.billing.service import refuse_json_float
from apps.api.campaigns import own_numbers
from apps.api.campaigns.engine_number_purchase import (
    PurchaseStep,
    clients_buy_numbers,
    purchase_engine_number,
    purchase_readiness,
    refresh_own_application,
    release_engine_number,
)
from apps.api.campaigns.number_catalog import NumberDirection
from apps.api.campaigns.own_numbers import ReviewTakes
from apps.api.compliance.audit import write_audit
from apps.api.compliance.autodialer import (
    MAX_DECLARED_CLIS,
    acquisition_declaration,
    assert_current_attestation,
    covered_clis,
    read_declaration,
    record_declaration,
)
from apps.api.compliance.trial_access import read_trial_access
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import db
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.rbac import permission_meta
from apps.api.core.stepup import ClientActionCode, client_confirmation
from apps.api.db.session import tenant_session
from apps.api.engine.number_shapes import digits

log = get_logger(__name__)

router = APIRouter(prefix="/v1/numbers/own", tags=["campaigns"])

Session = Annotated[AsyncSession, Depends(db)]
NumberBuyer = Annotated[Principal, Depends(requires("org:manage"))]
#: Buying or giving up a number spends the client's money and changes their phone line, so
#: those two writes are declared on the CLIENT realm: a view-as session meets
#: `impersonation_not_available_here` before anything is read (D-730), as a top-up does.
NumberOwner = Annotated[Principal, Depends(requires("org:manage", realm="client"))]
NumberViewer = Annotated[Principal, Depends(requires("org:read"))]
ConfirmAction = Annotated[str | None, Header(alias="X-Confirm-Action")]

#: The emailed code a purchase takes (D-730), `buy_number:<slug>`: it rents a number on a
#: monthly commitment and charges the first month at once. Pip's `number_buy` demands the
#: same string on confirm (`ActionTool.action_code`, D-893 F4).
BUY_ACTION = "buy_number"


def _off() -> ProblemError:
    return ProblemError.not_found("Number purchase")


TrialStage = Literal["running", "ended"]


async def _trial_stage(session: AsyncSession, tenant_id: UUID) -> TrialStage | None:
    """The restricting trial (D-697), judged by the same rule that stops its test calls."""
    access = await read_trial_access(session, tenant_id=tenant_id)
    if access is None:
        return None
    return "ended" if access.ended is not None else "running"


class OwnNumbersStatusOut(BaseModel):
    """Where this account stands on the way to buying a number, in the screen's order."""

    model_config = ConfigDict(extra="forbid")

    #: False on a deployment where numbers are not bought here; every journey field is empty.
    available: bool
    #: The account has made its first payment (`billing/first_payment.has_paid`). Its own
    #: calling account is set up on that payment, so an unpaid account that never had a trial
    #: is waiting on credit, not on us.
    paid: bool
    #: The free trial that restricts this account to test calls (`trial_access.
    #: restricting_trial`): `running` while test calls may still be placed, `ended` once its
    #: days or free minutes are used. None when nothing restricts the account.
    trial: TrialStage | None
    #: `add_credit` (on a trial), `verify_business`, `business_details`, `price`, `ready`.
    step: PurchaseStep | None
    blocker: str | None
    kyc_status: str | None
    #: The business-details application, sent for the account: `none`, `needs_gst` (no GST
    #: registration on record, which the application needs), `submitted`, `accepted`,
    #: `rejected` or `unknown`; None before the business is verified.
    business_status: str | None
    #: On a rejected application, what to correct.
    business_review_note: str | None
    business_submitted_at: datetime | None
    #: How long that check usually takes: `minutes` or `a_day`.
    business_review_takes: ReviewTakes | None = None
    #: What a number costs this account each month, in rupees, when numbers are on sale.
    inr_per_month: str | None


@router.get(
    "/status",
    response_model=OwnNumbersStatusOut,
    openapi_extra=permission_meta("org:read"),
    summary="Can this account buy a phone number yet, and what is the next step",
)
async def own_numbers_status(session: Session, principal: NumberViewer) -> OwnNumbersStatusOut:
    assert principal.tenant_id is not None
    paid = await has_paid(session, tenant_id=principal.tenant_id)
    trial = await _trial_stage(session, principal.tenant_id)
    if not clients_buy_numbers():
        return OwnNumbersStatusOut(
            available=False,
            paid=paid,
            trial=trial,
            step=None,
            blocker=None,
            kyc_status=None,
            business_status=None,
            business_review_note=None,
            business_submitted_at=None,
            inr_per_month=None,
        )
    readiness = await purchase_readiness(
        session,
        tenant_id=principal.tenant_id,
        application_read=await refresh_own_application(principal.tenant_id),
    )
    return OwnNumbersStatusOut(
        available=True,
        paid=paid,
        trial=trial,
        step=readiness.step,
        blocker=readiness.blocker,
        kyc_status=readiness.kyc_status,
        business_status=readiness.business_status,
        business_review_note=readiness.business_review_note,
        business_submitted_at=readiness.business_submitted_at,
        business_review_takes=readiness.review_takes,
        inr_per_month=(
            str(readiness.client_inr_per_month)
            if readiness.client_inr_per_month is not None
            else None
        ),
    )


class CityOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    available: int


@router.get(
    "/cities",
    response_model=list[CityOut],
    openapi_extra=permission_meta("org:read"),
    summary="The cities numbers can be searched in",
)
async def own_number_cities(principal: NumberViewer) -> list[CityOut]:
    assert principal.tenant_id is not None
    if not clients_buy_numbers():
        raise _off()
    return [
        CityOut(name=c.name, available=c.available) for c in await own_numbers.available_cities()
    ]


class AvailableOwnNumberOut(BaseModel):
    """One number this account could buy, at OUR monthly price."""

    model_config = ConfigDict(extra="forbid")

    number: str
    e164: str
    city: str | None
    inr_per_month: str | None


class AvailableOwnNumbersOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    numbers: list[AvailableOwnNumberOut]


@router.get(
    "/available",
    response_model=AvailableOwnNumbersOut,
    openapi_extra=permission_meta("org:read"),
    summary="Numbers this account could buy, at its monthly price",
)
async def own_numbers_available(
    session: Session,
    principal: NumberViewer,
    city: Annotated[str | None, Query(max_length=60)] = None,
    pattern: Annotated[str | None, Query(pattern=r"^[0-9]{1,10}$")] = None,
) -> AvailableOwnNumbersOut:
    assert principal.tenant_id is not None
    if not clients_buy_numbers():
        raise _off()
    readiness = await purchase_readiness(
        session,
        tenant_id=principal.tenant_id,
        application_read=await refresh_own_application(principal.tenant_id),
    )
    page = await own_numbers.search_available(city=city, pattern=pattern)
    price = (
        str(readiness.client_inr_per_month) if readiness.client_inr_per_month is not None else None
    )
    return AvailableOwnNumbersOut(
        numbers=[
            AvailableOwnNumberOut(number=n.number, e164=n.e164, city=n.city, inr_per_month=price)
            for n in page.numbers
        ]
    )


class CallingNumbersAtPurchaseIn(BaseModel):
    """The calling-numbers confirmation ticked on the purchase (D-941, D-1116): the same
    statement as the calling-numbers screen, over the numbers it listed, which are those
    already confirmed plus the one being bought."""

    model_config = ConfigDict(extra="forbid")

    declared_clis: list[str] = Field(min_length=1, max_length=MAX_DECLARED_CLIS)
    attestation_version: int
    attestation_sha256: str = Field(min_length=64, max_length=64)


class PurchaseOwnNumberIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The number as the search listed it.
    number: str = Field(min_length=8, max_length=20, pattern=r"^\+?[0-9]{8,15}$")
    agent_id: UUID | None = None
    direction: NumberDirection = "both"
    #: One per click of Buy, kept across retries of that click: a repeat buys one number.
    request_key: str = Field(min_length=8, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    #: The monthly price the screen showed (the search's `inr_per_month`), as a decimal
    #: string. A purchase is refused (`number_price_changed`) when it is no longer the
    #: price, so nobody is charged a rate changed after they looked.
    inr_per_month: Decimal | None = Field(default=None, max_digits=12, decimal_places=2, gt=0)

    #: Set when the buyer ticked the calling-numbers confirmation on the purchase. Absent,
    #: the number is bought unconfirmed and the phone-number screen asks for it.
    calling_numbers: CallingNumbersAtPurchaseIn | None = None

    @field_validator("inr_per_month", mode="before")
    @classmethod
    def _never_a_float(cls, value: Any) -> Any:
        return refuse_json_float(value)


class PurchasedOwnNumberOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    number_id: UUID
    e164: str
    inr_per_month: str | None
    #: Whether the number now rings the chosen agent: `applied`/`unchanged` yes,
    #: `not_applicable` (no agent chosen), anything else means it needs attention.
    attachment: str
    replayed: bool
    #: What became of the first month: `charged` (from the wallet), `invoiced`, `trial`
    #: (free), `closed`, or `replayed` when an earlier click already bought it; null for an
    #: unpriced number. The screen words its sentence from this, so it never claims a charge
    #: that did not happen.
    first_period: RentalOutcome | None
    #: The inbound line that answers the new number (D-997): the account's first line. Null
    #: when the account has none yet, and the screen asks the owner to make one.
    inbound_line_id: UUID | None = None
    #: Whether the number is now among the confirmed calling numbers: confirmed with this
    #: purchase, or already. False when the confirmation was not ticked, or the confirmed
    #: numbers changed between the check before the purchase and the one after it.
    calling_number_confirmed: bool = False


@router.post(
    "/purchase",
    response_model=PurchasedOwnNumberOut,
    status_code=201,
    openapi_extra=permission_meta("org:manage"),
    summary="Buy a number in this business's name — charges the first month now",
    description=(
        "Buys the number, charges this account's first month at the price the status shows, "
        "and points it at the chosen agent. Repeating the same `request_key` never buys a "
        "second number. Refused, with nothing charged, while the business is not verified "
        "or its details not approved, or if somebody else took the number. Needs the code "
        "emailed for `buy_number:<slug>` in `X-Confirm-Action`."
    ),
)
async def purchase_own_number(
    payload: PurchaseOwnNumberIn,
    request: Request,
    principal: NumberOwner,
    code: ClientActionCode,
    x_confirm_action: ConfirmAction = None,
) -> PurchasedOwnNumberOut:
    await code.require(x_confirm_action, client_confirmation(request, BUY_ACTION))
    assert principal.tenant_id is not None
    if not clients_buy_numbers():
        raise _off()
    declaring = payload.calling_numbers
    if declaring is not None:
        # Every refusal of the confirmation before anything is rented, so a stale screen
        # costs nothing.
        assert_current_attestation(declaring.attestation_version, declaring.attestation_sha256)
        async with tenant_session(principal.tenant_id) as session:
            await acquisition_declaration(
                session,
                tenant_id=principal.tenant_id,
                acquired=_purchased_e164(payload.number),
                shown=declaring.declared_clis,
            )
    bought = await purchase_engine_number(
        tenant_id=principal.tenant_id,
        number=payload.number,
        agent_id=payload.agent_id,
        direction=payload.direction,
        idempotency_key=payload.request_key,
        requested_by="client",
        quoted_inr_per_month=payload.inr_per_month,
    )
    async with tenant_session(principal.tenant_id) as session:
        if not bought.replayed:
            await write_audit(
                session,
                action="number.bought",
                actor=principal,
                tenant_id=principal.tenant_id,
                object_type="phone_number",
                object_id=str(bought.number_id),
                ip=client_request_ip(request),
                summary={
                    "inr_per_month": str(bought.client_inr_per_month),
                    "attachment": bought.attachment,
                },
            )
        confirmed = await _confirm_bought_number(
            session, principal=principal, request=request, e164=bought.e164, declaring=declaring
        )
    from apps.api.inbound.publish import onto_first_line

    # A number bought to take calls is answered by a line; one bought only to call out is not.
    line_id = (
        await onto_first_line(tenant_id=principal.tenant_id, number_id=bought.number_id)
        if payload.direction != "outbound"
        else None
    )
    return PurchasedOwnNumberOut(
        number_id=bought.number_id,
        e164=bought.e164,
        inr_per_month=(
            str(bought.client_inr_per_month) if bought.client_inr_per_month is not None else None
        ),
        attachment=bought.attachment,
        replayed=bought.replayed,
        first_period=bought.first_period,
        inbound_line_id=line_id,
        calling_number_confirmed=confirmed,
    )


def _purchased_e164(number: str) -> str:
    """The number as the purchase records it in `phone_numbers.e164`."""
    return "+" + digits(number)


async def _confirm_bought_number(
    session: AsyncSession,
    *,
    principal: Principal,
    request: Request,
    e164: str,
    declaring: CallingNumbersAtPurchaseIn | None,
) -> bool:
    """Record the confirmation ticked on the purchase, once the number is ours. True when the
    number is confirmed now, by this or an earlier row.

    Never raises for the confirmation: the number is bought and charged, so a confirmation
    that no longer fits (the confirmed numbers changed since the check before the purchase)
    is left for the phone-number screen to ask again, not turned into a failed purchase.
    """
    assert principal.tenant_id is not None
    if declaring is None:
        return e164 in covered_clis(await read_declaration(session, tenant_id=principal.tenant_id))
    try:
        numbers = await acquisition_declaration(
            session, tenant_id=principal.tenant_id, acquired=e164, shown=declaring.declared_clis
        )
    except ProblemError as exc:
        log.info(
            "number_purchase_declaration_not_recorded",
            extra={"tenant_id": str(principal.tenant_id), "code": exc.code},
        )
        return False
    if numbers is None:
        return True
    # A client-realm route (`NumberOwner`), so a client user is behind it: the authorisation
    # is the business's own act, as on the calling-numbers screen.
    assert principal.client_user_id is not None
    row_id = await record_declaration(
        session,
        tenant_id=principal.tenant_id,
        recorded_by=principal.client_user_id,
        attestation_version=declaring.attestation_version,
        attestation_sha256=declaring.attestation_sha256,
        declared_clis=numbers,
    )
    # Counts, never the numbers (hard rule 6).
    await write_audit(
        session,
        action="a2p_declaration.recorded",
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="autodialer_notice",
        object_id=str(row_id),
        ip=client_request_ip(request),
        summary={
            "numbers": len(numbers),
            "attestation_version": declaring.attestation_version,
            "with": "number_purchase",
        },
    )
    return True


class ReleaseOwnNumberIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The client read the warning: releasing is permanent and this month is not refunded.
    confirm: Literal[True]


class ReleasedOwnNumberOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    number_id: UUID
    released: bool


@router.post(
    "/{number_id}/release",
    response_model=ReleasedOwnNumberOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Give a number up for good — no refund of this month",
    description=(
        "Releases the number permanently: it stops ringing at once, anybody may take it "
        "next, and the current month is not refunded. The monthly charge stops. Requires "
        "`confirm: true`. Releasing an already released number changes nothing."
    ),
)
async def release_own_number(
    number_id: UUID,
    payload: ReleaseOwnNumberIn,
    request: Request,
    principal: NumberOwner,
) -> ReleasedOwnNumberOut:
    assert principal.tenant_id is not None
    async with tenant_session(principal.tenant_id) as session:
        released = await release_engine_number(
            session, tenant_id=principal.tenant_id, number_id=number_id
        )
        if released:
            await write_audit(
                session,
                action="number.released",
                actor=principal,
                tenant_id=principal.tenant_id,
                object_type="phone_number",
                object_id=str(number_id),
                ip=client_request_ip(request),
                summary={"refunded": False},
            )
    return ReleasedOwnNumberOut(number_id=number_id, released=released)


__all__ = ["router"]
