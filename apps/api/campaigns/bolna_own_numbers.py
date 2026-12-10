"""A client buying its own number on Bolna (D-1097): the vendor half of the purchase flow.

The flow, its gates and its money order are `engine_number_purchase`'s; this module is what
talks to Bolna. Vendor facts are from `bolna-findings/snapshots/2026-12-02/pages/docs/`, read
2 Dec 2026.

IN THE BUSINESS'S OWN NAME. Bolna sells an Indian number only under an accepted compliance
application: the business's legal name, its GST number and its CIN and GST certificates, PDFs
of at most 10 MB, reviewed "within 12-24 business hours" and answered `submitted`, `accepted`
or `rejected` (`compliance-application/introduction.md`, `how-to-submit-guide.md`,
`api-reference/compliance/create.md`, `get.md`). An account may hold several, and a purchase
names the one it is made under (`api-reference/phone-numbers/buy.md`,
`compliance_application_id`). So each client has its own, and its number is bought under
that one, never under another client's or ours.

THE APPLICATION IS THE ONE EVERY ACCOUNT KEEPS (D-1117): `number_applications`, account
`bolna`, filed from New numbers (`new_number_papers.send_papers`) or recorded there by hand. One
an operator made in Bolna's console is found by the business's GST number and recorded the first
time it is looked for (`new_number_papers.check_papers`), so nobody files twice. Until it is
accepted, every screen that shows it asks Bolna again first (`refresh_application`, before the
screen's own session opens), so "waiting for approval" is Bolna's own answer.

WHO SENDS IT. Our team: Bolna wants a CIN certificate and a GST certificate, and the client's
screen only says it is with us.

OUR COST is the number's monthly price in Bolna's search, "Price of the number in USD"
(`phone-numbers/search.md`), read again at purchase, never taken from the browser. What the
CLIENT pays is the operator-attested rupee price (`number_pricing`), never that figure.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Final, Literal
from uuid import UUID

from calevate_shared.engine import AvailableNumber, VoiceEngine
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.models import series_for_e164
from apps.api.billing.number_rental import RentalOutcome
from apps.api.campaigns import new_numbers, number_accounts, number_supply
from apps.api.campaigns.new_number_papers import refresh_unaccepted
from apps.api.campaigns.new_numbers import read_application
from apps.api.campaigns.number_catalog import NumberDirection
from apps.api.campaigns.provisioning import PURCHASABLE_SERIES, number_purchase_available
from apps.api.compliance.kyc import KycRecord, read_kyc
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.db.session import tenant_session
from apps.api.engine import acting_engine_name, acting_on, engine_named
from apps.api.engine.hosted_platform import number_buying_place
from apps.api.engine.number_shapes import (
    AvailableCity,
    AvailableEngineNumber,
    AvailablePage,
    digits,
)
from apps.api.engine.vendor_http import EngineRejectedError

log = get_logger(__name__)

BOLNA: Final = "bolna"

#: The country a client's number is bought in. Bolna sells US and Indian numbers
#: (`phone-numbers/search.md`); our clients are Indian businesses.
COUNTRY: Final = "IN"

#: Bolna's search names no page size (`phone-numbers/search.md`), so what a client is shown is
#: bounded here.
SHOWN_MAX: Final = 50

#: A number Bolna's search places in no region is listed under this name.
NO_REGION: Final = "Other areas"

#: Where the client's application stands: Bolna's three review states, `none` (no application
#: for its GSTIN yet), `needs_gst` (its record has no GSTIN, so none can be made) and
#: `unknown` (Bolna could not be read just now).
ApplicationStatus = Literal["none", "needs_gst", "submitted", "accepted", "rejected", "unknown"]


@dataclass(frozen=True, slots=True)
class ClientApplication:
    status: ApplicationStatus
    #: Bolna's id of the application, quoted when buying; set only once accepted.
    ref: str | None = None
    review_note: str | None = None
    submitted_at: datetime | None = None


def on_bolna() -> bool:
    return acting_engine_name() == BOLNA


def clients_buy_on_bolna() -> bool:
    """Does Bolna sell numbers through its API on this deployment (not on a SIP trunk), and may
    we buy them (`provisioning.number_purchase_available`)? Reads no vendor."""
    return on_bolna() and number_buying_place(BOLNA) is None and number_purchase_available()


def _engine() -> VoiceEngine:
    return engine_named(BOLNA)


#: Our states of an application, as the client's screen names them. A suspension stops a
#: purchase like a rejection; a lapsed one has to be filed again.
_SHOWN: Final[dict[str, ApplicationStatus]] = {
    "none": "none",
    "sending": "submitted",
    "submitted": "submitted",
    "accepted": "accepted",
    "rejected": "rejected",
    "suspended": "rejected",
    "expired": "none",
    "unknown": "unknown",
}


def _has_gstin(kyc: KycRecord) -> bool:
    return bool(kyc.gst_registered and "".join((kyc.gstin or "").split()))


async def refresh_application(tenant_id: UUID) -> bool:
    """Read the client's application again from Bolna while it is not accepted, before the
    caller opens its own session (`new_number_papers.refresh_unaccepted`). False when Bolna
    could not be read; nothing is asked before the business is verified with a GSTIN."""
    if not clients_buy_on_bolna():
        return True
    async with tenant_session(tenant_id) as session:
        kyc = await read_kyc(session, tenant_id=tenant_id)
    if not (kyc.is_verified and _has_gstin(kyc)):
        return True
    try:
        await refresh_unaccepted(tenant_id, engine=BOLNA)
    except ProblemError as exc:
        log.warning("number_application_unread", extra={"code": exc.code})
        return False
    return True


async def client_application(
    session: AsyncSession, tenant_id: UUID, kyc: KycRecord, *, read: bool = True
) -> ClientApplication:
    """The client's own application on Bolna as recorded, in the caller's session. `read` is
    False when the `refresh_application` just before could not reach Bolna: with nothing
    recorded that is `unknown`, never `none`, so nobody files a second one."""
    if not _has_gstin(kyc):
        return ClientApplication(status="needs_gst")
    recorded = await read_application(session, tenant_id=tenant_id, account=BOLNA)
    if recorded is None:
        return ClientApplication(status="none" if read else "unknown")
    status = _SHOWN[recorded.status]
    return ClientApplication(
        status=status,
        ref=recorded.ref if status == "accepted" else None,
        review_note=recorded.note if recorded.status == "rejected" else None,
        submitted_at=recorded.sent_at if status in ("submitted", "rejected") else None,
    )


async def _offers() -> list[AvailableNumber]:
    return await number_supply.search_numbers(
        _engine(), country=COUNTRY, pattern=None, provider=None
    )


def _region(offer: AvailableNumber) -> str:
    return offer.region or NO_REGION


async def available_cities() -> list[AvailableCity]:
    """The regions Bolna's search has numbers in now, with how many it listed in each."""
    counts: dict[str, int] = {}
    for offer in await _offers():
        counts[_region(offer)] = counts.get(_region(offer), 0) + 1
    return [AvailableCity(name=name, available=n) for name, n in sorted(counts.items())]


