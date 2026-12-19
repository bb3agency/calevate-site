"""A client buying its own number on the engine in use (D-1097, D-1134): the vendor half of the
purchase flow.

The flow, its gates and its money order are `engine_number_purchase`'s; this module is what asks
the account numbers are sold on: Bolna, or our own loop's Plivo account. Vendor facts are from
`bolna-findings/snapshots/2026-12-02/pages/docs/` and Plivo's `numbers/phone-numbers.md`,
`numbers/compliance.md` and `numbers/india-kyc-platform-partners.md` (read 19 Dec 2026).

IN THE BUSINESS'S OWN NAME. Both sell an Indian number only under an accepted application in the
name of the business it is for, and both may hold several, so each client has its own and its
number is bought under that one, never under another client's or ours. Bolna's needs the legal
name, the GST number and the CIN and GST certificates, and is reviewed "within 12-24 business
hours" (`compliance-application/introduction.md`, `how-to-submit-guide.md`). Plivo's needs one of
a GST, incorporation or Udyam certificate, usually takes about 5 minutes, and is filed for the
client's own sub-account, which its number is then bought into (D-1126).

THE APPLICATION IS THE ONE EVERY ACCOUNT KEEPS (D-1117): `number_applications`. Plivo's files
itself (`papers_by_itself`) and Plivo says when it is decided. Bolna's is sent by our team from
New numbers (`new_number_papers.send_papers`); one an operator made in Bolna's console is found
by the business's GST number and recorded the first time it is looked for, and until it is
accepted every screen that shows it asks Bolna again first (`refresh_application`, before the
screen's own session opens).

WHOSE NUMBER A HELD ONE IS. One account of ours holds every client's numbers, so a number it holds
is this client's only when this purchase asked for it (`buy_sent_at`), and on Plivo only when it
is in the client's own sub-account too.

OUR COST is the monthly price in the account's search, read again at purchase, never taken from
the browser. What Plivo's figure is in is not stated (`carriers.rent_currency`), so it is kept in
the dollar column only once an operator confirmed dollars; that number's rent is metered at the
figure an operator attests. What the CLIENT pays is the operator-attested rupee price
(`number_pricing`), never either.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.carrier import ENGINE_NUMBER_PROVIDER
from whyb_shared.config import EngineName
from whyb_shared.engine import AvailableNumber

from apps.api.agents.models import series_for_e164
from apps.api.billing.number_rental import RentalOutcome
from apps.api.campaigns import new_numbers, number_accounts, number_supply
from apps.api.campaigns.new_number_papers import refresh_unaccepted
from apps.api.campaigns.new_numbers import read_application
from apps.api.campaigns.number_accounts import clients_buy_on
from apps.api.campaigns.number_catalog import NumberDirection
from apps.api.campaigns.provisioning import PURCHASABLE_SERIES
from apps.api.compliance.kyc import KycRecord, read_kyc
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.db.session import tenant_session
from apps.api.engine import acting_on, engine_named
from apps.api.engine.carrier_refusals import (
    ACCOUNT_MISSING,
    NUMBER_NOT_ACTIVE,
    NUMBER_TIED_TO_ACCOUNT,
    PAPERS_OTHER_ACCOUNT,
)
from apps.api.engine.carriers import on_our_plivo, rent_currency
from apps.api.engine.number_papers import papers_account
from apps.api.engine.number_shapes import (
    AvailableCity,
    AvailableEngineNumber,
    AvailablePage,
    digits,
)
from apps.api.engine.vendor_http import EngineRejectedError

log = get_logger(__name__)

#: The country a client's number is bought in: our clients are Indian businesses.
COUNTRY: Final = "IN"

#: What a client is shown of one search.
SHOWN_MAX: Final = 50
#: How many numbers on sale are read for one search. Plivo lists 20 a page ("Maximum 20"), so
#: this is at most ten requests; Bolna's search names no page size and answers everything.
READ_MAX: Final = 200

#: A number the search places in no region is listed under this name.
NO_REGION: Final = "Other areas"

#: Where the client's application stands: the account's three review states, `none` (nothing
#: filed yet), `needs_gst` (Bolna only: the record has no GSTIN, so none can be made) and
#: `unknown` (the account could not be read just now).
ApplicationStatus = Literal["none", "needs_gst", "submitted", "accepted", "rejected", "unknown"]
#: How long the review usually takes: Plivo's is "automated and usually takes about 5 minutes"
#: (`numbers/india-kyc-platform-partners.md`), Bolna's "12-24 business hours".
ReviewTakes = Literal["minutes", "a_day"]


@dataclass(frozen=True, slots=True)
class ClientApplication:
    status: ApplicationStatus
    #: The account's id of the application, quoted when buying; set only once accepted.
    ref: str | None = None
    review_note: str | None = None
    submitted_at: datetime | None = None


def review_takes(on: EngineName) -> ReviewTakes:
    return "minutes" if on == "pipecat" else "a_day"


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


def _lacks_gstin(on: EngineName, kyc: KycRecord) -> bool:
    """Bolna takes no application without a GST number; Plivo takes any one certificate."""
    return on == "bolna" and not (kyc.gst_registered and "".join((kyc.gstin or "").split()))


async def refresh_application(tenant_id: UUID) -> bool:
    """Read the client's application again while it is not accepted, before the caller opens its
    own session, from an account that says nothing by itself when it decides
    (`new_number_papers.refresh_unaccepted`). False when it could not be read; nothing is asked
    before the business is verified and could have one."""
    on = clients_buy_on()
    if on is None:
        return True
    async with tenant_session(tenant_id) as session:
        kyc = await read_kyc(session, tenant_id=tenant_id)
    if not kyc.is_verified or _lacks_gstin(on, kyc):
        return True
    try:
        await refresh_unaccepted(tenant_id, engine=on)
    except ProblemError as exc:
        log.warning("number_application_unread", extra={"code": exc.code})
        return False
    return True


async def client_application(
    session: AsyncSession, tenant_id: UUID, kyc: KycRecord, *, on: EngineName, read: bool = True
) -> ClientApplication:
    """The client's own application on `on`'s account as recorded, in the caller's session.
    `read` is False when the `refresh_application` just before could not reach the account: with
    nothing recorded that is `unknown`, never `none`, so nobody files a second one."""
    if _lacks_gstin(on, kyc):
        return ClientApplication(status="needs_gst")
    account = papers_account(on)
    recorded = await read_application(session, tenant_id=tenant_id, account=account)
    if recorded is None:
        return ClientApplication(status="none" if read else "unknown")
    if recorded.status == "rejected" and recorded.filed_by == "itself" and recorded.ref is None:
        # Never filed: our own sending was refused, which is ours to put right.
        return ClientApplication(status="none")
    status = _SHOWN[recorded.status]
    return ClientApplication(
        status=status,
        ref=recorded.ref if status == "accepted" else None,
        # Plivo's reasons name it (D-679), so they stay on New numbers; the client is asked for
        # a fresh certificate in our words (`new_number_papers.FRESH_CERTIFICATE_NOTE`).
        review_note=recorded.note if recorded.status == "rejected" and on == "bolna" else None,
        submitted_at=recorded.sent_at if status in ("submitted", "rejected") else None,
    )


async def _offers(on: EngineName, *, starting: str | None = None) -> list[AvailableNumber]:
    """Numbers on sale now. `starting`: the digits after the country code to look for, which is
    Plivo's `pattern` ("`415` returns numbers starting with 1415"); Bolna's is a "3-character
    prefix" and its search answers everything, so it is never sent one."""
    return await number_supply.search_numbers(
        engine_named(on),
        country=COUNTRY,
        pattern=starting if on == "pipecat" else None,
        provider=None,
        most=READ_MAX,
    )


