"""The prepaid wallet, read by the person whose money it is.

Everything on this router is a READ. Nothing here writes a row, nothing here decides
whether a call may be placed, and there is deliberately no second credit check anywhere
in it — `compliance.service.credits_exhausted` is the one gate and this router ASKS it.
Buying is `POST /v1/billing/topups/intent` on `billing/payment_routes.py`, one permission
up; correcting is the operator's `billing/credit_routes.py`, one realm over.

## Why a new router rather than more of `credit_routes.py`

`credit_routes.py` is the ADMIN wallet: `/v1/admin/tenants/{id}/credits`, `admin:tenants`
to write and a per-tenant audit row on every read (D-482 L-1). Its reader is an operator
holding a bank statement, and its whole vocabulary — reversible amounts, restatements,
compensating entries — is about repairing a ledger. None of that belongs on the screen a
clinic owner opens to find out whether they can still make calls, and putting the client's
read behind an admin path would have meant either an audit row per page view or a second
meaning for one route.

What is NOT duplicated is the money itself. The balance is `service.get_balance`, the
payments behind the top-up entries are `service.recorded_payments`, the runway is
`billing/wallet.py`, and the supplier block on the receipt is `gst.supplier_identity` —
the same functions the operator's screen and the monthly statement read, so the client's
figures and ours cannot disagree.

## Permissions: seeing is not buying (the founder's decision, 2 Sep 2026)

`wallet:read` — held by `owner`, `admin` and, uniquely among billing surfaces, `staff`.
The reason is operational rather than generous: the thing that stops a staff member
dialling is an empty wallet, and a refusal whose explanation only the owner can see is a
refusal with no words in it. It is NOT `billing:read`, which would have carried the spend
breakdown, the caps and the monthly statement with it (SEC-COMP §5 scopes those to the
owner); and it is NOT in `MUTATING_PERMISSIONS`, so a D-22 view-as operator can see a
client's wallet on a support call and can never spend from it.

## Money

Every rupee figure below is an exact `Decimal`, quantized once through `service.to_paise`
and published as a digit string. Nothing is summed in a browser: the drawdown buckets add
up to `spent_inr` because `billing/wallet.py` added them in SQL over `NUMERIC`, not
because a screen subtracted two strings (hard rule 7 reaches the frontend).

NOT mounted here — the integrator wires this router into `main.py`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Final
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import Field, field_validator
from sqlalchemy import text

from apps.api.billing.credit_expiry import CREDIT_EXPIRY_LABEL, CREDIT_EXPIRY_META_KIND
from apps.api.billing.credit_packs import (
    PACK_BONUS_CLAWBACK_LABEL,
    PACK_BONUS_CLAWBACK_META_KIND,
    PACK_BONUS_LABEL,
    PACK_BONUS_META_KIND,
)
from apps.api.billing.gst import GST_STATUS_SENTENCE, supplier_identity
from apps.api.billing.lots import read_open_lots
from apps.api.billing.number_rental import RENTAL_CHARGE_LABEL, RENTAL_CHARGE_META_KIND
from apps.api.billing.payments import REFUND_PROCESSING_DAYS, refunds_in_flight
from apps.api.billing.rates import PREPAID_TIERS
from apps.api.billing.refund_hold import (
    REFUND_HOLD_KIND,
    REFUND_HOLD_LABEL,
    REFUND_HOLD_RELEASED_KIND,
    REFUND_HOLD_RELEASED_LABEL,
    REFUND_HOLD_SETTLED_KIND,
    REFUND_HOLD_SETTLED_LABEL,
)
from apps.api.billing.service import (
    PAYMENT_REF_SQL,
    allocate_paise,
    chosen_low_balance_line,
    get_balance,
    low_balance_line,
    plan_tier_of,
    platform_low_balance_line,
    recorded_payments,
    refuse_json_float,
    set_low_balance_line,
    to_paise,
)
from apps.api.billing.wallet import (
    ATTEMPT_LIMIT,
    BURN_WINDOW_DAYS,
    LEDGER_LIMIT,
    MAX_RUNWAY_DAYS,
    MIN_BURN_HISTORY_DAYS,
    Drawdown,
    Runway,
    live_rate,
    read_attempts,
    read_wallet,
    tier_minutes,
)
from apps.api.compliance.audit import write_audit
from apps.api.compliance.service import credits_exhausted
from apps.api.compliance.trial_access import read_trial_access
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.rbac import permission_meta
from apps.api.core.schemas import Strict
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.tenancy.models import LOW_BALANCE_ALERT_MAX_INR

log = get_logger(__name__)

router = APIRouter(prefix="/v1/billing/wallet", tags=["billing"])

#: A READ, and `wallet:read` is the permission the whole router takes. Annotated rather
#: than `Depends()` in a default: this file is not `routes.py`, so it is outside the B008
#: per-file ignore.
WalletRead = Annotated[Principal, Depends(requires("wallet:read", realm="client"))]
#: The money a call costs while it runs is a billing figure, which staff do not see.
BillingRead = Annotated[Principal, Depends(requires("billing:read", realm="client"))]

#: The ceiling on the ledger page. Bounded because every list in this repository is
#: (`scripts/check_list_bounds.py`), and set to the same depth the operator's wallet shows
#: (`credit_routes.MAX_LIMIT` territory) so a support call is not two different screens.
MAX_LEDGER_LIMIT = 200


class RunwayOut(Strict):
    """How long the balance lasts — and, when it may not be said, WHY not.

    `days` is null on every basis but `projected`, and `basis` carries which reason.
    "We have not been watching you long enough to tell" and "you are not spending
    anything" are different sentences to an owner deciding whether to top up, and a
    screen that collapsed them into a blank would answer neither.

    NO DEFAULTS on any field, for `TopUpIntentOut.provider_order_id`'s reason: a Pydantic
    default generates an OPTIONAL property in the TypeScript client, and `days: null`
    (we will not put a number on it) must stay distinguishable from `undefined` (the
    server did not say).
    """

    #: `projected` · `no_burn` · `too_new` · `empty`.
    basis: str
    #: Whole days, floored. Null unless `basis` is `projected` and `beyond_horizon` is
    #: false.
    days: int | None
    #: What this account spent per day over the window on calls, AI help and number
    #: rental (not one-off corrections) — the working behind `days`, so an owner who
    #: disagrees with "nine days" can see the ₹340 a day it came from.
    daily_burn_inr: Decimal | None
    #: How long we have actually been watching, in whole days. What makes `too_new`
    #: legible ("three days of history; we need seven") rather than a bare refusal.
    history_days: int
    #: True when the honest answer is "longer than we will put a number on".
    beyond_horizon: bool
    #: The window the burn was measured over and the floor it needed, published so the
    #: screen can say "over the last 30 days" without a second copy of the number.
    window_days: int
    min_history_days: int
    max_days: int


class DrawdownOut(Strict):
    """WHERE THE MONEY WENT, over the same window the runway was measured on.

    Every figure is POSITIVE and its direction is in the field name, never in a sign — a
    screen that had to decide whether `-340.00` was a debit or a correction of one is a
    screen that will eventually decide wrong.

    THERE IS NO MESSAGING BUCKET, and that is deliberate rather than missing: nothing on
    this platform debits the wallet for a WhatsApp message or an SMS, so a "Messaging"
    row reading ₹0.00 would be a category invented to look complete, and a client reading
    it would reasonably conclude they are being charged for messages.
    """

    calls_inr: Decimal
    ai_assist_inr: Decimal
    #: Operator corrections that took credit BACK. A correction that PUT credit back is
    #: money added and is counted in `added_inr`, where a client will look for it.
    adjustments_inr: Decimal
    #: Phone number rental debited in the window (D-665), its own line rather than part of
    #: `calls_inr`: a month with no calls still has it, and a client reading "Calls" for it
    #: would be told something false.
    number_rental_inr: Decimal
    #: The four outgoing buckets, summed — so the total on screen is by construction the
    #: sum of the rows beneath it.
    spent_inr: Decimal
    added_inr: Decimal
    refunded_inr: Decimal
    #: Credit that lapsed unused in the window ("Credit expired"). Left the balance, but was
    #: not spent, so it is not in `spent_inr`.
    expired_inr: Decimal


class WalletOut(Strict):
    """Everything the credits screen needs about the money, in one read."""

    tenant_id: UUID
    #: False when this account has no wallet at all (an invoiced client). The screen shows
    #: the retainer story instead of a balance about nothing, and never offers a top-up
    #: the intent route is bound to refuse with `topup_not_available`.
    prepaid: bool
    balance_inr: Decimal
    is_low: bool
    low_balance_threshold_inr: Decimal
    #: Whether the client chose `low_balance_threshold_inr`; false means it is WHYB Voice's.
    low_balance_alert_chosen: bool
    #: THE DIAL GATE'S OWN VERDICT (`compliance.service.credits_exhausted`) — asked, never
    #: re-derived here. It is not `balance <= 0`: that comparison is tier-blind, and a
    #: managed client's dialling does not stop for a wallet they never bought.
    outbound_stopped: bool
    runway: RunwayOut
    #: WHOLE MINUTES OF CALLING PER VOICE QUALITY, both always present, in catalogue order
    #: (D-547). It is no longer one number: a wallet is a queue of purchases, each priced
    #: at the rates it was sold at, so the minutes it still buys depend on which voice
    #: speaks them — and the pair is summed lot by lot at each lot's own frozen rate rather
    #: than by dividing one balance by one list price. `null` (the whole field) when no
    #: figure may be quoted at all: an invoiced client, or one whose calling is on us
    #: during a trial. Never a zero standing in for "we cannot say".
    minutes_left: list[TierMinutesOut] | None
    drawdown: DrawdownOut
    #: WHAT THIS CLIENT PAID FOR versus WHAT WE GAVE THEM, over the life of the wallet
    #: (D-535). The founder's own guardrail: a statement must distinguish credit they
    #: BOUGHT from credit we GAVE, so the screen can say so rather than showing one
    #: undifferentiated balance. Lifetime, unlike `drawdown`, which is the 30-day window —
    #: "how much of this did you fund" is a fact about the relationship.
    paid_inr: Decimal
    granted_inr: Decimal
    #: IS THIS CLIENT'S CALLING ON US, AND UNTIL WHEN (D-536)? Null for an account that has
    #: never had a trial. While it is `active`, `outbound_stopped` above is false whatever
    #: the balance says and `minutes_left` is null — the wallet is not what limits them —
    #: and this block is what lets the screen say why instead of showing a client with an
    #: empty wallet a service that is inexplicably still working.
    trial: WalletTrialOut | None


class TierMinutesOut(Strict):
    """One voice quality's runway, as the client's own screen reads it.

    THE CLIENT READS `label` AND NEVER `voice_tier`. "Clear" and "Studio" are the product
    names; `voice_tier` is the token the ledger, the lot splits and a support conversation
    about a row are conducted in, and it crosses the wire because the browser keys and
    orders by it — never because a screen should print it. Since 19 Sep 2026 the two
    differ only in case, which is deliberate: the token stopped being a vendor's name.
    """

    voice_tier: str
    label: str
    #: Whole minutes, floored. Zero is a real answer here (an empty or overdrawn wallet
    #: buys no minutes); "we cannot say" is the null on `minutes_left` itself.
    minutes: int


class WalletTrialOut(Strict):
    """The trial, as its own client reads it. Dates and a count; no cost, ever.

    What an OPERATOR sees on the same trial includes `cost_to_us_inr` — our real supplier
    cost — and that figure is commercially ours and has never appeared on a client panel
    (`billing/trial_routes.TrialStatusOut`). The client's equivalent is
    `usage_summary`'s `trial_absorbed_inr`, which is priced at the CLIENT'S OWN rate: what
    the service they are using is worth to them, not what it costs us to provide.
    """

    active: bool
    #: `active` / `converted` / `expired` / `stopped`, as stored — so a screen can say
    #: "your trial ended on the 3rd" rather than only "you are not on a trial".
    status: str
    days: int
    started_at: datetime
    ends_at: datetime
    #: Whole days left, rounded UP, or null once it is over. Four hours left reads "1 day":
    #: rounding down would tell somebody with a working service it had stopped.
    days_remaining: int | None
    ended_at: datetime | None
    #: True while this account is on a free trial it has not yet paid for (D-697): it may
    #: place test calls and build agents, and everything else opens on the first payment.
    test_calls_only: bool = False
    #: The free test-call minutes, and how many are left; null on a trial with no cap.
    free_minutes: int | None = None
    minutes_left: int | None = None


class WalletEntryOut(Strict):
    """One line of the wallet, as its owner reads it.

    Deliberately NOT `credit_routes.LedgerEntryOut` — and named apart from it for a
    second, mechanical reason: two different schemas under one name make FastAPI emit
    fully-qualified component names for BOTH, which would rename the admin console's
    generated type out from under `lib/api/credits.ts`. That one carries `reversible_inr`,
    which exists so an OPERATOR can be offered a correction with a ceiling on it. It is
    meaningless to a client, and publishing it here would invite a screen to render a
    control this realm does not have.
    """

    id: UUID
    #: SIGNED — negative took credit off the wallet. The sign is the only place direction
    #: lives, and the screen reads it off the DIGITS rather than through `Number()`.
    delta_inr: Decimal
    #: `topup` · `usage` · `adjustment` · `refund` · `bonus` · `grant`, as stored.
    #: `grant` is credit WHYB Voice gave this account with no payment behind it (D-535).
    reason: str
    ref: str | None
    balance_after_inr: Decimal
    occurred_at: datetime
    #: WHICH PAYMENT this row belongs to, or null when it is not a payment. It is what
    #: lets the screen offer a receipt beside the entry without doing string surgery on
    #: `ref` — a restated payment's own `ref` is `restated:<payment_ref>:<total>`, and
    #: taking that apart in a browser would be a second definition of "same payment".
    payment_ref: str | None
    #: THE LOT SPLITS THIS ROW DREW, verbatim as the ledger stored them (ADDENDUM 2 §2.1,
    #: `billing/lots.split_meta`) — `[]` for a row that drew none.
    #:
    #: Two shapes, told apart by `kind`, and the difference is not cosmetic: a `call` split
    #: carries `minutes`, `inr_per_min` and `voice_tier` and an `ai_assist` split carries
    #: NONE of the three, as ABSENT KEYS rather than nulls. A null rate would print as an
    #: empty rate beside a real charge. `lot_id` is likewise absent on the OVERDRAFT portion
    #: of either kind — those credits came off no lot, because there was none left.
    #:
    #: Passed through UNTOUCHED rather than re-typed into a model: `split_meta` is the one
    #: spelling of this shape and it already writes every figure as a decimal string
    #: (hard rule 7). A Pydantic model here would be a second declaration of the same union,
    #: free to drift from the writer, and its optional fields would serialise as nulls —
    #: which is the one thing the reader must not receive.
    lots: list[dict[str, str]]
    #: THE CLIENT-SAFE NAME OF WHAT THIS ROW IS, when `reason` alone would mislabel it, or
    #: null when it would not. A rental debit is a `usage` row like a call, so without this
    #: it reads as "Calls"; with it, "Phone number rental" (D-665). Never carries a cost,
    #: a carrier or a number.
    label: str | None


class WalletPaymentOut(Strict):
    """One payment, as the wallet holds it — the line a receipt is issued against."""

    payment_ref: str
    #: EVERYTHING that reference has credited, summed by the server across every row that
    #: belongs to it, including rows that have scrolled off this page.
    credited_inr: Decimal
    entries: int
    first_at: datetime


class LedgerOut(Strict):
    entries: list[WalletEntryOut]
    #: The payments behind the `topup` entries on this page, newest first. One line per
    #: payment however many ledger rows it took, which is what lets the screen offer
    #: exactly one receipt per payment.
    payments: list[WalletPaymentOut]


class TopUpAttemptOut(Strict):
    """A payment that was STARTED — including the ones that went nowhere.

    THE POINT OF THIS LIST is the rows a ledger cannot hold. A declined card moves no
    money, so it has no `credit_ledger` entry, so before it existed a client whose payment
    failed came back to a screen indistinguishable from one they had never touched.
    """

    id: UUID
    #: OUR reference — the one the client sees and quotes to us.
    receipt: str
    amount_inr: Decimal
    pack_id: str | None
    #: `settling` · `unfinished` · `captured` · `failed` — the SCREEN's word, derived
    #: server-side because it depends on a clock, so "how old is too old" has one
    #: definition rather than a timezone-dependent comparison in a browser.
    #:
    #: THERE IS DELIBERATELY NO `retryable` BESIDE IT. Trying again means starting a fresh
    #: top-up on `POST /v1/billing/topups/intent`, which is one control on one panel; a
    #: per-attempt retry flag would invite a SECOND control that starts a payment, and two
    #: controls that both mint an order is how a client ends up with two orders for one
    #: top-up. The provider's order id is likewise not published: nothing a client can do
    #: with it is safe, and it is an identifier of a payment (hard rule 6's neighbour).
    outcome: str
    started_at: datetime


class RefundInFlightOut(Strict):
    """A refund on its way back to the client: asked for, not yet processed. Once it
    processes it is a `refund` row on the ledger and leaves this list."""

    amount_inr: Decimal
    requested_at: datetime
    #: The upper end of the provider's normal refund time, in working days
    #: (`payments.REFUND_PROCESSING_DAYS`), so the screen states one promise.
    reaches_you_within_working_days: int
    #: The amount is already off the balance, held for this refund (`billing/refund_hold`).
    #: False only for a refund asked for before refunds were held.
    set_aside: bool


class ReceiptOut(Strict):
    """A RECEIPT for one payment. It is NOT a tax invoice and never says it is.

    The business is not registered for GST, being below the registration threshold
    (D-659), so `gst.supplier_identity().is_registered` is false on every deployment:
    there is no GSTIN to print, no tax is charged, and CGST s.32 forbids an unregistered
    person collecting any. `document_type` is therefore
    `receipt` — an acknowledgement that money was received — and the console renders its
    heading from THIS field, never from a literal, exactly as the monthly statement does.
    Nothing here carries a tax head, a rate, or an estimate of one.
    """

    document_type: str
    payment_ref: str
    amount_inr: Decimal
    received_at: datetime
    #: How many ledger rows the payment took. More than one means it was restated — the
    #: only place that is visible as such, and the reason `amount_inr` is the SUM.
    entries: int
    supplier_legal_name: str | None
    supplier_address: str | None
    organization_name: str
    organization_billing_email: str | None
    #: The sentence that says what this document is and is not. Server-owned, because a
    #: paraphrase in a browser would be a second statement about tax.
    note: str


#: What the receipt says about itself: money was received, and the one GST sentence every
#: client surface uses (`gst.GST_STATUS_SENTENCE`, D-659) — so no rate, no registration
#: that does not exist, and no second wording of the tax position.
RECEIPT_NOTE = f"This is a receipt for calling credit added to your account. {GST_STATUS_SENTENCE}"


def _drawdown_out(drawdown: Drawdown) -> DrawdownOut:
    """The four outgoing buckets allocated against the rounded total, so the rows a screen
    prints under "spent" add up to it: call debits carry sub-paisa digits."""
    spent = to_paise(drawdown.spent_inr)
    calls, ai_assist, adjustments, rental = allocate_paise(
        [
            drawdown.calls_inr,
            drawdown.ai_assist_inr,
            drawdown.adjustments_inr,
            drawdown.number_rental_inr,
        ],
        spent,
    )
    return DrawdownOut(
        calls_inr=calls,
        ai_assist_inr=ai_assist,
        adjustments_inr=adjustments,
        number_rental_inr=rental,
        spent_inr=spent,
        added_inr=to_paise(drawdown.added_inr),
        refunded_inr=to_paise(drawdown.refunded_inr),
        expired_inr=to_paise(drawdown.expired_inr),
    )


def _runway_out(runway: Runway) -> RunwayOut:
    """The dataclass `billing/wallet.py` computed, published.

    Separate from the dataclass on purpose: the wire shape carries the three CONSTANTS the
    projection was made under (`window_days`, `min_history_days`, `max_days`) so the
    screen can say "over the last 30 days" and "we need a week" without keeping its own
    copies of numbers that live in one module.
    """
    return RunwayOut(
        basis=runway.basis,
        days=runway.days,
        daily_burn_inr=(
            to_paise(runway.daily_burn_inr) if runway.daily_burn_inr is not None else None
        ),
        history_days=runway.history_days,
        beyond_horizon=runway.beyond_horizon,
        window_days=BURN_WINDOW_DAYS,
        min_history_days=MIN_BURN_HISTORY_DAYS,
        max_days=MAX_RUNWAY_DAYS,
    )


@router.get(
    "",
    response_model=WalletOut,
    openapi_extra=permission_meta("wallet:read"),
    summary="Balance, how long it lasts, and where the money went",
    description=(
        "The prepaid wallet as its owner reads it. `outbound_stopped` is the dial "
        "gate's own verdict, asked rather than re-derived; since D-551 it also decides "
        "INBOUND, because an exhausted wallet silences every answering agent "
        "(`agents.service.reconcile_inbound_answering`) — the field keeps its name "
        "because it is still the dial gate's answer, not a second predicate. "
        "`runway.days` is null whenever a projection may not honestly be asserted, and "
        "`runway.basis` says which reason."
    ),
)
async def read_wallet_summary(principal: WalletRead) -> WalletOut:
    """One read, one session, and the two VERDICTS asked from their owners.

    `prepaid` is the tier test and `outbound_stopped` is the compliance gate; both are
    resolved HERE and handed to `wallet.read_wallet`, which is what stops that module
    becoming a second credit gate — the one thing the founder's decision explicitly
    forbade ("be consistent with it, do NOT build a second credit check").
    """
    assert principal.tenant_id is not None
    tenant_id = principal.tenant_id

    async with tenant_session(tenant_id) as session:
        tier = await plan_tier_of(session, tenant_id)
        prepaid = tier in PREPAID_TIERS
        # ASKED, not re-derived. It is False for an invoiced client by the gate's own
        # rule, so this is also the answer for a tenant with no wallet.
        stopped = await credits_exhausted(session, tenant_id=tenant_id)
        alert_chosen = await chosen_low_balance_line(session, tenant_id=tenant_id)
        access = await read_trial_access(session, tenant_id=tenant_id)
        summary = await read_wallet(
            session,
            tenant_id=tenant_id,
            prepaid=prepaid,
            outbound_stopped=stopped,
            # NO RATE IS PASSED ANY MORE (D-547): the minutes this wallet still buys are
            # summed from its own lots at the rates each purchase froze, so there is no
            # live list price for this screen to be priced at and nothing for the caller
            # to choose. `read_wallet`'s docstring argues why that parameter's absence is
            # the fix rather than a simplification.
        )

    return WalletOut(
        tenant_id=tenant_id,
        prepaid=summary.prepaid,
        balance_inr=to_paise(summary.balance.amount_inr),
        is_low=summary.balance.is_low,
        low_balance_threshold_inr=to_paise(
            platform_low_balance_line() if alert_chosen is None else alert_chosen
        ),
        low_balance_alert_chosen=alert_chosen is not None,
        outbound_stopped=summary.outbound_stopped,
        runway=_runway_out(summary.runway),
        minutes_left=(
            None
            if summary.minutes_left is None
            else [
                TierMinutesOut(voice_tier=tier.voice_tier, label=tier.label, minutes=tier.minutes)
                for tier in summary.minutes_left
            ]
        ),
        drawdown=_drawdown_out(summary.drawdown),
        paid_inr=to_paise(summary.totals.paid_inr),
        granted_inr=to_paise(summary.totals.granted_inr),
        trial=(
            WalletTrialOut(
                active=summary.trial.is_active(at=datetime.now(UTC)),
                status=summary.trial.status,
                days=summary.trial.days,
                started_at=summary.trial.started_at,
                ends_at=summary.trial.ends_at,
                days_remaining=summary.trial.days_remaining(at=datetime.now(UTC)),
                ended_at=summary.trial.ended_at,
                test_calls_only=access is not None,
                free_minutes=summary.trial.free_minutes,
                minutes_left=access.minutes_left if access is not None else None,
            )
            if summary.trial is not None
            else None
        ),
    )


class LiveRateOut(Strict):
    """What the calls running now cost a minute (W9.3)."""

    #: Billed calls in progress now, at most 20 counted.
    calls: int
    #: Rupees a minute for those calls together, at the rate frozen on the credit the next
    #: minute comes from. Null when it cannot be said (no credit left to price from, a trial
    #: on us, or no call running).
    inr_per_min: Decimal | None


@router.get(
    "/live-rate",
    response_model=LiveRateOut,
    openapi_extra=permission_meta("billing:read"),
    summary="What the calls in progress now cost a minute",
    description=(
        "The calls in progress now, each priced at its voice's rate on the credit the next "
        "minute is drawn from. A test call on a free trial is not counted."
    ),
)
async def read_live_rate(principal: BillingRead) -> LiveRateOut:
    assert principal.tenant_id is not None
    async with tenant_session(principal.tenant_id) as session:
        rate = await live_rate(session, tenant_id=principal.tenant_id)
    return LiveRateOut(
        calls=rate.calls,
        inr_per_min=to_paise(rate.inr_per_min) if rate.inr_per_min is not None else None,
    )


def _splits_of(raw: object) -> list[dict[str, str]]:
    """`meta.lots` as the wire carries it, or `[]`.

    DEFENSIVE ON PURPOSE, and it is not a swallowed error. Every row this reads was written
    by `lots.split_meta`, so the shape is ours — but `meta` is JSONB on an APPEND-ONLY table
    that holds rows written by every earlier build of this product, and a client's own
    statement must not 500 because a row from before lots existed carries something else
    under that key. What cannot be read as a list of string-valued objects is reported as no
    splits, which is exactly what those rows have.

    Values are re-stringified rather than trusted: `split_meta` writes strings, and a
    number that somehow reached the column would otherwise cross the wire as a JSON number
    and be a float by the time a browser printed it (hard rule 7).
    """
    if not isinstance(raw, list):
        return []
    splits: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            return []
        splits.append({str(key): str(value) for key, value in item.items()})
    return splits


REFUND_HOLD_LABELS: Final = {
    REFUND_HOLD_KIND: REFUND_HOLD_LABEL,
    REFUND_HOLD_SETTLED_KIND: REFUND_HOLD_SETTLED_LABEL,
    REFUND_HOLD_RELEASED_KIND: REFUND_HOLD_RELEASED_LABEL,
}


def _entry_label(*, reason: str, kind: object) -> str | None:
    """The client-safe name for a row whose `reason` would mislabel it, else None.

    Keyed on the writer's own `meta.kind` constant, so a label exists only for a kind
    some writer actually stamps.
    """
    if reason == "usage" and kind == RENTAL_CHARGE_META_KIND:
        return RENTAL_CHARGE_LABEL
    if reason == "adjustment" and kind == CREDIT_EXPIRY_META_KIND:
        return CREDIT_EXPIRY_LABEL
    if reason == "bonus" and kind == PACK_BONUS_META_KIND:
        return PACK_BONUS_LABEL
    if reason == "bonus" and kind == PACK_BONUS_CLAWBACK_META_KIND:
        return PACK_BONUS_CLAWBACK_LABEL
    if reason == "adjustment" and isinstance(kind, str) and kind in REFUND_HOLD_LABELS:
        return REFUND_HOLD_LABELS[kind]
    return None


@router.get(
    "/ledger",
    response_model=LedgerOut,
    openapi_extra=permission_meta("wallet:read"),
    summary="The wallet's entries, newest first, with the payments behind them",
    description=(
        "Every movement on the wallet — payments, call usage, pack bonuses, operator "
        "corrections and refunds — newest first. `payments` carries one line per "
        "payment on the page, which is what a receipt is issued against."
    ),
)
async def read_wallet_ledger(
    principal: WalletRead,
    limit: Annotated[int, Query(ge=1, le=MAX_LEDGER_LIMIT)] = LEDGER_LIMIT,
) -> LedgerOut:
    """The same query shape the operator's wallet runs, minus the reversible amounts.

    `payment_ref` comes out of `service.PAYMENT_REF_SQL` rather than being taken apart
    from `ref` here: a restatement's `ref` is `restated:<payment_ref>:<total>`, so pairing
    a row with its payment by string surgery would be a second definition of "the same
    payment", free to drift from the write path's.
    """
    assert principal.tenant_id is not None
    tenant_id = principal.tenant_id

    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    # RLS already scopes this; `tenant_id` is in the predicate as well
                    # because it is what makes it an index scan on
                    # `ix_credit_ledger_tenant_recent` (the argument `read_credits`
                    # records), and because it makes the answer depend on the argument
                    # rather than on which session it was handed.
                    "SELECT id, delta, reason, ref, balance_after, occurred_at, "
                    f"{PAYMENT_REF_SQL}, meta->'lots', meta->>'kind' "
                    "FROM credit_ledger WHERE tenant_id = :tid "
                    "ORDER BY occurred_at DESC, id DESC LIMIT :limit"
                ),
                {"tid": tenant_id, "limit": limit},
            )
        ).all()
        # Totals summed over ALL of each payment's rows, on or off this page — a payment
        # restated long ago whose anchor has scrolled away would otherwise be published at
        # less than it credited, which is a lie about money on the document a client
        # downloads.
        payments = await recorded_payments(
            session,
            tenant_id=tenant_id,
            payment_refs=sorted({str(row[6]) for row in rows if row[6] is not None}),
        )

    return LedgerOut(
        entries=[
            WalletEntryOut(
                id=UUID(str(row[0])),
                delta_inr=to_paise(Decimal(str(row[1]))),
                reason=str(row[2]),
                ref=str(row[3]) if row[3] is not None else None,
                balance_after_inr=to_paise(Decimal(str(row[4]))),
                occurred_at=row[5],
                payment_ref=str(row[6]) if row[6] is not None else None,
                lots=_splits_of(row[7]),
                label=_entry_label(reason=str(row[2]), kind=row[8]),
            )
            for row in rows
        ],
        payments=[
            WalletPaymentOut(
                payment_ref=payment.payment_ref,
                credited_inr=to_paise(payment.credited_inr),
                entries=payment.rows,
                first_at=payment.first_at,
            )
            # Newest first, matching the ledger's own ordering, so two panels on one
            # screen never disagree about which way round time runs.
            for payment in sorted(payments.values(), key=lambda p: p.first_at, reverse=True)
        ],
    )


class WalletTierRunwayOut(Strict):
    """One voice quality's runway, on the lot panel's own read.

    `minutes_left` is a STRING, unlike `WalletOut.minutes_left`'s integer, and deliberately:
    this panel prints the server's figure verbatim beside two rates that are also strings,
    and one number in a row of money-shaped strings arriving as a JSON number is the one
    that gets `Number()`d somewhere downstream. `null` when the lots cannot answer — a real
    state (an empty wallet, or a rate this build cannot resolve), never a zero.
    """

    voice_tier: str
    label: str
    minutes_left: str | None


class WalletLotOut(Strict):
    """One open lot, as the CLIENT reads it: what is left, and what it is priced at.

    The vendor spellings (`clear_inr_per_min`) are the FIELD NAMES, which is the rule this
    repository keeps everywhere — a wire name, a column and a ledger value stay in the
    vendor's vocabulary because that is what an invoice is reconciled against. What a client
    READS is `tiers[].label` ("Clear", "Studio"), which is why the labels travel on the same
    payload rather than being guessed at from these keys.
    """

    lot_id: UUID
    opened_at: datetime
    credits_remaining: Decimal
    clear_inr_per_min: Decimal
    studio_inr_per_min: Decimal
    #: When the credit left on this purchase lapses (D-840); null when it does not expire.
    expires_at: datetime | None = None


class WalletLotsOut(Strict):
    """The lot queue, oldest first, and what it buys on each quality."""

    #: BOTH qualities, always, in catalogue order — a client shown only the one they use
    #: could not compare before switching an agent.
    tiers: list[WalletTierRunwayOut]
    #: Oldest first: the order they will be spent in, which is the whole point of showing
    #: them. Bounded by `limit`, because every purchase opens a lot and the list grows with
    #: what the client buys.
    lots: list[WalletLotOut]
    #: WHAT THE WALLET OWES, unsigned, `"0.00"` when it owes nothing. Published as its own
    #: positive figure rather than as a negative balance for `Drawdown`'s reason: a screen
    #: that has to decide what a minus sign means is a screen that will decide wrong.
    overdraft_inr: Decimal


#: How many open lots one read returns. Bounded because the list IS caller-controlled —
#: every top-up opens one — which is exactly the shape `check_list_bounds` exists for. Fifty
#: is `LEDGER_LIMIT`'s depth, so the queue and the history page together.
MAX_LOTS = 200


@router.get(
    "/lots",
    response_model=WalletLotsOut,
    openapi_extra=permission_meta("wallet:read"),
    summary="The wallet's open credit lots, oldest first, and the minutes they buy per voice",
    description=(
        "A wallet is a queue of purchases, not one balance: each carries the per-minute "
        "rates it was sold at, for each voice quality, and calls spend the oldest first. "
        "`tiers` is what the remaining credit buys on each quality — summed lot by lot at "
        "each lot's own rate, never one balance divided by one list price. `overdraft_inr` "
        "is what the wallet owes; the next top-up repays it before opening a lot."
    ),
)
async def read_wallet_lots(
    principal: WalletRead,
    limit: Annotated[int, Query(ge=1, le=MAX_LOTS)] = LEDGER_LIMIT,
) -> WalletLotsOut:
    """The queue, its runway and the overdraft — from ONE session.

    `wallet:read`, like every other route on this router: the balance and the runway are
    already visible to `staff` under that permission (the module docstring argues why it is
    not `billing:read`), and this is the same fact stated per purchase. Nothing here is a
    figure that permission does not already publish.
    """
    assert principal.tenant_id is not None
    tenant_id = principal.tenant_id

    async with tenant_session(tenant_id) as session:
        # THE RUNWAY PAIR, through the one function the credits screen and the low-balance
        # email also read (`wallet.tier_minutes`), so three surfaces cannot quote three
        # numbers for one wallet.
        tiers = await tier_minutes(session, tenant_id=tenant_id)
        lots = await read_open_lots(session, tenant_id=tenant_id)
        balance = await get_balance(session, tenant_id=tenant_id)

    return WalletLotsOut(
        tiers=[
            WalletTierRunwayOut(
                voice_tier=tier.voice_tier, label=tier.label, minutes_left=str(tier.minutes)
            )
            for tier in tiers
        ],
        lots=[
            WalletLotOut(
                lot_id=lot.lot_id,
                opened_at=lot.opened_at,
                credits_remaining=lot.credits_remaining,
                clear_inr_per_min=lot.clear_inr_per_min,
                studio_inr_per_min=lot.studio_inr_per_min,
                expires_at=lot.expires_at,
            )
            # `read_open_lots` already returns them in `(opened_at, id)` order — the FIFO
            # scan's own ordering, so this list is the order a call will spend them in.
            for lot in lots[:limit]
        ],
        # THE OVERDRAFT, from the ONE place it is defined: a negative balance IS the debt
        # (plan §2.3 invariant 1 — every lot is at zero and the difference is what is
        # owed), so it is negated here rather than re-derived from the lots, which by
        # definition have nothing left to derive it from.
        overdraft_inr=to_paise(max(-balance.amount_inr, Decimal("0"))),
    )


@router.get(
    "/topups",
    response_model=list[TopUpAttemptOut],
    openapi_extra=permission_meta("wallet:read"),
    summary="Payments that were started — including the ones that failed or never landed",
    description=(
        "A declined card moves no money, so it has no ledger entry. This is the list "
        "that shows it happened, so a client whose payment failed does not come back "
        "to a screen indistinguishable from one they never touched."
    ),
)
async def read_topup_attempts(principal: WalletRead) -> list[TopUpAttemptOut]:
    """Bounded at `ATTEMPT_LIMIT` with no `limit` parameter, deliberately.

    This is a "what happened just now" list, not a history: an attempt older than the ten
    newest is answered by the ledger (if it became money) or by nothing (if it did not),
    and offering a page size would invite a screen to ask for a year of failed cards.
    """
    assert principal.tenant_id is not None
    tenant_id = principal.tenant_id
    async with tenant_session(tenant_id) as session:
        attempts = await read_attempts(session, tenant_id=tenant_id, limit=ATTEMPT_LIMIT)
    return [
        TopUpAttemptOut(
            id=attempt.id,
            receipt=attempt.receipt,
            amount_inr=to_paise(attempt.amount_inr),
            pack_id=attempt.pack_id,
            outcome=attempt.outcome,
            started_at=attempt.started_at,
        )
        for attempt in attempts
    ]


@router.get(
    "/refunds",
    response_model=list[RefundInFlightOut],
    openapi_extra=permission_meta("wallet:read"),
    summary="Refunds on their way back to the client, not yet processed",
)
async def read_refunds_in_flight(principal: WalletRead) -> list[RefundInFlightOut]:
    """Bounded at `ATTEMPT_LIMIT` for `read_topup_attempts`' reason: a "what is happening
    now" list, not a history; a processed refund is on the ledger."""
    assert principal.tenant_id is not None
    tenant_id = principal.tenant_id
    async with tenant_session(tenant_id) as session:
        refunds = await refunds_in_flight(session, tenant_id=tenant_id, limit=ATTEMPT_LIMIT)
    return [
        RefundInFlightOut(
            amount_inr=to_paise(refund.amount_inr),
            requested_at=refund.requested_at,
            reaches_you_within_working_days=REFUND_PROCESSING_DAYS,
            set_aside=refund.set_aside,
        )
        for refund in refunds
    ]


