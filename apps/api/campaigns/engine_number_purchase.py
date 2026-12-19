"""A client buying and releasing its own number on the engine in use, under its own application
(D-1097 on Bolna, D-1134 on our own loop; `own_numbers` is the vendor half).

Who may buy is decided once, by `purchase_readiness`, for the client app and the admin console
alike:

1. the account is open and past its free trial (D-697);
2. its KYC record is verified (D-692);
3. its application is accepted where its number is rented (`own_numbers.client_application`);
4. numbers are on sale here, and a client monthly price is attested (OPERATIONS §2 gate 26) —
   the client pays THAT, never the vendor's price, which is our cost (hard rule 7).

THE MONEY ORDER. Every refusal that costs nothing, then the wallet check, then the vendor's
purchase, then, in one transaction, the number recorded and the client's first month collected
(`own_numbers.buy_for_client`). A vendor refusal therefore charges the client nothing,
and a client is charged only for a number we hold.

ONE NUMBER PER CLICK. The request is keyed by the caller's idempotency key and committed as
`renting` BEFORE the vendor is asked, so a double-click, a retry or a lost response finds the
same row: a finished one answers the same number, a refused one the same refusal, and an
unfinished one is resolved by reading the number back from the vendor, never by buying again.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.config import EngineName

from apps.api.billing.display import display_inr
from apps.api.billing.number_rental import RentalOutcome
from apps.api.billing.service import to_paise
from apps.api.campaigns import own_numbers
from apps.api.campaigns.number_accounts import clients_buy_on
from apps.api.campaigns.number_catalog import NumberDirection, assert_can_afford
from apps.api.campaigns.number_pricing import attested_price_inr, require_attested_price_inr
from apps.api.compliance.kyc import KycRecord, read_kyc
from apps.api.compliance.trial_access import ADD_CREDIT_STEP, TRIAL_REFUSALS, trial_blocker
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.engine.number_shapes import digits
from apps.api.tenancy.lifecycle import assert_account_open

log = get_logger(__name__)

#: The trial refusal's rule, as every number gate names it (D-697).
TRIAL_NUMBERS_RULE: Final = TRIAL_REFUSALS["numbers"][0]

PurchaseStep = Literal["add_credit", "verify_business", "business_details", "price", "ready"]

#: Where the client stands, in the order the screen walks them through.
_BLOCKER_STEP: Final[dict[str, PurchaseStep]] = {
    TRIAL_NUMBERS_RULE: "add_credit",
    "kyc_not_verified": "verify_business",
    "business_details_not_approved": "business_details",
    "number_application_unread": "business_details",
    "number_price_not_attested": "price",
    "number_purchase_not_offered": "price",
}


def clients_buy_numbers() -> bool:
    """Does a client buy its own number on its own screen on this deployment? Where the engine
    in use sells numbers here and we may buy them."""
    return clients_buy_on() is not None


@dataclass(frozen=True, slots=True)
class PurchaseReadiness:
    step: PurchaseStep
    #: The first thing that stops a purchase, as our code, or None when nothing does.
    blocker: str | None
    kyc_status: str
    kyc_verified: bool
    business_status: str | None
    business_can_rent: bool
    business_review_note: str | None
    #: What the client pays a month for a number, when attested.
    client_inr_per_month: Decimal | None
    blockers: list[str] = field(default_factory=list)
    #: When the application being checked was sent.
    business_submitted_at: datetime | None = None
    #: How long the check usually takes; None where numbers are not on sale.
    review_takes: own_numbers.ReviewTakes | None = None


async def refresh_own_application(tenant_id: UUID) -> bool:
    """Read the client's application again where it was filed, outside the caller's session; what
    it returns is `purchase_readiness`'s `application_read`."""
    return await own_numbers.refresh_application(tenant_id)