async def search_available(*, city: str | None, pattern: str | None) -> AvailablePage:
    """Numbers in `city` containing `pattern`. Bolna's own `pattern` is a "3-character
    prefix" (`phone-numbers/search.md`), not "digits it contains", so the digits are matched
    here; it pages nothing, so neither does this."""
    found = [
        AvailableEngineNumber(
            number=digits(offer.e164),
            e164=offer.e164,
            city=_region(offer),
            vendor_monthly_inr=None,
        )
        for offer in await _offers()
        if (city is None or _region(offer) == city)
        and (not pattern or pattern in digits(offer.e164))
    ]
    return AvailablePage(numbers=found[:SHOWN_MAX], next_cursor=None)


@dataclass(frozen=True, slots=True)
class BoughtForClient:
    number_id: UUID
    e164: str
    client_inr_per_month: Decimal | None
    first_period: RentalOutcome | None


class NotBoughtError(Exception):
    """Nothing was bought and nothing charged; `problem` says why, in the client's words."""

    def __init__(self, problem: ProblemError) -> None:
        super().__init__(problem.code)
        self.problem = problem


def _gone() -> ProblemError:
    return ProblemError.business_rule(
        "engine_number_unavailable",
        "That number could not be bought: somebody else holds it now. Nothing was charged.",
        remediation="Search again and pick another number.",
    )


