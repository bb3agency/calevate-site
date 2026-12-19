"""The operator's surface for a phone number we BUY — search, buy, link, release (D-537).

**ITS OWN PREFIX, `/v1/admin/numbers`, RATHER THAN A PATH UNDER `admin_router`.** That
router owns `/v1/admin/tenants/{tenant_id}`, which would swallow a literal `/numbers`
segment on the search route — the same reason `holds_routes` and `operator_routes` have
their own prefixes. The tenant-scoped operations still carry the tenant in their path,
here, under this prefix.

**ADMIN REALM ONLY, AND THAT IS THE PRODUCT DECISION, NOT A PERMISSION DETAIL.** Buying a
number is Model A, and the playbook names "we provision the number for self-serve" as the
unsafe shape specifically (`docs/legal/LEGAL-OPS-PLAYBOOK.md:621`). What the founder
adopted is an operator-led supply arranged during onboarding, so the buy button exists in
exactly one console and a client token cannot reach it even holding the permission —
`realm="admin"` is a separate credential domain.

**EVERY ROUTE ASKS `assert_number_supply_authorized()` THROUGH THE SERVICE, INCLUDING
SEARCH.** The gate is the founder's own condition on this decision, sequenced rather than
waived: no written VNO/reseller status is recorded, so nothing here works yet, and it
refuses with a named problem rather than a 404. See `campaigns/provisioning.py`.

**THE AUDIT ROW IS PART OF THE OPERATION, NOT A DECORATION.** A purchase spends the
business's money on a recurring commitment and a release cancels a client's contact point;
both are written to `audit_log` in the same request, with the number's ROW id and never
its E.164 (hard rule 6).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from decimal import Decimal
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.carrier import (
    ENGINE_NUMBER_PROVIDER,
    RecordableNumberProvider,
    engine_holding,
)
from whyb_shared.config import EngineName
from whyb_shared.engine import VoiceEngine

from apps.api.admin import service
from apps.api.agents import service as agents_service
from apps.api.agents.models import number_on_hold_sql, series_for_e164
from apps.api.billing.number_rental import RentalOutcome
from apps.api.campaigns import (
    engine_numbers,
    new_number_papers,
    new_numbers,
    number_accounts,
    number_supply,
)
from apps.api.campaigns.last_number import last_number_confirmation
from apps.api.campaigns.number_catalog import NumberDirection
from apps.api.compliance.audit import write_audit
from apps.api.core.auth import client_request_ip, record_admin_tenant_read, requires
from apps.api.core.context import Principal
from apps.api.core.deps import admin_db
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.rbac import permission_meta
from apps.api.core.settings import get_settings
from apps.api.core.stepup import StepUpGate
from apps.api.core.vendor_money import Currency
from apps.api.db.session import tenant_session
from apps.api.engine import acting_on, get_engine, known_engine
from apps.api.engine.carriers import rent_currency, rent_in_rupees
from apps.api.engine.hosted_platform import engine_platform_label
from apps.api.engine.number_shapes import digits

router = APIRouter(prefix="/v1/admin/numbers", tags=["admin"])

# `Annotated` aliases rather than `Depends(...)` defaults: B008 is waived only for
# `**/routes.py`, and this module is `number_routes.py`.
log = get_logger(__name__)

AdminSession = Annotated[AsyncSession, Depends(admin_db)]
NumberOperator = Annotated[Principal, Depends(requires("admin:tenants", realm="admin"))]


#: The step-up strings for this router's writes (D-731), each bound to the tenant and, for a
#: release, to the number: buying and releasing move money and a client's phone line.
def buy_number_confirmation(tenant_id: UUID) -> str:
    return f"buy_number:{tenant_id}"


def release_number_confirmation(tenant_id: UUID, number_id: UUID) -> str:
    return f"release_number:{tenant_id}:{number_id}"


def release_confirmation(
    given: str | None,
    tenant_id: UUID,
    number_id: UUID,
    usual: Callable[[UUID, UUID], str],
) -> tuple[bool, str]:
    """Whether the operator says they know it is the client's last number
    (`campaigns/last_number`), and the confirmation the route must ask for. Each route calls
    `step_up.require` itself, so reading a handler shows that it is gated."""
    last = last_number_confirmation(tenant_id, number_id)
    knowingly = given == last
    return knowingly, last if knowingly else usual(tenant_id, number_id)


def engine_ref_confirmation(tenant_id: UUID, number_id: UUID) -> str:
    """Bound to the number: the handle decides which phone line rings this client's agent,
    so a wrong one routes somebody else's callers to it in the same request."""
    return f"set_engine_ref:{tenant_id}:{number_id}"