async def purchase_readiness(
    session: AsyncSession, *, tenant_id: UUID, application_read: bool = True
) -> PurchaseReadiness:
    """Every gate a number purchase passes, read in the caller's tenant session. The
    application is read as recorded: a screen runs `refresh_own_application` first and passes
    its answer as `application_read`. The business details are sent for the client
    (`papers_by_itself`, or our team from New numbers)."""
    kyc = await read_kyc(session, tenant_id=tenant_id)
    price = await attested_price_inr(session)
    on = clients_buy_on()
    application = (
        await own_numbers.client_application(session, tenant_id, kyc, on=on, read=application_read)
        if kyc.is_verified and on is not None
        else None
    )
    blockers: list[str] = []
    if await trial_blocker(session, tenant_id=tenant_id, locked="numbers") is not None:
        blockers.append(TRIAL_NUMBERS_RULE)
    if not kyc.is_verified:
        blockers.append("kyc_not_verified")
    if application is not None and application.status == "unknown":
        blockers.append("number_application_unread")
    elif application is not None and application.status != "accepted":
        blockers.append("business_details_not_approved")
    if on is None:
        blockers.append("number_purchase_not_offered")
    if price is None:
        blockers.append("number_price_not_attested")
    first = blockers[0] if blockers else None
    return PurchaseReadiness(
        step=_BLOCKER_STEP[first] if first else "ready",
        blocker=first,
        kyc_status=kyc.status or "not_started",
        kyc_verified=kyc.is_verified,
        business_status=application.status if application is not None else None,
        business_can_rent=application is not None and application.status == "accepted",
        business_review_note=application.review_note if application is not None else None,
        business_submitted_at=application.submitted_at if application is not None else None,
        client_inr_per_month=price.inr_per_month if price is not None else None,
        review_takes=own_numbers.review_takes(on) if on is not None else None,
        blockers=blockers,
    )


_REFUSALS: Final[dict[str, tuple[str, str]]] = {
    TRIAL_NUMBERS_RULE: (TRIAL_REFUSALS["numbers"][1], ADD_CREDIT_STEP),
    "kyc_not_verified": (
        "Your business has to be verified before a number can be bought in its name.",
        "Finish Verify your business, then come back.",
    ),
    "business_details_not_approved": (
        "Your business details have not been approved for phone numbers yet.",
        "Wait for the approval shown on this page. If they were rejected, contact us.",
    ),
    "number_application_unread": (
        "Your business approval could not be checked just now. Nothing was charged.",
        "Try again in a few minutes.",
    ),
    "number_price_not_attested": (
        "Numbers are not on sale yet.",
        "Contact us.",
    ),
    "number_purchase_not_offered": (
        "Numbers are not on sale yet.",
        "Contact us.",
    ),
}


def _refuse(code: str) -> ProblemError:
    detail, remediation = _REFUSALS[code]
    return ProblemError.business_rule(code, detail, remediation=remediation)


@dataclass(frozen=True, slots=True)
class PurchasedEngineNumber:
    number_id: UUID
    e164: str
    client_inr_per_month: Decimal | None
    attachment: str
    #: True when this request found a purchase an earlier click already finished.
    replayed: bool = False
    #: What became of the client's first month (`RentalOutcome`): `replayed` when an earlier
    #: request already bought it, None when the number is not priced.
    first_period: RentalOutcome | None = None


_PURCHASE_ROW: Final = (
    "SELECT id, status, number_id, refusal_code, vendor_number, engine "
    "FROM engine_number_purchases WHERE tenant_id = :tid AND idempotency_key = :key FOR UPDATE"
)


async def _assert_agent_can_take_it(session: AsyncSession, *, agent_id: UUID | None) -> None:
    """Refuse BEFORE buying a number for an agent it could not answer for: one of another
    client (RLS hides it) or an archived one. After the purchase it would be a number we pay
    for and cannot record."""
    if agent_id is None:
        return
    row = (
        await session.execute(
            text("SELECT status FROM agents WHERE id = :aid AND deleted_at IS NULL"),
            {"aid": agent_id},
        )
    ).first()
    if row is None or row[0] == "archived":
        raise ProblemError.not_found("Agent")


async def _settle(
    tenant_id: UUID, purchase_id: UUID, *, status: str, code: str | None = None
) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                # Only an unfinished purchase is settled: a concurrent press that recorded
                # the number must never be turned into "refused, nothing charged".
                "UPDATE engine_number_purchases SET status = :status, refusal_code = :code, "
                "updated_at = now() WHERE id = :id AND status = 'renting'"
            ),
            {"status": status, "code": code, "id": purchase_id},
        )