def _region(offer: AvailableNumber) -> str:
    """The place as a person writes it: Plivo's are in capitals."""
    region = offer.region or NO_REGION
    return region.title() if region.isupper() else region


def _selling() -> EngineName:
    on = clients_buy_on()
    if on is None:
        raise ProblemError.not_found("Number purchase")
    return on


async def available_cities() -> list[AvailableCity]:
    """The regions the search has numbers in now, with how many it listed in each."""
    counts: dict[str, int] = {}
    for offer in await _offers(_selling()):
        counts[_region(offer)] = counts.get(_region(offer), 0) + 1
    return [AvailableCity(name=name, available=n) for name, n in sorted(counts.items())]


async def search_available(*, city: str | None, pattern: str | None) -> AvailablePage:
    """Numbers in `city` containing `pattern`. Neither account searches for "digits it
    contains", so the digits are matched here over what it lists. On Plivo the numbers starting
    with them are asked for as well, because its list is read only up to `READ_MAX`."""
    on = _selling()
    listed = await _offers(on)
    if pattern and on == "pipecat":
        listed = [*await _offers(on, starting=pattern), *listed]
    found = {
        digits(offer.e164): AvailableEngineNumber(
            number=digits(offer.e164),
            e164=offer.e164,
            city=_region(offer),
            vendor_monthly_inr=None,
        )
        for offer in listed
        if (city is None or _region(offer) == city)
        and (not pattern or pattern in digits(offer.e164))
    }
    return AvailablePage(numbers=list(found.values())[:SHOWN_MAX], next_cursor=None)