class AvailableNumberOut(BaseModel):
    """One number the voice platform says it could sell us, at the price it said.

    **THE PRICE IS PUBLISHED IN USD, NOT RUPEES, AND THAT IS DELIBERATE.** It is the
    vendor's own quote in the vendor's own currency; the rupee is struck once, monthly,
    when the rental is metered, at that month's rate (`billing/number_rental.py`).
    Converting here would put a second exchange rate on a screen that would not match the
    ledger, and a screen that disagrees with the ledger about money is worse than one that
    shows the source figure.

    `monthly_price_usd` may be `None` — the vendor's row carried no readable price — and
    such a number CANNOT be bought: a number with no rental on file would never be metered.
    The screen says so rather than offering a button that refuses.
    """

    model_config = ConfigDict(extra="forbid")

    e164: str
    provider: str | None
    region: str | None
    locality: str | None
    monthly_price_usd: str | None
    #: The same price in the rupees the phone company's console shows; null where its currency is
    #: not confirmed, and where the account bills us in dollars.
    monthly_price_inr: str | None = None


class NumberAccountOut(BaseModel):
    """One account of ours a client can be given a number from."""

    model_config = ConfigDict(extra="forbid")

    engine: RecordableNumberProvider
    label: str
    #: New calls run here now.
    in_use: bool
    #: Why a new number cannot be bought from this screen, and what to do; null: it can.
    buying_blocked: str | None
    #: Why an incoming call would reach nobody yet; null: it would be answered.
    answering_blocked: str | None
    #: The currency its rents are in, whatever their field is called; null: not known.
    rent_currency: Currency | None = None


class HeldNumberOut(BaseModel):
    """A number our account holds that no client has."""

    model_config = ConfigDict(extra="forbid")

    e164: str
    series: Literal["140", "160", "standard"]
    #: The phone company it is on, as the account names it.
    provider: str | None
    monthly_rental_usd: str | None
    monthly_rental_inr: str | None = None
    #: The client asked about already has it, answered by another platform: giving it moves it.
    moves: bool = False


class BuyNumberIn(BaseModel):
    """The exact number to buy, and the quote the operator accepted for it.

    `monthly_price_usd` IS ECHOED BACK FROM THE SEARCH RESULT rather than re-fetched, and
    that is what makes the recurring cost real: the purchase response carries a one-off
    price and a renewal boolean and no recurring figure at all
    (`bolna-findings/mirror/pages/api-reference/phone-numbers/buy.md:78-135`). It is the
    operator's acceptance of a quoted price, which is also what an audit row should say.
    """

    model_config = ConfigDict(extra="forbid")

    e164: str = Field(min_length=8, max_length=20, pattern=r"^\+[1-9][0-9]{7,18}$")
    country: Literal["IN", "US"] = "IN"
    provider: str | None = Field(default=None, max_length=32)
    monthly_price_usd: Decimal = Field(gt=0, le=1000)
    agent_id: UUID | None = None
    purpose: str | None = Field(default=None, max_length=120)
    #: The account to buy in; omitted, the voice platform in use.
    engine: RecordableNumberProvider | None = None
    direction: NumberDirection = "both"