@router.get(
    "/receipts/{payment_ref}",
    response_model=ReceiptOut,
    openapi_extra=permission_meta("wallet:read"),
    summary="A receipt for one payment — NOT a tax invoice",
    description=(
        "An acknowledgement that money was received against this reference. "
        f"{GST_STATUS_SENTENCE} `document_type` says what this document is and the "
        "console renders its heading from that field."
    ),
)
async def read_payment_receipt(payment_ref: str, principal: WalletRead) -> ReceiptOut:
    """One payment, or a 404 — and the 404 is the tenancy boundary doing its job.

    `recorded_payments` runs inside `tenant_session`, so a reference that belongs to
    another organization returns nothing here for the same reason a cross-tenant SELECT
    returns zero rows: the RLS policy, not a comparison this function makes.
    """
    assert principal.tenant_id is not None
    tenant_id = principal.tenant_id

    async with tenant_session(tenant_id) as session:
        # THE ORGANISATION IS READ FIRST, AND THE ORDER IS THE POINT. Read after the
        # payment, this branch is unreachable and untestable rather than safe:
        # `credit_ledger.tenant_id` carries `FOREIGN KEY ... REFERENCES organizations(id)
        # ON DELETE RESTRICT`, so a payment row PROVES its organisation exists, and a
        # `None` here could only mean the database had broken its own constraint. A guard
        # that can never fire is not protection, it is an untested line pretending to be
        # one — and the ratchet counts it as exactly that.
        #
        # Asked first, it guards something real: a principal naming an organisation this
        # deployment does not have. It also stops us looking up a payment for an
        # organisation that is not there, which is a round trip and an answer in the
        # wrong order ("no such payment" when the truth is "no such account").
        org = (
            await session.execute(
                text("SELECT name, billing_email FROM organizations WHERE id = :tid"),
                {"tid": tenant_id},
            )
        ).first()
        if org is None:
            raise ProblemError.not_found("Business")
        found = await recorded_payments(
            session, tenant_id=tenant_id, payment_refs=[payment_ref.strip()]
        )
        payment = found.get(payment_ref.strip())
        if payment is None:
            raise ProblemError.not_found("Payment")

    supplier = supplier_identity(get_settings())
    return ReceiptOut(
        # `receipt` unconditionally, and there is no branch here that could make it say
        # anything else: this document acknowledges money received for prepaid credit,
        # which is not a supply of service being invoiced. The GST fork lives on the
        # monthly statement (`billing/invoice.py`), where it belongs.
        document_type="receipt",
        payment_ref=payment.payment_ref,
        amount_inr=to_paise(payment.credited_inr),
        received_at=payment.first_at,
        entries=payment.rows,
        supplier_legal_name=supplier.legal_name,
        supplier_address=supplier.address,
        organization_name=str(org[0]),
        organization_billing_email=str(org[1]) if org[1] is not None else None,
        note=RECEIPT_NOTE,
    )