def _refused() -> ProblemError:
    return ProblemError.business_rule(
        "engine_number_purchase_refused",
        "The number could not be bought. Nothing was charged.",
        remediation="Search again and pick another number. If it keeps failing, contact us.",
    )


async def _held(engine: VoiceEngine, e164: str) -> bool:
    """Does our Bolna account hold `e164` now (`phone-numbers/get_all.md`)?"""
    return any(digits(n.e164) == digits(e164) for n in await engine.list_engine_numbers())


#: Recording a held number refused because it is already somebody else's.
_SOMEBODY_ELSES: Final = frozenset({"number_taken", "engine_number_is_platform_line"})

_RECORDED_SQL: Final = (
    "UPDATE engine_number_purchases SET status = 'recorded', number_id = :nid, "
    "updated_at = now() WHERE id = :id"
)


async def buy_for_client(
    *,
    tenant_id: UUID,
    purchase_id: UUID,
    number: str,
    agent_id: UUID | None,
    direction: NumberDirection,
    resumed: bool,
    kyc: KycRecord,
) -> BoughtForClient:
    """Buy `number` for the client under its own application, record it and collect its first
    month, in one transaction; or record it if an earlier press of this purchase already bought
    it. Raises `NotBoughtError` when nothing was bought. Any other failure leaves the purchase to be
    finished by pressing Buy again, which reads the number back before buying.

    One Bolna account holds every client's numbers, so a number it holds is this purchase's
    only when this purchase asked Bolna for it (`buy_sent_at`, committed before the request);
    otherwise it is somebody else's."""
    engine = _engine()
    e164 = f"+{digits(number)}"
    series = series_for_e164(e164) or PURCHASABLE_SERIES
    asked_before = resumed and await _buy_sent(tenant_id, purchase_id)
    with acting_on(BOLNA):
        if await _held(engine, e164):
            if not asked_before:
                raise NotBoughtError(_gone())
            try:
                async with tenant_session(tenant_id) as session:
                    recorded = await number_accounts.record_held_number(
                        session,
                        tenant_id=tenant_id,
                        provider=BOLNA,
                        e164=e164,
                        series=series,
                        direction=direction,
                        agent_id=agent_id,
                        purpose=None,
                        under_own_application=True,
                    )
                    await session.execute(
                        text(_RECORDED_SQL), {"nid": recorded.number_id, "id": purchase_id}
                    )
            except ProblemError as exc:
                if exc.code in _SOMEBODY_ELSES:
                    raise NotBoughtError(_gone()) from exc
                raise
            return _bought(recorded.number_id, e164, recorded.price)
        # Read again from Bolna by `purchase_engine_number` before its readiness check.
        async with tenant_session(tenant_id) as session:
            application = await client_application(session, tenant_id, kyc)
        if application.ref is None:
            raise NotBoughtError(
                ProblemError.business_rule(
                    "business_details_not_approved",
                    "Your business details have not been approved for phone numbers yet.",
                    remediation="Wait for the approval shown on this page.",
                )
            )
        offer = next((o for o in await _offers() if digits(o.e164) == digits(e164)), None)
        if offer is None or offer.monthly_price_usd is None or offer.monthly_price_usd <= 0:
            raise NotBoughtError(_gone())
        await _mark_buy_sent(tenant_id, purchase_id)
        try:
            async with tenant_session(tenant_id) as session:
                bought = await number_supply.buy_number(
                    session,
                    engine,
                    tenant_id=tenant_id,
                    e164=offer.e164,
                    country=COUNTRY,
                    provider=offer.provider,
                    monthly_rental_usd=offer.monthly_price_usd,
                    agent_id=agent_id,
                    purpose=None,
                    direction=direction,
                    application_ref=application.ref,
                )
                # Before the price, so a number standing in for one on another platform is
                # charged one rent (`billing/number_rental.covered_by_old_number`).
                await new_numbers.given(
                    session, tenant_id=tenant_id, number_id=bought.number_id, engine=BOLNA
                )
                price = await number_accounts.price_from_today(
                    session, tenant_id=tenant_id, number_id=bought.number_id
                )
                await session.execute(
                    text(_RECORDED_SQL), {"nid": bought.number_id, "id": purchase_id}
                )
        except ProblemError as exc:
            vendor_refused = isinstance(exc, EngineRejectedError) and exc.request_refused
            unclear = isinstance(exc, EngineRejectedError) and not vendor_refused
            # A number held after Bolna refused this press is ours only if an earlier press
            # asked for it; any failure after Bolna sold it leaves it ours to read back.
            if unclear or ((asked_before or not vendor_refused) and await _held(engine, e164)):
                raise
            raise NotBoughtError(
                _refused() if isinstance(exc, EngineRejectedError) else exc
            ) from exc
    return _bought(bought.number_id, bought.e164, price)