async def _offer_of(on: EngineName, e164: str) -> AvailableNumber | None:
    """This number, if it is still on sale, with its price now: asked for by its own digits, then
    looked for in the list it was picked from, because Plivo's page shows `pattern` with an area
    code only and does not say a whole number may be sent."""
    wanted = digits(e164)
    tries = (wanted.removeprefix("91")[:10], None) if on == "pipecat" else (None,)
    for starting in tries:
        for offer in await _offers(on, starting=starting):
            if digits(offer.e164) == wanted:
                return offer
    return None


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


#: `elsewhere`: held, but not in the sub-account this client's purchase buys into.
_Held = Literal["here", "elsewhere", "nowhere"]


async def _held(on: EngineName, e164: str, *, account_ref: str | None) -> _Held:
    """Does our account hold `e164` now, and where this client's purchase would have put it
    (`account_ref`, its own sub-account at Plivo)? Plivo is asked for the one number: its list is
    read one client's sub-account at a time."""
    if on == "pipecat":
        ours = await on_our_plivo(e164)
        if ours is None:
            return "nowhere"
        return "here" if ours.account_ref == account_ref else "elsewhere"
    listed = await engine_named(on).list_engine_numbers()
    return "here" if any(digits(n.e164) == digits(e164) for n in listed) else "nowhere"


#: Recording a held number refused because it is already somebody else's.
_SOMEBODY_ELSES: Final = frozenset(
    {"number_taken", "engine_number_is_platform_line", NUMBER_TIED_TO_ACCOUNT}
)
#: Refusals of the purchase itself that are worded for an operator. The client is told only that
#: the number could not be bought, and nothing charged.
_OPERATORS_WORDS: Final = frozenset(
    {ACCOUNT_MISSING, NUMBER_NOT_ACTIVE, NUMBER_TIED_TO_ACCOUNT, PAPERS_OTHER_ACCOUNT}
)

_RECORDED_SQL: Final = (
    "UPDATE engine_number_purchases SET status = 'recorded', number_id = :nid, "
    "updated_at = now() WHERE id = :id"
)