#: The write is the client's own sign-in only, like `PUT /v1/billing/caps`: the line is
#: the client's instruction about when to be told, not ours.
AlertWrite = Annotated[Principal, Depends(requires("org:manage", realm="client"))]


class LowBalanceAlertIn(Strict):
    """`null` returns to WHYB Voice's line; `"0"` switches the low warning off. Money is a
    decimal string, never a JSON float (hard rule 7)."""

    threshold_inr: Decimal | None = Field(
        ge=0, le=LOW_BALANCE_ALERT_MAX_INR, max_digits=12, decimal_places=2
    )

    @field_validator("threshold_inr", mode="before")
    @classmethod
    def _never_a_float(cls, value: object) -> object:
        return refuse_json_float(value)


class LowBalanceAlertOut(Strict):
    #: The line in force, chosen or WHYB Voice's.
    threshold_inr: Decimal
    chosen: bool


@router.put(
    "/low-balance-alert",
    response_model=LowBalanceAlertOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Choose the balance at which you are warned that credit is running low",
    description=(
        "Sets the rupee balance below which the low-credit warning is sent and shown. "
        '`null` returns to WHYB Voice\'s line; `"0"` stops the low warning (the warning '
        "that credit has run out is always sent). Nothing is charged."
    ),
)
async def set_low_balance_alert(
    payload: LowBalanceAlertIn, request: Request, principal: AlertWrite
) -> LowBalanceAlertOut:
    assert principal.tenant_id is not None
    async with tenant_session(principal.tenant_id) as session:
        previous = await set_low_balance_line(
            session, tenant_id=principal.tenant_id, threshold_inr=payload.threshold_inr
        )
        await write_audit(
            session,
            action="billing.low_balance_alert.set",
            actor=principal,
            tenant_id=principal.tenant_id,
            object_type="organization",
            object_id=str(principal.tenant_id),
            ip=client_request_ip(request),
            summary={
                "threshold_inr": None
                if payload.threshold_inr is None
                else str(to_paise(payload.threshold_inr)),
                "was": None if previous is None else str(to_paise(previous)),
            },
        )
        line = await low_balance_line(session, tenant_id=principal.tenant_id)
    return LowBalanceAlertOut(
        threshold_inr=to_paise(line), chosen=payload.threshold_inr is not None
    )


__all__ = [
    "MAX_LEDGER_LIMIT",
    "MAX_LOTS",
    "RECEIPT_NOTE",
    "ReceiptOut",
    "WalletEntryOut",
    "WalletOut",
    "WalletPaymentOut",
    "router",
]