class BoughtNumberOut(BaseModel):
    """What was bought, and what it will cost every month until it is given back."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    e164: str
    engine_number_ref: str
    provider: str | None
    purchase_price_usd: str | None
    monthly_rental_usd: str
    #: What the client pays a month from today; null while no price is set.
    client_inr_per_month: Decimal | None
    #: What became of the client's first month: `covered` while it still pays for the number this
    #: one replaces.
    first_period: RentalOutcome | None
    #: The inbound line that answers it; null for a number that only makes calls, or while the
    #: client has no line.
    answered_by_line: str | None


class EngineRefIn(BaseModel):
    """The voice platform's own handle for a number we did NOT buy.

    NOT VALIDATED BEYOND BEING NON-BLANK, and that is documented at the adapter: the
    vendor's own pages type this field three different ways (a dashed uuid, bare hex, and
    a ULID-looking string), so a format check here would refuse the very value the vendor
    issued.
    """

    model_config = ConfigDict(extra="forbid")

    engine_number_ref: str = Field(min_length=1, max_length=200)


class EngineRefOut(BaseModel):
    """What linking the number achieved at the voice platform, right now."""

    model_config = ConfigDict(extra="forbid")

    engine_number_ref: str
    bound: int
    released: int
    failed: int
    unsupported: int


class TenantNumberCostOut(BaseModel):
    """One number and what it costs US — the admin-only view of a client's numbers.

    SEPARATE FROM `GET /v1/campaigns/numbers`, which a client also reads. Our cost of
    holding a number is not a figure a client is shown: whether the rental is absorbed,
    passed through at cost, or a priced add-on is a founder pricing decision that has not
    been taken (OPERATIONS §2 gate 26), and publishing our cost before it is taken would
    make the decision for them.
    """

    model_config = ConfigDict(extra="forbid")

    id: UUID
    e164: str
    series: str
    dlt_status: str
    provider: str | None
    #: Did WE buy it (Model A) or is it the client's own connection (Model B)?
    engine_owned: bool
    #: Is the voice platform able to answer this number at all? False is GAP-1's symptom:
    #: the publish will report success and the phone will not ring.
    engine_linked: bool
    #: WHICH AGENT ANSWERS IT — the field whose absence hid D-576 from every screen.
    #: `phone_numbers.agent_id` had one writer and it was the INSERT, so every number on
    #: this platform sat NULL here while the console showed a row that looked complete.
    #: Null means NOTHING rings: an incoming call reaches no agent of ours.
    agent_id: UUID | None
    #: The agent's own name, so a row can say who answers without a second request. Null
    #: exactly when `agent_id` is.
    agent_name: str | None
    monthly_rental_usd: str | None
    #: The currency that rent is in, whatever its field is called; null: not known.
    rent_currency: Currency | None = None
    #: It in rupees, as the phone company's console shows it; null where that is not known.
    monthly_rental_inr: str | None = None
    released: bool
    #: Who holds it, as an operator knows them; null for a client's own connection.
    held_by: str | None = None
    #: The voice platform in use holds it, so new calls can answer and ring from it. False
    #: after a switch to another platform, until the client is given a number there.
    usable_now: bool = True
    #: The inbound line it is on, when it is on one (D-997).
    line_name: str | None = None
    #: Does an incoming call reach an agent? Decided as the number's platform attachment is
    #: (`engine_numbers.wanted_attachment`): since D-1019 an agent holds no engine agent of
    #: its own, so a number set to an agent rings only through a live line.
    answers: bool = False
    #: Why a number set to an agent does not ring, in the operator's words; None when it
    #: rings, is released, or is set to nobody.
    silent_reason: str | None = None


@router.get(
    "/accounts",
    response_model=list[NumberAccountOut],
    openapi_extra=permission_meta("admin:tenants"),
    summary="The accounts of ours a client can be given a phone number from",
    description=(
        "Every voice platform this deployment holds a key for, the one in use first: a client "
        "is given its number on the next platform before a switch to it. Reads nothing from "
        "any platform."
    ),
)
async def read_number_accounts(_: NumberOperator) -> list[NumberAccountOut]:
    return [
        NumberAccountOut(
            engine=cast("RecordableNumberProvider", ENGINE_NUMBER_PROVIDER[account.engine]),
            label=account.label,
            in_use=account.in_use,
            buying_blocked=account.buying_blocked,
            answering_blocked=account.answering_blocked,
            rent_currency=account.rent_currency,
        )
        for account in number_accounts.number_accounts()
    ]


@router.get(
    "/accounts/{engine}/held",
    response_model=list[HeldNumberOut],
    openapi_extra=permission_meta("admin:tenants"),
    summary="Numbers that account holds and no client has",
    description=(
        "Read live from the platform. Leaves out every number recorded for a client and the "
        "ones WHYB Voice's own test calls ring from. With `tenant_id`, that client's numbers "
        "on our own carrier account that another platform answers are listed too, marked "
        "`moves`."
    ),
)
async def read_held_numbers(
    engine: RecordableNumberProvider,
    session: AdminSession,
    request: Request,
    principal: NumberOperator,
    limit: int = Query(200, ge=1, le=500),
    tenant_id: Annotated[
        UUID | None, Query(description="The client a number is wanted for.")
    ] = None,
) -> list[HeldNumberOut]:
    account = number_accounts.account_of(engine)
    moving: set[str] = set()
    if tenant_id is not None:
        moving = await number_accounts.movable_digits(tenant_id, to=account.engine)
        await record_admin_tenant_read(
            session, request=request, principal=principal, tenant_id=tenant_id
        )
    return [
        HeldNumberOut(
            e164=number.e164,
            series=_series_of(number.e164),
            provider=number.provider,
            monthly_rental_usd=(
                str(number.monthly_rental_usd) if number.monthly_rental_usd is not None else None
            ),
            monthly_rental_inr=_rupees(account.engine, number.monthly_rental_usd),
            moves=digits(number.e164) in moving,
        )
        for number in (await number_accounts.free_numbers(account.engine, moving_for=tenant_id))[
            :limit
        ]
    ]


def _rupees(engine: str | None, rent: Decimal | None) -> str | None:
    rupees = rent_in_rupees(engine, rent)
    return None if rupees is None else f"{rupees.normalize():f}"


def _series_of(e164: str) -> Literal["140", "160", "standard"]:
    found = series_for_e164(e164)
    return "140" if found == "140" else "160" if found == "160" else "standard"


@contextmanager
def _in_account(engine: str | None) -> Iterator[VoiceEngine]:
    """The engine of the account an operator named, acting for the block; the one in use when
    none was."""
    if engine is None:
        yield get_engine()
        return
    account = number_accounts.account_of(engine)
    with acting_on(account.engine):
        yield get_engine()


@router.get(
    "/available",
    response_model=list[AvailableNumberOut],
    openapi_extra=permission_meta("admin:tenants"),
    summary="What the voice platform could sell us — read-only, spends nothing",
    description=(
        "Searches the voice platform's own inventory. Read-only: nothing is reserved and "
        "nothing is charged. Refused with `number_resale_not_authorized` until a written "
        "reseller authorisation is recorded for this deployment, and with "
        "`number_provisioning_not_configured` on a voice platform that sells no numbers. "
        "Prices are the vendor's own, in USD; the rupee is struck when the rental is "
        "metered, at that month's published rate."
    ),
)
async def available_numbers(
    _: NumberOperator,
    country: Literal["IN", "US"] = Query("IN"),
    pattern: str | None = Query(None, min_length=1, max_length=8),
    provider: str | None = Query(None, max_length=32),
    # BOUNDED HERE RATHER THAN AT THE VENDOR, because their search declares no page size
    # at all (`search.md:38-70`) — so the size of this response is decided by how much
    # inventory they happen to hold, which is exactly the "grows with somebody's data"
    # shape `check_list_bounds` exists to refuse. Trimming is honest: an operator picks
    # one number from a list, and a longer list does not make the choice better.
    limit: int = Query(50, ge=1, le=200),
    engine: Annotated[
        RecordableNumberProvider | None, Query(description="The account to search in.")
    ] = None,
) -> list[AvailableNumberOut]:
    with _in_account(engine) as adapter:
        offers = await number_supply.search_numbers(
            adapter, country=country, pattern=pattern, provider=provider
        )
    return [
        AvailableNumberOut(
            e164=offer.e164,
            provider=offer.provider,
            region=offer.region,
            locality=offer.locality,
            monthly_price_usd=(
                str(offer.monthly_price_usd) if offer.monthly_price_usd is not None else None
            ),
            monthly_price_inr=_rupees(adapter.name, offer.monthly_price_usd),
        )
        for offer in offers[:limit]
    ]


@router.post(
    "/tenants/{tenant_id}/buy",
    response_model=BoughtNumberOut,
    status_code=201,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Buy a number for this client — spends money, and is not retryable",
    description=(
        "Buys the named number at the voice platform and records it against this client. "
        "**This spends money and cannot be undone by retrying**: the vendor's purchase "
        "endpoint takes no idempotency key, so a repeat buys a second number and starts a "
        "second monthly rental. Refused with `number_taken` if the platform already holds "
        "the number, and with `number_series_not_purchasable` for a 140 or 160 series "
        "connection, which is taken on an Indian operator's own account and recorded here "
        "afterwards. An Indian number is rented in the client's own name: refused with "
        "`number_application_not_accepted` until its documents are accepted there "
        "(`/v1/admin/new-numbers`). The monthly rental is metered from the price accepted here."
    ),
)
async def buy_number(
    tenant_id: UUID,
    payload: BuyNumberIn,
    session: AdminSession,
    request: Request,
    principal: NumberOperator,
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> BoughtNumberOut:
    """Buy, record and — if the number is attached to a live agent — route, in one request.

    The tenant is resolved before anything is spent: `service.tenant_exists` is the one
    definition of "is this a live organization", and an operator who mistyped a client id
    must not learn it from a vendor charge.

    **RECORD THE INTENT, THEN ACT** (BACKEND-PATTERNS §4: a side effect outside the
    database is never left to a write that follows it). The vendor purchase cannot be
    rolled back, so the audit cannot simply join the purchase's transaction: an audit write
    that failed there would roll back the only record pointing at a number we now rent.
    Instead the operator's request is audited and COMMITTED before any money moves —
    `number.buy_requested` — and the outcome, `number.bought`, is written inside the
    purchase's transaction under a savepoint. A failed outcome row therefore costs a log
    line and never the purchase record, and an unaudited purchase is impossible: the
    request row is on the ledger before the vendor is called.

    Step-up first (D-731): a purchase is money spent at the vendor and cannot be undone.
    """
    step_up.require(x_confirm_action, buy_number_confirmation(tenant_id))
    async with tenant_session(tenant_id) as scoped:
        if not await service.tenant_exists(scoped, tenant_id):
            raise ProblemError.not_found("Client")
        await write_audit(
            scoped,
            action="number.buy_requested",
            actor=principal,
            tenant_id=tenant_id,
            object_type="organization",
            object_id=str(tenant_id),
            ip=client_request_ip(request),
            # The recurring commitment and the vendor, never the number itself (hard rule 6).
            summary={
                "monthly_rental_usd": str(payload.monthly_price_usd),
                "provider": payload.provider,
            },
        )
    with _in_account(payload.engine) as adapter:
        papers = payload.country == "IN" and adapter.name in ENGINE_NUMBER_PROVIDER
        if papers:
            await new_number_papers.refresh_unaccepted(
                tenant_id, engine=cast("EngineName", adapter.name)
            )
        async with tenant_session(tenant_id) as scoped:
            application = (
                await new_number_papers.application_for(
                    scoped, tenant_id=tenant_id, engine=cast("EngineName", adapter.name)
                )
                if papers
                else None
            )
            bought = await number_supply.buy_number(
                scoped,
                adapter,
                tenant_id=tenant_id,
                e164=payload.e164,
                country=payload.country,
                provider=payload.provider,
                monthly_rental_usd=payload.monthly_price_usd,
                agent_id=payload.agent_id,
                purpose=payload.purpose,
                direction=payload.direction,
                application_ref=application,
            )
            try:
                async with scoped.begin_nested():
                    await write_audit(
                        scoped,
                        action="number.bought",
                        actor=principal,
                        tenant_id=tenant_id,
                        object_type="phone_number",
                        object_id=str(bought.number_id),
                        ip=client_request_ip(request),
                        summary={
                            "monthly_rental_usd": str(payload.monthly_price_usd),
                            "provider": bought.provider,
                        },
                    )
            except Exception as exc:
                log.error(
                    "number_bought_audit_not_written",
                    extra={
                        "tenant_id": str(tenant_id),
                        "number_id": str(bought.number_id),
                        "error": type(exc).__name__,
                    },
                )
    # The number is ours from here whatever fails below, so its record is already committed.
    async with tenant_session(tenant_id) as scoped:
        priced = await _price_bought(
            scoped,
            tenant_id=tenant_id,
            number_id=bought.number_id,
            engine=payload.engine or get_settings().engine,
        )
    line = None
    if payload.agent_id is None:
        try:
            line = await number_accounts.put_on_first_line(
                tenant_id=tenant_id,
                number_id=bought.number_id,
                engine=payload.engine or get_settings().engine,
                direction=payload.direction,
            )
        except Exception as exc:
            # The screen then says nobody answers it yet, and the number's row fixes that.
            log.error(
                "number_bought_not_on_a_line",
                extra={"number_id": str(bought.number_id), "error": type(exc).__name__},
            )
    return BoughtNumberOut(
        id=bought.number_id,
        e164=bought.e164,
        engine_number_ref=bought.engine_number_ref,
        provider=bought.provider,
        purchase_price_usd=(
            str(bought.purchase_price_usd) if bought.purchase_price_usd is not None else None
        ),
        monthly_rental_usd=str(payload.monthly_price_usd),
        client_inr_per_month=priced.inr_per_month,
        first_period=priced.first_period,
        answered_by_line=line,
    )


async def _price_bought(
    session: AsyncSession, *, tenant_id: UUID, number_id: UUID, engine: str
) -> number_accounts.ClientPrice:
    """Charge the client for a number just bought. A failure leaves it unpriced, which the daily
    number check prices from its next renewal, rather than failing a purchase that happened."""
    try:
        async with session.begin_nested():
            await new_numbers.given(
                session, tenant_id=tenant_id, number_id=number_id, engine=engine
            )
            return await number_accounts.price_from_today(
                session, tenant_id=tenant_id, number_id=number_id
            )
    except Exception as exc:
        log.error(
            "number_bought_not_priced",
            extra={"number_id": str(number_id), "error": type(exc).__name__},
        )
        return number_accounts.ClientPrice(inr_per_month=None, first_period=None)


@router.post(
    "/tenants/{tenant_id}/{number_id}/engine-ref",
    response_model=EngineRefOut,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Record the voice platform's handle for a number, and start it answering",
    description=(
        "Records the identifier the voice platform uses for a number the client brought "
        "on their own operator account, which is the one fact that lets an agent be set "
        "to answer it. Without it every publish of the agent answering this number "
        "reports success and the phone does not ring. If the number is attached to a live "
        "agent, the routing happens in this request rather than waiting for the next "
        "publish; the counts say what the voice platform was told. Needs "
        "`X-Confirm-Action: set_engine_ref:<tenant_id>:<number_id>` and a fresh second factor."
    ),
)
async def set_engine_ref(
    tenant_id: UUID,
    number_id: UUID,
    payload: EngineRefIn,
    session: AdminSession,
    request: Request,
    principal: NumberOperator,
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> EngineRefOut:
    step_up.require(x_confirm_action, engine_ref_confirmation(tenant_id, number_id))
    async with tenant_session(tenant_id) as scoped:
        routing = await agents_service.set_number_engine_ref(
            scoped, number_id=number_id, engine_number_ref=payload.engine_number_ref
        )
        await write_audit(
            scoped,
            action="number.engine_ref_set",
            actor=principal,
            tenant_id=tenant_id,
            object_type="phone_number",
            object_id=str(number_id),
            ip=client_request_ip(request),
            summary={"bound": routing.bound, "failed": routing.failed},
        )
    return EngineRefOut(
        engine_number_ref=payload.engine_number_ref,
        bound=routing.bound,
        released=routing.released,
        failed=routing.failed,
        unsupported=routing.unsupported,
    )


@router.post(
    "/tenants/{tenant_id}/{number_id}/release",
    status_code=204,
    response_model=None,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Give a bought number back to the vendor and stop the monthly rental",
    description=(
        "Stops any agent answering the number, gives it back to the voice platform and "
        "stops the monthly charge. The record survives, marked released, because a closed "
        "month's costs still refer to it. Refused with `number_not_ours_to_release` for a "
        "connection the client holds in their own name — they cancel that with their own "
        "operator. Releasing an "
        "already-released number succeeds and changes nothing. With `keep=true` the number "
        "leaves this client and stays in our account, so another client can be given it. Refused "
        "with `number_is_the_last_that_answers` unless the confirmation is "
        "`give_up_last_number:<tenant_id>:<number_id>`."
    ),
)
async def release_number(
    tenant_id: UUID,
    number_id: UUID,
    session: AdminSession,
    request: Request,
    principal: NumberOperator,
    step_up: StepUpGate,
    keep: bool = Query(False, description="Keep the number in our account."),
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> None:
    # Step-up first (D-731): a released number can be taken by someone else at once.
    knowingly, confirmation = release_confirmation(
        x_confirm_action, tenant_id, number_id, release_number_confirmation
    )
    step_up.require(x_confirm_action, confirmation)
    # One transaction for the release and its audit row. Unlike a purchase this may be
    # rolled back safely: both vendor steps treat an absent number as success, so the
    # retry an operator makes after a failed audit completes rather than compounds.
    async with tenant_session(tenant_id) as scoped:
        released = await release_where_held(
            scoped, tenant_id, number_id, keep=keep, knowingly=knowingly
        )
        await write_audit(
            scoped,
            action="number.released",
            actor=principal,
            tenant_id=tenant_id,
            object_type="phone_number",
            object_id=str(number_id),
            ip=client_request_ip(request),
            summary={"kept": str(keep), "released": str(released), "last": str(knowingly)},
        )


async def release_where_held(
    session: AsyncSession, tenant_id: UUID, number_id: UUID, *, keep: bool, knowingly: bool
) -> bool:
    """Release a number on the engine whose account holds it (`number_supply.release_number`).
    Always True: releasing one already released changes nothing."""
    await number_supply.release_number(
        session, get_engine(), number_id=number_id, keep=keep, knowingly=knowingly
    )
    return True


# LEFT JOIN, not an inner one: a number attached to no agent is the row an operator most
# needs to see, and an inner join would hide exactly the defect this column exists to show.
# `agents.deleted_at IS NULL` in the join predicate rather than the WHERE clause for the
# same reason — an erased agent leaves the number listed, unattached.
_TENANT_NUMBERS = (
    "SELECT n.id, n.e164, n.series, n.dlt_status, n.provider, n.engine_owned, "
    "n.engine_number_ref IS NOT NULL, n.agent_id, a.name, n.monthly_rental_usd, "
    "n.released_at IS NOT NULL, n.engine_number_ref, "
    # What decides whether it rings, as `engine_numbers.wanted_attachment` reads it.
    "a.direction, a.status, a.engine_agent_ref, l.name, l.published_at IS NOT NULL, "
    f"l.engine_agent_ref, {number_on_hold_sql('n')} FROM phone_numbers n "
    "LEFT JOIN agents a ON a.id = n.agent_id AND a.deleted_at IS NULL "
    "LEFT JOIN inbound_lines l ON l.id = n.inbound_line_id AND l.archived_at IS NULL "
    "ORDER BY n.created_at, n.id LIMIT :limit"
)


def _ringing(row: Any) -> tuple[bool, str | None]:
    """Whether a call to this number reaches an agent, and why not when it is set to one.

    Through `engine_numbers.wanted_attachment`, the rule the platform attachment follows, so
    this row cannot say "Answered by" for a number the platform was told nobody answers."""
    agent_name, released, held = row[8], bool(row[10]), bool(row[18])
    line_name, line_live = row[15], bool(row[16]) and row[17] is not None
    if agent_name is None or released:
        return False, None
    answering, _calling = engine_numbers.wanted_attachment(
        released=held,
        direction="inbound" if line_live else row[12],
        status=row[13],
        engine_agent_ref=row[17] if line_live else row[14],
        archived=False,
    )
    if answering is not None:
        return True, None
    if held:
        return False, "It is on hold, so nothing answers it until the account is resumed."
    if row[13] != "live":
        return False, f"{agent_name} is not taking calls, so a call to it reaches nobody."
    if line_name is not None and not line_live:
        return False, (
            f"Its inbound line {line_name} is not live, so a call to it reaches nobody. "
            "Put the line live from the client's Inbound line page."
        )
    if not line_live and row[14] is None:
        return False, (
            f"It is on no live inbound line, and {agent_name} answers only through its lines, "
            "so a call to it reaches nobody. Put it on one of the client's live lines."
        )
    return False, (
        f"{agent_name} only makes calls: this is the number it calls out from, and an incoming "
        "call reaches nobody."
    )


@router.get(
    "/tenants/{tenant_id}",
    response_model=list[TenantNumberCostOut],
    openapi_extra=permission_meta("admin:tenants"),
    summary="This client's numbers, whether we bought them, and what each costs us",
)
async def tenant_numbers(
    tenant_id: UUID,
    session: AdminSession,
    request: Request,
    principal: NumberOperator,
    limit: int = Query(100, ge=1, le=500),
) -> list[TenantNumberCostOut]:
    """Read under the tenant's own RLS, so one client's numbers is exactly what comes back.

    THE LIMIT IS IN THE QUERY, not applied to a full result in Python: a client with a
    thousand numbers is not a realistic account, but "not realistic" is not a bound, and a
    trim after the fact still pays for the read (`check_list_bounds`'s whole subject).
    Released numbers are INCLUDED — a closed month's cost still refers to them, and an
    operator asking "what have we paid for this client" needs the ones we gave back.

    **AND IT RECORDS THE READ** (SEC-COMP §5, D-482 L-1). This is an admin-realm GET of one
    client's tenant-scoped rows OUTSIDE impersonation, which is exactly the shape that has
    to leave a trail: a client's telephone numbers are their business data, and "who looked
    at this account and when" is not answerable afterwards unless the read says so itself.
    Written LATE, in the same transaction, so the row and the read commit together.
    """
    async with tenant_session(tenant_id) as scoped:
        if not await service.tenant_exists(scoped, tenant_id):
            raise ProblemError.not_found("Client")
        rows = (await scoped.execute(text(_TENANT_NUMBERS), {"limit": limit})).all()
    await record_admin_tenant_read(
        session, request=request, principal=principal, tenant_id=tenant_id
    )
    ringing = [_ringing(row) for row in rows]
    return [
        TenantNumberCostOut(
            id=row[0],
            e164=row[1],
            series=row[2],
            dlt_status=row[3],
            provider=row[4],
            engine_owned=row[5],
            engine_linked=row[6],
            agent_id=row[7],
            agent_name=row[8],
            monthly_rental_usd=str(row[9]) if row[9] is not None else None,
            rent_currency=rent_currency(engine_holding(row[4])),
            monthly_rental_inr=_rupees(engine_holding(row[4]), row[9]),
            released=row[10],
            held_by=_holder_label(row[4]),
            usable_now=_usable_now(row[4]),
            line_name=row[15],
            answers=answers,
            silent_reason=silent,
        )
        for row, (answers, silent) in zip(rows, ringing, strict=True)
    ]


def _holder_label(provider: str | None) -> str | None:
    holder = engine_holding(provider)
    adapter = known_engine(holder) if holder is not None else None
    return None if adapter is None else engine_platform_label(adapter)


def _usable_now(provider: str | None) -> bool:
    wanted = agents_service.outbound_number_provider()
    return wanted is None or provider == wanted


__all__ = ["router"]
