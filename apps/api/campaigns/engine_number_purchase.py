"""A client buying and releasing its own number: in its own ThinnestAI workspace (D-693), or on
Bolna under its own compliance application (D-1097, `bolna_own_numbers`).

The gates, the money order and one-number-per-click below are the same on both; what differs
on Bolna is said in `bolna_own_numbers`. The rest of this docstring is ThinnestAI's.

Numbers are rented in the CLIENT's own customer workspace, so they are rented in its own
business name once its business details are approved (`thinnest-findings/mirror/snapshots/
2026-10-08/pages/api-reference/phone-numbers/rent-phone-number.md:7`). Not resale: the
client is the business the numbering authority sees. Who may buy is decided once, by
`purchase_readiness`, for the client app and the admin console alike:

1. the account is open;
2. its own workspace is active (`tenancy/engine_workspace`);
3. its KYC record is verified (D-692);
4. its business details are approved in that workspace (`accepted`, `canRent`);
5. a client monthly price is attested (OPERATIONS §2 gate 26) — the client pays THAT, never
   the vendor's `monthlyPrice`, which is our cost (hard rule 7).

THE MONEY ORDER. Every refusal that costs nothing, then the wallet check, then the vendor's
rent — which "charges the first month at once" to OUR balance and refuses "before anything is
bought or charged" (rent-phone-number.md:7) — then, in one transaction, the number recorded
and the client's first month collected by the one rental path every other number uses
(`engine_numbers.record_engine_number` → `billing/number_rental.collect_number_rental`,
D-665/D-691). A vendor refusal therefore charges the client nothing, and a client is charged
only for a number we hold.

ONE NUMBER PER CLICK. The request is keyed by the caller's idempotency key and committed as
`renting` BEFORE the vendor is asked, so a double-click, a retry or a lost response finds the
same row: a finished one answers the same number, a refused one the same refusal, and an
unfinished one is resolved by reading the number back from the vendor, never by renting
again. The purchase id goes as the rent's `Idempotency-Key`; the rent page does not say it
is honoured (OPERATIONS T-19), so the read-back stays the guarantee. A 409 "held elsewhere"
is read back too: it may be another press of the same purchase that rented it first.

RELEASE is `DELETE /phone-numbers/{n}?confirm=release`: permanent, the number goes back to
the pool, "this month's rent is not refunded" (release-phone-number.md:7). Our own rental
stops with `released_at`, and the client is not refunded the current period either; both
screens say so before the button.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Final, Literal
from uuid import UUID

from calevate_shared.carrier import engine_holding
from calevate_shared.engine_scope import scope_of, scoped_handle
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.billing.display import display_inr
from apps.api.billing.number_rental import RentalOutcome
from apps.api.billing.service import to_paise
from apps.api.campaigns import bolna_own_numbers
from apps.api.campaigns.engine_numbers import (
    is_platform_held,
    record_engine_number,
    releasable_by,
)
from apps.api.campaigns.last_number import refuse_last_number
from apps.api.campaigns.number_catalog import NumberDirection, assert_can_afford
from apps.api.campaigns.number_pricing import attested_price_inr, require_attested_price_inr
from apps.api.compliance.kyc import KycRecord, read_kyc
from apps.api.compliance.trial_access import ADD_CREDIT_STEP, TRIAL_REFUSALS, trial_blocker
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.engine import acting_on, number_holder_in_reach
from apps.api.engine.thinnest_numbers import ThinnestNumbers, digits, thinnest_numbers
from apps.api.engine.vendor_http import EngineRejectedError
from apps.api.tenancy.engine_workspace import (
    WORKSPACE_ENGINES,
    engine_has_workspaces,
    read_workspace_state,
)
from apps.api.tenancy.lifecycle import assert_account_open

log = get_logger(__name__)

#: The trial refusal's rule, as every number gate names it (D-697).
TRIAL_NUMBERS_RULE: Final = TRIAL_REFUSALS["numbers"][0]

PurchaseStep = Literal[
    "add_credit", "workspace", "verify_business", "business_details", "price", "ready"
]

#: Where the client stands, in the order the screen walks them through.
_BLOCKER_STEP: Final[dict[str, PurchaseStep]] = {
    TRIAL_NUMBERS_RULE: "add_credit",
    "engine_workspace_not_provisioned": "workspace",
    "kyc_not_verified": "verify_business",
    "business_details_not_approved": "business_details",
    "number_application_unread": "business_details",
    "number_price_not_attested": "price",
    "number_purchase_not_offered": "price",
}


def clients_buy_numbers() -> bool:
    """Does a client buy its own number on its own screen on the engine in use? In its own
    workspace on ThinnestAI; on Bolna once Bolna sells numbers here and we may buy them."""
    return engine_has_workspaces() or bolna_own_numbers.clients_buy_on_bolna()


@dataclass(frozen=True, slots=True)
class PurchaseReadiness:
    step: PurchaseStep
    #: The first thing that stops a purchase, as our code, or None when nothing does.
    blocker: str | None
    workspace_status: str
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
    #: Who sends the business details for approval: the client, from its screen
    #: (ThinnestAI), or our team (Bolna, `bolna_own_numbers`).
    business_details_by: Literal["client", "our_team"] = "client"


async def refresh_bolna_application(tenant_id: UUID) -> bool:
    """On Bolna, read the client's application again from Bolna, outside the caller's session;
    what it returns is `purchase_readiness`'s `application_read`. Nothing on ThinnestAI."""
    if not bolna_own_numbers.on_bolna():
        return True
    return await bolna_own_numbers.refresh_application(tenant_id)