async def buy_for_client(
    *,
    on: EngineName,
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

    One account of ours holds every client's numbers, so a number it holds is this purchase's
    only when this purchase asked for it (`buy_sent_at`, committed before the request) and it is
    where this client's are bought; otherwise it is somebody else's."""
    engine = engine_named(on)
    provider = ENGINE_NUMBER_PROVIDER[on]
    e164 = f"+{digits(number)}"
    series = series_for_e164(e164) or PURCHASABLE_SERIES
    asked_before = resumed and await _buy_sent(tenant_id, purchase_id)
    async with tenant_session(tenant_id) as session:
        # Whatever its state now: a number bought while it was accepted is still in there.
        filed = await read_application(session, tenant_id=tenant_id, account=papers_account(on))
    own_account = filed.account_ref if filed is not None else None
    with acting_on(on):
        held = await _held(on, e164, account_ref=own_account)
        if held != "nowhere":
            if not asked_before or held == "elsewhere":
                raise NotBoughtError(_gone())
            try:
                async with tenant_session(tenant_id) as session:
                    recorded = await number_accounts.record_held_number(
                        session,
                        tenant_id=tenant_id,
                        provider=provider,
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
        # Read again by `purchase_engine_number` before its readiness check.
        async with tenant_session(tenant_id) as session:
            application = await client_application(session, tenant_id, kyc, on=on)
        if application.ref is None:
            raise NotBoughtError(
                ProblemError.business_rule(
                    "business_details_not_approved",
                    "Your business details have not been approved for phone numbers yet.",
                    remediation="Wait for the approval shown on this page.",
                )
            )
        offer = await _offer_of(on, e164)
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
                    rent_in_dollars=rent_currency(on) == "USD",
                )
                # Before the price, so a number standing in for one on another platform is
                # charged one rent (`billing/number_rental.covered_by_old_number`).
                await new_numbers.given(
                    session, tenant_id=tenant_id, number_id=bought.number_id, engine=on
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
            worded_for_us = exc.code in _OPERATORS_WORDS
            # A number held after the account refused this press is ours only if an earlier press
            # asked for it; any failure after it sold the number leaves it ours to read back. One
            # it sold and will not switch on is given back (`PlivoCarrier.buy`), never read back.
            may_be_ours = exc.code != NUMBER_NOT_ACTIVE and (asked_before or not vendor_refused)
            if unclear or (
                may_be_ours and await _held(on, e164, account_ref=own_account) == "here"
            ):
                raise
            if worded_for_us:
                log.warning(
                    "engine_number_purchase_refused_there",
                    extra={"tenant_id": str(tenant_id), "code": exc.code},
                )
            raise NotBoughtError(
                _refused() if worded_for_us or isinstance(exc, EngineRejectedError) else exc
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
    "SELECT number_id, engine FROM engine_number_purchases "
    "WHERE engine IN ('bolna', 'pipecat') AND status = 'recorded' AND number_id IS NOT NULL"
)


async def bought_by_client(session: AsyncSession) -> dict[UUID, EngineName]:
    """The numbers this client bought itself, and the engine each was bought on: the ones it may
    give up. A number an operator gave it from our account stays an operator's to take back. In
    the tenant's session."""
    rows = (await session.execute(text(_BOUGHT_HERE_SQL))).all()
    return {UUID(str(number_id)): engine for number_id, engine in rows}


async def release_for_client(
    session: AsyncSession, *, number_id: UUID, knowingly: bool = False
) -> bool:
    """Give a number the client bought back to the account it was bought on and stop its rent,
    whichever engine is in use now. True when released now, False when it already was. In the
    tenant's session. `knowingly` goes past the last-number rule
    (`last_number.refuse_last_number`) only for a caller allowed to."""
    on = (await bought_by_client(session)).get(number_id)
    if on is None:
        raise ProblemError.not_found("Number")
    released_at = (
        await session.execute(
            text("SELECT released_at FROM phone_numbers WHERE id = :id FOR UPDATE"),
            {"id": number_id},
        )
    ).scalar()
    if released_at is not None:
        return False
    with acting_on(on):
        await number_supply.release_number(
            session, engine_named(on), number_id=number_id, knowingly=knowingly
        )
    return True


__all__ = [
    "ApplicationStatus",
    "BoughtForClient",
    "ClientApplication",
    "NotBoughtError",
    "ReviewTakes",
    "available_cities",
    "bought_by_client",
    "buy_for_client",
    "client_application",
    "refresh_application",
    "release_for_client",
    "review_takes",
    "search_available",
]