async def _buy_sent(tenant_id: UUID, purchase_id: UUID) -> bool:
    async with tenant_session(tenant_id) as session:
        sent = await session.scalar(
            text("SELECT buy_sent_at FROM engine_number_purchases WHERE id = :id"),
            {"id": purchase_id},
        )
    return sent is not None


async def _mark_buy_sent(tenant_id: UUID, purchase_id: UUID) -> None:
    """Committed before the buy request, so a lost answer leaves the mark behind."""
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE engine_number_purchases SET buy_sent_at = coalesce(buy_sent_at, now()), "
                "updated_at = now() WHERE id = :id"
            ),
            {"id": purchase_id},
        )


def _bought(
    number_id: UUID, e164: str, price: number_accounts.ClientPrice | None
) -> BoughtForClient:
    return BoughtForClient(
        number_id=number_id,
        e164=e164,
        client_inr_per_month=price.inr_per_month if price is not None else None,
        first_period=price.first_period if price is not None else None,
    )


_BOUGHT_HERE_SQL: Final = (
    "SELECT number_id FROM engine_number_purchases WHERE engine = 'bolna' "
    "AND status = 'recorded' AND number_id IS NOT NULL"
)


async def bought_by_client(session: AsyncSession) -> frozenset[UUID]:
    """The numbers this client bought on Bolna itself: the ones it may give up. A number an
    operator gave it from our account stays an operator's to take back. In the tenant's
    session."""
    rows = (await session.execute(text(_BOUGHT_HERE_SQL))).scalars()
    return frozenset(UUID(str(r)) for r in rows)


async def release_for_client(
    session: AsyncSession, *, number_id: UUID, knowingly: bool = False
) -> bool:
    """Give a number the client bought on Bolna back to Bolna and stop its rent. True when
    released now, False when it already was. In the tenant's session. `knowingly` goes past
    the last-number rule (`last_number.refuse_last_number`) only for a caller allowed to."""
    if number_id not in await bought_by_client(session):
        raise ProblemError.not_found("Number")
    released_at = (
        await session.execute(
            text("SELECT released_at FROM phone_numbers WHERE id = :id FOR UPDATE"),
            {"id": number_id},
        )
    ).scalar()
    if released_at is not None:
        return False
    with acting_on(BOLNA):
        await number_supply.release_number(
            session, _engine(), number_id=number_id, knowingly=knowingly
        )
    return True


__all__ = [
    "BOLNA",
    "ApplicationStatus",
    "BoughtForClient",
    "ClientApplication",
    "NotBoughtError",
    "available_cities",
    "bought_by_client",
    "buy_for_client",
    "client_application",
    "clients_buy_on_bolna",
    "on_bolna",
    "release_for_client",
    "search_available",
]