async def purchase_readiness(
    session: AsyncSession, *, tenant_id: UUID, application_read: bool = True
) -> PurchaseReadiness:
    """Every gate a number purchase passes, read in the caller's tenant session. On Bolna the
    application is read as recorded: a screen runs `refresh_bolna_application` first and passes
    its answer as `application_read`."""
    if bolna_own_numbers.on_bolna():
        return await _bolna_readiness(session, tenant_id=tenant_id, read=application_read)
    state = await read_workspace_state(session, tenant_id)
    kyc = await read_kyc(session, tenant_id=tenant_id)
    price = await attested_price_inr(session)
    blockers: list[str] = []
    # A free-trial account buys no number until it pays (D-697); it is asked first because
    # every step after it opens only then.
    if await trial_blocker(session, tenant_id=tenant_id, locked="numbers") is not None:
        blockers.append(TRIAL_NUMBERS_RULE)
    if not state.active:
        blockers.append("engine_workspace_not_provisioned")
    if not kyc.is_verified:
        blockers.append("kyc_not_verified")
    if not (state.business_status == "accepted" and state.business_can_rent):
        blockers.append("business_details_not_approved")
    if price is None:
        blockers.append("number_price_not_attested")
    first = blockers[0] if blockers else None
    return PurchaseReadiness(
        step=_BLOCKER_STEP[first] if first else "ready",
        blocker=first,
        workspace_status=state.status,
        kyc_status=kyc.status or "not_started",
        kyc_verified=kyc.is_verified,
        business_status=state.business_status,
        business_can_rent=state.business_can_rent,
        business_review_note=state.business_review_note,
        business_submitted_at=state.business_submitted_at,
        client_inr_per_month=price.inr_per_month if price is not None else None,
        blockers=blockers,
    )