async def purchase_engine_number(
    *,
    tenant_id: UUID,
    number: str,
    agent_id: UUID | None,
    direction: NumberDirection,
    idempotency_key: str,
    requested_by: Literal["client", "admin"],
    quoted_inr_per_month: Decimal | None = None,
) -> PurchasedEngineNumber:
    """Buy `number` for the client under its own application, record it, charge the client's
    first month, attach it. Opens its own sessions; holds none across the vendor call.

    `quoted_inr_per_month` is the monthly price the buyer was shown. When given, a new
    purchase is refused before anything is rented unless it is still the attested price:
    a rate an operator changed after the screen loaded is never charged unseen."""
    wanted = digits(number)
    on = clients_buy_on()
    application_read = await refresh_own_application(tenant_id)
    async with tenant_session(tenant_id) as session:
        await assert_account_open(session, tenant_id=tenant_id)
        kyc = await read_kyc(session, tenant_id=tenant_id)
        row = (
            await session.execute(text(_PURCHASE_ROW), {"tid": tenant_id, "key": idempotency_key})
        ).first()
        if row is not None:
            purchase_id, status, number_id, refusal = UUID(str(row[0])), row[1], row[2], row[3]
            if status == "recorded" and number_id is not None:
                e164 = (
                    await session.execute(
                        text("SELECT e164, client_inr_per_month FROM phone_numbers WHERE id = :id"),
                        {"id": number_id},
                    )
                ).first()
                return PurchasedEngineNumber(
                    number_id=UUID(str(number_id)),
                    e164=str(e164[0]) if e164 else f"+{row[4]}",
                    client_inr_per_month=e164[1] if e164 else None,
                    attachment="unchanged",
                    replayed=True,
                    first_period="replayed",
                )
            if status in ("refused", "failed"):
                raise ProblemError.business_rule(
                    str(refusal or "engine_number_purchase_refused"),
                    "This purchase was already refused. Nothing was charged.",
                    remediation="Search again and pick another number.",
                )
            if on is None or str(row[4]) != wanted or row[5] != on:
                raise ProblemError.conflict(
                    "idempotency_key_reused",
                    "This purchase was already started for a different number.",
                    remediation="Reload the page and try again.",
                )
            resumed = True
            lost_race = False
        else:
            readiness = await purchase_readiness(
                session, tenant_id=tenant_id, application_read=application_read
            )
            if readiness.blocker is not None or on is None:
                raise _refuse(readiness.blocker or "number_purchase_not_offered")
            await _assert_agent_can_take_it(session, agent_id=agent_id)
            price = await require_attested_price_inr(session)
            if quoted_inr_per_month is not None and to_paise(quoted_inr_per_month) != to_paise(
                price.inr_per_month
            ):
                raise _price_changed(price.inr_per_month)
            await assert_can_afford(session, tenant_id=tenant_id, amount=price.inr_per_month)
            purchase_id = uuid7()
            # Two first presses of one key both find no row above. ON CONFLICT makes the
            # second wait for the first's row and insert nothing, instead of a unique
            # violation (a 500); it then reads that row like any repeat, below.
            claimed = await session.execute(
                text(
                    "INSERT INTO engine_number_purchases (id, tenant_id, idempotency_key, "
                    "vendor_number, engine, agent_id, direction, status, "
                    "requested_by, created_at, updated_at) VALUES (:id, :tid, :key, :num, "
                    ":engine, :aid, :dir, 'renting', :by, now(), now()) "
                    "ON CONFLICT (tenant_id, idempotency_key) DO NOTHING RETURNING id"
                ),
                {
                    "id": purchase_id,
                    "tid": tenant_id,
                    "key": idempotency_key,
                    "num": wanted,
                    "engine": on,
                    "aid": agent_id,
                    "dir": direction,
                    "by": requested_by,
                },
            )
            lost_race = claimed.first() is None
            resumed = False
    if lost_race:
        # The other press's row is committed now, so this call takes the repeat branch.
        return await purchase_engine_number(
            tenant_id=tenant_id,
            number=number,
            agent_id=agent_id,
            direction=direction,
            idempotency_key=idempotency_key,
            requested_by=requested_by,
            quoted_inr_per_month=quoted_inr_per_month,
        )

    return await _purchase_there(
        on=on,
        tenant_id=tenant_id,
        purchase_id=purchase_id,
        number=wanted,
        agent_id=agent_id,
        direction=direction,
        resumed=resumed,
        kyc=kyc,
    )


async def _purchase_there(
    *,
    on: EngineName,
    tenant_id: UUID,
    purchase_id: UUID,
    number: str,
    agent_id: UUID | None,
    direction: NumberDirection,
    resumed: bool,
    kyc: KycRecord,
) -> PurchasedEngineNumber:
    """The vendor half (`own_numbers.buy_for_client`): settled as refused when
    nothing was bought, left `renting` for the next press when that is unclear."""
    try:
        bought = await own_numbers.buy_for_client(
            on=on,
            tenant_id=tenant_id,
            purchase_id=purchase_id,
            number=number,
            agent_id=agent_id,
            direction=direction,
            resumed=resumed,
            kyc=kyc,
        )
    except own_numbers.NotBoughtError as refused:
        if (done := await _recorded_meanwhile(tenant_id, purchase_id)) is not None:
            return done
        await _settle(tenant_id, purchase_id, status="refused", code=refused.problem.code)
        log.info(
            "engine_number_purchase_refused",
            extra={"tenant_id": str(tenant_id), "code": refused.problem.code},
        )
        raise refused.problem from refused
    except ProblemError as exc:
        if (done := await _recorded_meanwhile(tenant_id, purchase_id)) is not None:
            return done
        log.error(
            "engine_number_purchase_unfinished",
            extra={"tenant_id": str(tenant_id), "purchase_id": str(purchase_id), "code": exc.code},
        )
        raise _unconfirmed() from exc
    log.info(
        "engine_number_purchased",
        extra={"tenant_id": str(tenant_id), "number_id": str(bought.number_id), "engine": on},
    )
    return PurchasedEngineNumber(
        number_id=bought.number_id,
        e164=bought.e164,
        client_inr_per_month=bought.client_inr_per_month,
        # The number is routed by recording it (`agents/service.provision_number`).
        attachment="applied" if agent_id is not None else "not_applicable",
        first_period=bought.first_period,
    )


async def _recorded_meanwhile(tenant_id: UUID, purchase_id: UUID) -> PurchasedEngineNumber | None:
    """A failed press of a purchase another press of it has just recorded answers with that
    number: both presses of one purchase see the one number."""
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT n.id, n.e164, n.client_inr_per_month FROM engine_number_purchases p "
                    "JOIN phone_numbers n ON n.id = p.number_id "
                    "WHERE p.id = :id AND p.status = 'recorded'"
                ),
                {"id": purchase_id},
            )
        ).first()
    if row is None:
        return None
    return PurchasedEngineNumber(
        number_id=UUID(str(row[0])),
        e164=str(row[1]),
        client_inr_per_month=row[2],
        attachment="unchanged",
        replayed=True,
        first_period="replayed",
    )


def _price_changed(now_inr: Decimal) -> ProblemError:
    return ProblemError.conflict(
        "number_price_changed",
        f"The monthly price of a number is now {display_inr(now_inr)}, not the price "
        "you were shown. Nothing has been charged.",
        remediation="Check the new price and press Buy again.",
    )


def _unconfirmed() -> ProblemError:
    return ProblemError(
        kind="dependency",
        code="engine_number_purchase_unconfirmed",
        title="We could not confirm the purchase",
        detail=(
            "The voice platform did not answer clearly. Nothing has been charged to you. "
            "Press Buy again: the same request will finish the purchase or tell you it did "
            "not happen, and never buys a second number."
        ),
        remediation="Press Buy again.",
    )


async def release_engine_number(
    session: AsyncSession, *, tenant_id: UUID, number_id: UUID, knowingly: bool = False
) -> bool:
    """Give a number the client bought itself back for good, and stop our rental.
    True when it was released now, False when it already was. In the caller's tenant session.

    A number an operator gave the client from our account stays an operator's to take back
    (`admin/number_routes.release_number`), so it is not found here."""
    released = await own_numbers.release_for_client(
        session, number_id=number_id, knowingly=knowingly
    )
    if released:
        log.info(
            "engine_number_released",
            extra={"tenant_id": str(tenant_id), "number_id": str(number_id)},
        )
    return released


__all__ = [
    "PurchaseReadiness",
    "PurchaseStep",
    "PurchasedEngineNumber",
    "clients_buy_numbers",
    "purchase_engine_number",
    "purchase_readiness",
    "refresh_own_application",
    "release_engine_number",
]