async def _bolna_readiness(
    session: AsyncSession, *, tenant_id: UUID, read: bool
) -> PurchaseReadiness:
    """The same gates on Bolna, where the business-details step is the client's own compliance
    application, the one New numbers keeps and read again from Bolna until it is accepted
    (`bolna_own_numbers.client_application`), and there is no workspace to set up. Bolna is
    asked only once the business is verified and numbers are on sale here."""
    kyc = await read_kyc(session, tenant_id=tenant_id)
    price = await attested_price_inr(session)
    offered = bolna_own_numbers.clients_buy_on_bolna()
    application = (
        await bolna_own_numbers.client_application(session, tenant_id, kyc, read=read)
        if kyc.is_verified and offered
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
    if not offered:
        blockers.append("number_purchase_not_offered")
    if price is None:
        blockers.append("number_price_not_attested")
    first = blockers[0] if blockers else None
    return PurchaseReadiness(
        step=_BLOCKER_STEP[first] if first else "ready",
        blocker=first,
        workspace_status="active",
        kyc_status=kyc.status or "not_started",
        kyc_verified=kyc.is_verified,
        business_status=application.status if application is not None else None,
        business_can_rent=application is not None and application.status == "accepted",
        business_review_note=application.review_note if application is not None else None,
        business_submitted_at=application.submitted_at if application is not None else None,
        client_inr_per_month=price.inr_per_month if price is not None else None,
        blockers=blockers,
        business_details_by="our_team",
    )


_REFUSALS: Final[dict[str, tuple[str, str]]] = {
    TRIAL_NUMBERS_RULE: (TRIAL_REFUSALS["numbers"][1], ADD_CREDIT_STEP),
    "engine_workspace_not_provisioned": (
        "No number can be bought until this account is set up for calls.",
        "If you have just set it up, try again in a few minutes. Otherwise your Calevate "
        "contact can finish the setup.",
    ),
    "kyc_not_verified": (
        "Your business has to be verified before a number can be bought in its name.",
        "Finish Verify your business, then come back.",
    ),
    "business_details_not_approved": (
        "Your business details have not been approved for phone numbers yet.",
        "Wait for the approval shown on this page, or fix and resend them if they were rejected.",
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
    "SELECT id, status, number_id, refusal_code, vendor_number, workspace_id, engine "
    "FROM engine_number_purchases WHERE tenant_id = :tid AND idempotency_key = :key FOR UPDATE"
)


def _vendor_refusal(exc: EngineRejectedError) -> ProblemError:
    """A rent the vendor refused, in the client's words. Nothing was bought or charged."""
    if exc.vendor_status == 409:
        return ProblemError.business_rule(
            "engine_number_unavailable",
            "That number could not be bought: somebody else holds it now, or your business "
            "details are still being checked. Nothing was charged.",
            remediation="Search again and pick another number.",
        )
    if exc.vendor_status == 402:
        alert(
            "CORE_LOGIC",
            "engine_number_rent_unfunded",
            detail=(
                "a client's number purchase was refused because the voice platform balance "
                "cannot pay a month's rent. Nothing was charged to the client. Top up the "
                "voice platform balance."
            ),
        )
        return ProblemError.business_rule(
            "engine_number_purchase_unavailable",
            "Numbers cannot be bought just now. Nothing was charged.",
            remediation="Try again later. We have been told.",
        )
    return ProblemError.business_rule(
        "engine_number_purchase_refused",
        "The number could not be bought. Nothing was charged.",
        remediation="Search again and pick another number. If it keeps failing, contact us.",
    )


async def _assert_agent_can_take_it(
    session: AsyncSession, *, agent_id: UUID | None, workspace: str | None
) -> None:
    """Refuse BEFORE renting a number for an agent it could not answer for: one of another
    client (RLS hides it), an archived one, or one still published in the platform account
    (its next publish moves it into this workspace; no workspace on Bolna). After the rent
    it would be a number we pay for and cannot record."""
    if agent_id is None:
        return
    row = (
        await session.execute(
            text(
                "SELECT engine_agent_ref, status FROM agents WHERE id = :aid AND deleted_at IS NULL"
            ),
            {"aid": agent_id},
        )
    ).first()
    if row is None or row[1] == "archived":
        raise ProblemError.not_found("Agent")
    ref = row[0]
    if workspace is not None and isinstance(ref, str) and ref and scope_of(ref) != workspace:
        raise ProblemError.business_rule(
            "engine_number_agent_not_moved",
            "This agent has not been republished since your account got its own voice "
            "workspace, so a new number cannot be attached to it yet.",
            remediation="Publish the agent, then buy the number.",
        )


async def _held_by_us(numbers: ThinnestNumbers, handle: str) -> bool:
    """Is the number rented in the client's own workspace? Read after a 409 on the rent, so
    a press racing another press of the same purchase is not told "somebody else holds it"
    about a number we bought. Unreadable is "no": the refusal then stands as before."""
    try:
        return (await numbers.get_number(handle)).rented
    except ProblemError:
        return False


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
    """Rent `number` in the client's own workspace, record it, charge the client's first
    month, attach it. Opens its own sessions; holds none across the vendor call.

    `quoted_inr_per_month` is the monthly price the buyer was shown. When given, a new
    purchase is refused before anything is rented unless it is still the attested price:
    a rate an operator changed after the screen loaded is never charged unseen."""
    wanted = digits(number)
    application_read = await refresh_bolna_application(tenant_id)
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
            if str(row[4]) != wanted:
                raise ProblemError.conflict(
                    "idempotency_key_reused",
                    "This purchase was already started for a different number.",
                    remediation="Reload the page and try again.",
                )
            workspace = None if row[5] is None else str(row[5])
            engine = str(row[6])
            resumed = True
            lost_race = False
        else:
            readiness = await purchase_readiness(
                session, tenant_id=tenant_id, application_read=application_read
            )
            if readiness.blocker is not None:
                raise _refuse(readiness.blocker)
            if bolna_own_numbers.on_bolna():
                engine, workspace = bolna_own_numbers.BOLNA, None
            else:
                state = await read_workspace_state(session, tenant_id)
                assert state.workspace_id is not None
                engine, workspace = "thinnest", state.workspace_id
            await _assert_agent_can_take_it(session, agent_id=agent_id, workspace=workspace)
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
                    "vendor_number, engine, workspace_id, agent_id, direction, status, "
                    "requested_by, created_at, updated_at) VALUES (:id, :tid, :key, :num, "
                    ":engine, :ws, :aid, :dir, 'renting', :by, now(), now()) "
                    "ON CONFLICT (tenant_id, idempotency_key) DO NOTHING RETURNING id"
                ),
                {
                    "id": purchase_id,
                    "tid": tenant_id,
                    "key": idempotency_key,
                    "num": wanted,
                    "engine": engine,
                    "ws": workspace,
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

    if engine == bolna_own_numbers.BOLNA:
        return await _purchase_on_bolna(
            tenant_id=tenant_id,
            purchase_id=purchase_id,
            number=wanted,
            agent_id=agent_id,
            direction=direction,
            resumed=resumed,
            kyc=kyc,
        )
    assert workspace is not None
    numbers = thinnest_numbers()
    handle = scoped_handle(wanted, workspace)
    try:
        held = False
        if resumed:
            try:
                held = (await numbers.get_number(handle)).rented
            except EngineRejectedError as exc:
                if not exc.object_absent:
                    raise
        if not held:
            await numbers.rent(workspace, wanted, attempt_id=str(purchase_id))
    except EngineRejectedError as exc:
        if exc.vendor_status == 409 and await _held_by_us(numbers, handle):
            # "Somebody else holds it" while the number is ours: another press of this same
            # purchase rented it first. Recorded below, never settled as refused.
            pass
        elif exc.request_refused or exc.vendor_status in (402, 409):
            refusal = _vendor_refusal(exc)
            await _settle(tenant_id, purchase_id, status="refused", code=refusal.code)
            log.info(
                "engine_number_purchase_refused",
                extra={"tenant_id": str(tenant_id), "status": exc.vendor_status},
            )
            raise refusal from exc
        else:
            raise _unconfirmed() from exc
    except ProblemError as exc:
        raise _unconfirmed() from exc

    try:
        async with tenant_session(tenant_id) as session:
            recorded = await record_engine_number(
                session,
                tenant_id=tenant_id,
                e164=f"+{wanted}",
                direction=direction,
                agent_id=agent_id,
                purpose=None,
            )
            await session.execute(
                text(
                    "UPDATE engine_number_purchases SET status = 'recorded', number_id = :nid, "
                    "updated_at = now() WHERE id = :id"
                ),
                {"nid": recorded.number_id, "id": purchase_id},
            )
    except ProblemError as exc:
        # The number is rented and charged to us, so this is never the client's refusal:
        # the row stays `renting` and the same request resumes on the read-back. A number
        # still unrecorded the next morning is `engine_number_unrecorded`.
        log.error(
            "engine_number_purchase_record_failed",
            extra={"tenant_id": str(tenant_id), "purchase_id": str(purchase_id), "code": exc.code},
        )
        raise _unconfirmed() from exc
    log.info(
        "engine_number_purchased",
        extra={
            "tenant_id": str(tenant_id),
            "number_id": str(recorded.number_id),
            "requested_by": requested_by,
        },
    )
    return PurchasedEngineNumber(
        number_id=recorded.number_id,
        e164=recorded.e164,
        client_inr_per_month=recorded.client_inr_per_month,
        attachment=recorded.attachment,
        first_period=recorded.first_period,
    )


async def _purchase_on_bolna(
    *,
    tenant_id: UUID,
    purchase_id: UUID,
    number: str,
    agent_id: UUID | None,
    direction: NumberDirection,
    resumed: bool,
    kyc: KycRecord,
) -> PurchasedEngineNumber:
    """The vendor half on Bolna (`bolna_own_numbers.buy_for_client`): settled as refused when
    nothing was bought, left `renting` for the next press when that is unclear."""
    try:
        bought = await bolna_own_numbers.buy_for_client(
            tenant_id=tenant_id,
            purchase_id=purchase_id,
            number=number,
            agent_id=agent_id,
            direction=direction,
            resumed=resumed,
            kyc=kyc,
        )
    except bolna_own_numbers.NotBoughtError as refused:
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
        extra={"tenant_id": str(tenant_id), "number_id": str(bought.number_id), "engine": "bolna"},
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


_RELEASE_ROW: Final = (
    "SELECT engine_number_ref, provider, released_at FROM phone_numbers WHERE id = :id FOR UPDATE"
)


async def release_engine_number(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    number_id: UUID,
    by_admin: bool,
    knowingly: bool = False,
) -> bool:
    """Give a number in the client's own workspace back for good, and stop our rental. True
    when it was released now, False when it already was. A number held in the platform
    account is released by an admin only. In the caller's tenant session.

    On the platform that holds it, whichever is in use. One we hold no key to any more is
    released in our record only, so the client stops paying for a number nobody can answer.
    On Bolna, only a number the client bought itself (`bolna_own_numbers.release_for_client`)."""
    holder = (
        await session.execute(
            text("SELECT provider FROM phone_numbers WHERE id = :id"), {"id": number_id}
        )
    ).scalar()
    if holder == bolna_own_numbers.BOLNA and not by_admin:
        released = await bolna_own_numbers.release_for_client(session, number_id=number_id)
        if released:
            log.info(
                "engine_number_released",
                extra={"tenant_id": str(tenant_id), "number_id": str(number_id)},
            )
        return released
    ref, provider, released_at = await _platform_number(session, number_id)
    if released_at is not None:
        return False
    own = (await read_workspace_state(session, tenant_id)).workspace_id
    if not releasable_by(ref, own_workspace=own, by_admin=by_admin):
        raise ProblemError.not_found("Number")
    await refuse_last_number(session, tenant_id=tenant_id, number_id=number_id, knowingly=knowingly)
    if number_holder_in_reach(provider):
        with acting_on(provider):
            await thinnest_numbers().release(ref)
    else:
        log.warning("number_released_in_record_only", extra={"number_id": str(number_id)})
    await session.execute(
        text(
            "UPDATE phone_numbers SET released_at = now(), agent_id = NULL, updated_at = now() "
            "WHERE id = :id AND released_at IS NULL"
        ),
        {"id": number_id},
    )
    log.info(
        "engine_number_released", extra={"tenant_id": str(tenant_id), "number_id": str(number_id)}
    )
    return True


async def forget_engine_number(
    session: AsyncSession, *, tenant_id: UUID, number_id: UUID, knowingly: bool = False
) -> bool:
    """Stop OUR record and billing of a number without releasing it at the vendor. True when
    released now, False when it already was. In the caller's tenant session; admin only.

    For the two cases a release cannot serve: a number the vendor no longer holds (what
    `engine_number_missing_at_vendor` asks an operator to clean up), and a number held in the
    platform account that was recorded for this client for testing and is being taken back
    (it is detached from the client's agents and stays ours). A number the client's own
    workspace still holds is refused: releasing it is the act that stops the vendor's rent.
    """
    ref, provider, released_at = await _platform_number(session, number_id)
    if released_at is not None:
        return False
    await refuse_last_number(session, tenant_id=tenant_id, number_id=number_id, knowingly=knowingly)
    if not number_holder_in_reach(provider):
        return await release_engine_number(
            session, tenant_id=tenant_id, number_id=number_id, by_admin=True, knowingly=True
        )
    with acting_on(provider):
        return await _forget_where_held(session, tenant_id=tenant_id, number_id=number_id, ref=ref)


async def _platform_number(session: AsyncSession, number_id: UUID) -> tuple[str, str, Any]:
    """`(handle, provider, released_at)` of a number held in a client's own workspace on a
    platform that gives each client one; not found for any other."""
    row = (await session.execute(text(_RELEASE_ROW), {"id": number_id})).first()
    holder = engine_holding(row[1]) if row is not None else None
    if row is None or not row[0] or holder not in WORKSPACE_ENGINES:
        raise ProblemError.not_found("Number")
    return str(row[0]), str(row[1]), row[2]


async def _forget_where_held(
    session: AsyncSession, *, tenant_id: UUID, number_id: UUID, ref: str
) -> bool:
    numbers = thinnest_numbers()
    try:
        held = await numbers.get_number(ref)
    except EngineRejectedError as exc:
        if not exc.object_absent:
            raise
        held = None
    moved_back = False
    if held is not None and not is_platform_held(ref):
        # Held in the client's own workspace: moved back into ours first, keeping its digits
        # (`move-phone-number.md:9`: "the developer's own, or any of its customers"), so it is
        # Calevate's number to give again rather than one rented in a workspace nobody uses.
        from apps.api.campaigns.engine_numbers import refusal_for_move
        from apps.api.engine.thinnest_customers import thinnest_customers

        developer = await thinnest_customers().developer_workspace_id()
        try:
            await numbers.move(ref, developer)
        except EngineRejectedError as exc:
            raise refusal_for_move(exc) from exc
        ref = digits(ref)
        moved_back = True
    if held is not None and not moved_back:
        await numbers.attach(ref, agent=None, calling_agent=None)
    await session.execute(
        text(
            "UPDATE phone_numbers SET released_at = now(), agent_id = NULL, updated_at = now() "
            "WHERE id = :id AND released_at IS NULL"
        ),
        {"id": number_id},
    )
    log.info(
        "engine_number_record_released",
        extra={
            "tenant_id": str(tenant_id),
            "number_id": str(number_id),
            "held_at_vendor": held is not None,
        },
    )
    return True


__all__ = [
    "PurchaseReadiness",
    "PurchaseStep",
    "PurchasedEngineNumber",
    "clients_buy_numbers",
    "forget_engine_number",
    "purchase_engine_number",
    "purchase_readiness",
    "refresh_bolna_application",
    "release_engine_number",
]
