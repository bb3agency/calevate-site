"""The prepaid wallet, as its owner reads it: how much, how long, where it went.

**WHY THIS MODULE EXISTS AND WHAT IT DELIBERATELY DOES NOT DO.**

The wallet already had an ADMIN read (`credit_routes.read_credits`) and no client one, so
the person whose money it is could not see their own balance, their own ledger, or the
payment that failed last night. This is that read. It is a READ-ONLY module: nothing here
writes, nothing here decides whether a call may be placed, and there is no second credit
check anywhere in it. `compliance.service.credits_exhausted` is the one gate and this
module ASKS it (`WalletSummary.outbound_stopped`) rather than re-deriving the same
comparison a second time — the defect `SELF_SERVE_TIERS` was extracted to end.

**THE THREE NUMBERS AN OWNER ACTUALLY WANTS, and the honesty rule each one carries.**

1. **How long will this last.** A rupee balance means nothing to a clinic owner; "about
   nine days" does. It is computed from THIS ACCOUNT'S OWN DEBITS over a trailing window
   (`BURN_WINDOW_DAYS`) — never from a list rate, never from a fleet average — and when
   there is not enough history to divide by, the answer is `None` and the screen says so.
   A projection invented out of two days of data is worse than no projection, because it
   is the number the owner plans around.

2. **Minutes of calling, PER VOICE QUALITY.** The other half of the same question, and the
   one that is answerable on day one — but it is no longer ONE number, because a wallet is
   no longer one balance at one rate. Since D-547 it is a queue of LOTS, each carrying the
   two per-minute rates (Clear, Studio) frozen on the purchase that bought it, so the
   answer is summed lot by lot at each lot's own rate: `billing/lots.runway()`, the same
   FIFO queue a call is actually charged from.

   ⚠ **THIS USED TO DIVIDE ONE BALANCE BY ONE LIVE LIST RATE** (`service.prepaid_minutes_left`,
   now deleted) and the two disagree wherever a client bought at a rate the card no longer
   offers — which is the whole point of buying a bigger pack. A wallet holding a ₹15,000
   pack's credit at ₹4.70/min was told its runway at today's ₹5.00 list price, understating
   it by 6%; the same division on a Studio-voice client overstated it by the width of the
   Studio premium. The figure that mattered was the second one, because the LOW-BALANCE
   WARNING quotes it (`workers/wallet_alerts.py`), so the email that says "about N more
   minutes" was wrong in the direction that stops a client's calling sooner than they
   planned for.

3. **Where it went.** The debits of the trailing window, split by what caused them. The
   split is over `credit_ledger` rather than `usage_events` because this screen is about
   the WALLET: what a client wants explained is why the balance moved, and the ledger is
   the only place that is authoritative.

   **THERE ARE EXACTLY FOUR OUTGOING BUCKETS, AND MESSAGING IS NOT ONE.** Calls
   (`reason='usage'` with no meta kind — `service.charge_for_call`), AI assistance
   (`reason='usage'` with `meta->>'kind' = ai_quota.OVERAGE_META_KIND` — a block of extra
   dashboard-AI allowance the owner chose to buy), operator adjustments, and phone number
   rental (`meta->>'kind' = number_rental.RENTAL_CHARGE_META_KIND`, D-665). Messaging is
   NOT billed to the wallet on this platform — no writer anywhere debits credits for a
   WhatsApp message or an SMS — so a "Messaging" row reading ₹0.00 would be a category
   invented to look complete, and a client who saw it would reasonably conclude they are
   being charged for messages. The screen says which things draw the wallet down instead.

**MONEY NEVER LEAVES THIS PROCESS AS ANYTHING BUT AN EXACT DECIMAL** (hard rule 7). Every
figure below is `Decimal`, summed in SQL over `NUMERIC`, quantized once through
`service.to_paise`, and published as a string. No arithmetic on any of it happens in a
browser — which is why the breakdown is summed here rather than by subtracting rows on a
screen.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.billing.ai_quota import OVERAGE_META_KIND
from apps.api.billing.credit_expiry import CREDIT_EXPIRY_META_KIND
from apps.api.billing.engine_minutes import client_voice_tier
from apps.api.billing.lots import read_open_lots
from apps.api.billing.lots import runway as lot_runway
from apps.api.billing.number_rental import RENTAL_CHARGE_META_KIND
from apps.api.billing.rates import VOICE_TIERS, VoiceTier, voice_tier_label
from apps.api.billing.refund_hold import REFUND_HOLD_KINDS
from apps.api.billing.service import (
    CREDIT_EXPIRY_RESTATED_META_KIND,
    Balance,
    CreditTotals,
    credit_totals,
    get_balance,
)
from apps.api.billing.trials import TrialState, read_trial
from apps.api.core.logging import get_logger

log = get_logger(__name__)

#: How far back the burn rate and the breakdown look.
#:
#: THIRTY DAYS, NOT A BILLING MONTH, and the difference is the whole point of the number.
#: A billing month answers "what will I be invoiced"; this answers "at the rate I am
#: going, when do I run out", and on the 2nd of a month a month-to-date rate is computed
#: from one day. A trailing window is the same length of evidence on every day of the
#: month, which is what makes the projection stable enough to plan around.
BURN_WINDOW_DAYS: Final = 30

#: The least history that may be divided by.
#:
#: Below this the answer is "not enough yet" and the screen says so. Seven days because
#: calling is WEEKLY-seasonal for the businesses this product sells to — a clinic is busy
#: on Saturday and shut on Sunday — so a window shorter than a week projects the day it
#: happened to cover. It is a floor on the OBSERVATION PERIOD (how long we have been
#: watching), never on the number of entries: an account that made two calls in three
#: weeks has plenty of history and a very low burn, and that is a true answer.
MIN_BURN_HISTORY_DAYS: Final = 7

#: The ceiling put on a projected runway before it is published.
#:
#: An account that spent ₹3 last month and holds ₹5,000 projects to years, and "your
#: credit lasts until 2029" is a true division and a useless sentence — it also invites an
#: owner to stop watching a balance that a single busy week can empty. Beyond this the
#: screen says "more than a year" rather than a figure.
MAX_RUNWAY_DAYS: Final = 365

#: How many top-up attempts and ledger entries one read may return. Bounded because every
#: list in this repository is (`scripts/check_list_bounds.py`); the ledger's own page size
#: matches `credit_routes.DEFAULT_LIMIT` so the client's ledger and the operator's show the
#: same depth of history and a support call is not two different screens.
LEDGER_LIMIT: Final = 50
ATTEMPT_LIMIT: Final = 10

#: How long an attempt with no outcome is still worth showing as "settling" rather than as
#: something that quietly did not happen.
#:
#: Razorpay's own retry ladder for a webhook it could not deliver runs for hours, and a UPI
#: collect request can sit unanswered while the payer finds their phone, so a few minutes
#: would call a live payment dead. A day is past every one of those and is still inside the
#: span in which an owner remembers paying.
PENDING_GRACE_HOURS: Final = 24


#: THE FOUR OUTGOING BUCKETS, as SQL select-list expressions over `credit_ledger`'s own
#: `delta`, `reason` and `meta` — calls, dashboard-AI blocks, operator corrections and
#: phone number rental, in that order, then lapsed credit (`_EXPIRY_KIND_SQL`), which is
#: not spend. New columns go last so earlier column positions hold. ONE spelling, read
#: by the trailing-window drawdown below and by the daily spend series
#: (`billing/history.py`), so "what left the wallet" has one definition and the series
#: sums to the drawdown for the same window by construction.
#:
#: The AI and rental buckets are separated by `meta->>'kind'` rather than by another
#: ledger `reason`, because that is how their writers distinguish them
#: (`ai_quota.purchase_ai_overage`, `number_rental.charge_number_rental`); the calls bucket
#: is every other `usage` row. Binds `:ai_kind`; the rental kind is a module constant.
_RENTAL_KIND_SQL: Final = f"'{RENTAL_CHARGE_META_KIND}'"
#: Credit a lot lost when it lapsed (`credit_expiry.expire_lot`). It is an `adjustment` row
#: but nothing was bought with it, so it is NOT spend: counting it would put a lapse on the
#: spend chart, the cost per lead and the daily summary. It is the fifth column of
#: `DRAWDOWN_BUCKETS_SQL`, which no reader adds into what was spent.
_EXPIRY_KIND_SQL: Final = f"'{CREDIT_EXPIRY_META_KIND}'"
#: Lapsed credit GIVEN BACK (founder, 23 Nov 2026): a `credit_expiry_restated` row, or an
#: operator's credit-back naming an expiry row in `corrects_entry_id`. The row stays its
#: own compensating entry (hard rule 4); readers show it as reducing "credit expired" in
#: the window it lands in, never as "credit added". Counted where it lands rather than in
#: the month of the lapse, so a closed month's statement never changes after the fact and
#: a window's figures still sum to the balance movement over it. Binds `:tid`.
#: COALESCE(..., FALSE) because a row with no `kind` or no `corrects_entry_id` makes the
#: OR NULL, and `NOT (NULL)` in `CREDIT_ADDED_SQL` would drop it from credit added.
_RESTORED_SQL: Final = (
    "delta > 0 AND reason = 'adjustment' AND COALESCE("
    f"(meta->>'kind') = '{CREDIT_EXPIRY_RESTATED_META_KIND}' "
    "OR (meta->>'corrects_entry_id') IN (SELECT CAST(x.id AS text) FROM credit_ledger x "
    "WHERE x.tenant_id = :tid AND x.reason = 'adjustment' "
    f"AND x.meta->>'kind' = {_EXPIRY_KIND_SQL}), FALSE)"
)
#: The rows of a refund's set-aside (`refund_hold`): the hold, and the row that settles or
#: releases it. They are refund money, so they are counted with refunds (`REFUNDED_SQL`)
#: and never as an operator correction or as credit added.
_REFUND_HOLD_KINDS_SQL: Final = "(" + ", ".join(f"'{k}'" for k in REFUND_HOLD_KINDS) + ")"
_REFUND_HOLD_ROW_SQL: Final = (
    f"reason = 'adjustment' AND COALESCE(meta->>'kind', '') IN {_REFUND_HOLD_KINDS_SQL}"
)
DRAWDOWN_BUCKETS_SQL: Final = (
    "COALESCE(SUM(-delta) FILTER ("
    "  WHERE delta < 0 AND reason = 'usage'"
    "  AND (meta->>'kind') IS DISTINCT FROM :ai_kind"
    f"  AND (meta->>'kind') IS DISTINCT FROM {_RENTAL_KIND_SQL}), 0), "
    "COALESCE(SUM(-delta) FILTER ("
    "  WHERE delta < 0 AND reason = 'usage'"
    "  AND (meta->>'kind') = :ai_kind), 0), "
    "COALESCE(SUM(-delta) FILTER (WHERE delta < 0 AND reason = 'adjustment'"
    f"  AND (meta->>'kind') IS DISTINCT FROM {_EXPIRY_KIND_SQL}"
    f"  AND NOT ({_REFUND_HOLD_ROW_SQL})), 0), "
    "COALESCE(SUM(-delta) FILTER ("
    "  WHERE delta < 0 AND reason = 'usage'"
    f"  AND (meta->>'kind') = {_RENTAL_KIND_SQL}), 0), "
    # The fifth column: credit that lapsed unused, net of lapsed credit given back in the
    # same window (`_RESTORED_SQL`). Never summed into spend.
    "COALESCE(SUM(-delta) FILTER (WHERE delta < 0 AND reason = 'adjustment'"
    f"  AND (meta->>'kind') = {_EXPIRY_KIND_SQL}), 0)"
    f" - COALESCE(SUM(delta) FILTER (WHERE {_RESTORED_SQL}), 0)"
)

#: Credit that LANDED: payments, pack bonuses, positive adjustments and goodwill grants
#: (D-535). Shared with the statement list's "credit added" for the reason above. Lapsed
#: credit given back is not credit added: it reduces "credit expired" instead.
CREDIT_ADDED_SQL: Final = (
    "COALESCE(SUM(delta) FILTER ("
    "  WHERE delta > 0 AND reason IN ('topup', 'bonus', 'adjustment', 'grant')"
    f"  AND NOT ({_RESTORED_SQL}) AND NOT ({_REFUND_HOLD_ROW_SQL})), 0)"
)

#: Money on its way back to, or returned to, the client's own card or bank: refunds, and
#: the credit set aside for one (net of a set-aside given back), so a window holding the
#: set-aside and the refund that settles it counts the refund once.
REFUNDED_SQL: Final = (
    "COALESCE(SUM(-delta) FILTER (WHERE (delta < 0 AND reason = 'refund') "
    f"OR ({_REFUND_HOLD_ROW_SQL})), 0)"
)


@dataclass(frozen=True, slots=True)
class Runway:
    """How long the balance lasts, and how confident we are entitled to be about it.

    `days` is `None` whenever it may not be asserted, and `basis` says WHICH reason —
    because "you have not been using this long enough for us to tell" and "you are not
    spending anything" are different sentences to a person deciding whether to top up.
    """

    #: `projected` — a real division of the balance by an observed daily burn.
    #: `no_burn` — enough history, and nothing has been spent in the window.
    #: `too_new` — fewer than `MIN_BURN_HISTORY_DAYS` of history to divide by.
    #: `empty` — the balance is zero or below; there is no runway to project.
    basis: str
    #: Whole days, floored (a partial day is not a day you can plan a campaign in), or
    #: `None` on every basis but `projected`.
    days: int | None
    #: What this account spent per day over the window, or `None` when it may not be
    #: divided by. Published so the screen can show the working rather than only the
    #: conclusion — an owner who disagrees with "nine days" can see the ₹340 a day it came
    #: from and knows immediately whether the platform or their memory is wrong.
    daily_burn_inr: Decimal | None
    #: How long we have actually been watching, in whole days. It is what makes `too_new`
    #: legible ("we have three days of history; we need seven") instead of a bare refusal.
    history_days: int
    #: True when the honest answer is "longer than we will put a number on"
    #: (`MAX_RUNWAY_DAYS`). `days` is None here too — the screen says "more than a year".
    beyond_horizon: bool


@dataclass(frozen=True, slots=True)
class Drawdown:
    """What took money OFF the wallet in the window, and what put money on.

    Every figure is positive and its DIRECTION is in the field name, not in a sign — a
    screen that had to decide whether `-340.00` meant a debit or a correction of one is a
    screen that will eventually decide wrong. `spent_inr` is the sum of the four outgoing
    buckets exactly, computed here so no browser subtracts rupee strings to find it.
    """

    calls_inr: Decimal
    ai_assist_inr: Decimal
    #: Operator corrections that took credit BACK. A positive adjustment is money added and
    #: is counted in `added_inr` below, where a client will look for it.
    adjustments_inr: Decimal
    spent_inr: Decimal
    #: Payments, pack bonuses and positive adjustments that landed in the window.
    added_inr: Decimal
    #: Money returned to the client's own card or bank in the window.
    refunded_inr: Decimal
    #: Phone number rental debited in the window (D-665).
    number_rental_inr: Decimal
    #: Credit that lapsed unused in the window. It left the balance but was not spent, so
    #: it is not in `spent_inr`.
    expired_inr: Decimal = Decimal("0")


@dataclass(frozen=True, slots=True)
class TopUpAttemptRow:
    """One started payment, whatever became of it. NOT money — see `models.TopUpAttempt`."""

    id: UUID
    receipt: str
    provider_order_id: str | None
    provider_payment_id: str | None
    amount_inr: Decimal
    pack_id: str | None
    #: `created` / `captured` / `failed`, as stored.
    status: str
    #: The SCREEN's word, derived here rather than in the browser because it depends on a
    #: clock: a `created` attempt is `settling` inside `PENDING_GRACE_HOURS` and
    #: `unfinished` after it. Deriving it server-side keeps the definition of "old" in one
    #: place and out of a timezone-dependent comparison in a browser.
    outcome: str
    started_at: datetime


@dataclass(frozen=True, slots=True)
class TierMinutes:
    """What ONE voice quality's minutes are worth to this wallet right now (D-547 Q7).

    `label` is the CLIENT'S word for the tier — "Clear", "Studio" — resolved from
    `billing/rates.voice_tier_label` and carried beside the figure so no screen and no
    email has to keep its own copy of the naming rule. `voice_tier` is the wire spelling,
    which is what a ledger row and a `meta.lots` split are reconciled against.

    ⚠ **THE FIELD WAS CALLED `provider` UNTIL 19 SEP 2026 AND ITS DOCSTRING SAID IT WAS
    RECONCILED AGAINST A VENDOR INVOICE.** It never held a vendor: it held the RUNG, which
    was simply spelled with a vendor's name at the time. Both halves are fixed together —
    a field called `provider` carrying `"clear"` would have been the same confusion one
    layer up from the one the rename removes.

    `minutes` is floored, never rounded, for the reason `lots.runway` quantizes down: a
    minute quoted that the wallet cannot cover is discovered mid-call.
    """

    voice_tier: VoiceTier
    label: str
    minutes: int


@dataclass(frozen=True, slots=True)
class WalletSummary:
    """Everything the credits screen needs about the money, in one read."""

    balance: Balance
    #: `compliance.service.credits_exhausted`'s verdict — ASKED, never re-derived. It is
    #: not `balance.is_exhausted`: that predicate is tier-blind, and a managed client's
    #: dialling does not stop for a wallet they never bought.
    outbound_stopped: bool
    #: Does this account HAVE a wallet at all (`rates.PREPAID_TIERS`)? A managed client is
    #: invoiced against a retainer, and offering them a balance would be a number about
    #: nothing.
    prepaid: bool
    runway: Runway
    #: BOTH voice qualities, in catalogue order, or `None` when no minutes figure may be
    #: quoted at all (an invoiced client, or one whose calling is on us during a trial).
    #: Never a shorter list: a client shown only the quality they happen to use today could
    #: not compare the two before switching an agent.
    minutes_left: tuple[TierMinutes, ...] | None
    drawdown: Drawdown
    #: BOUGHT versus GIVEN, over the whole life of the wallet (D-535). The founder's own
    #: guardrail on granting credit out of nothing: *"a client's statement must distinguish
    #: credit they BOUGHT from credit we GAVE"*. Lifetime rather than windowed, unlike
    #: `drawdown` — "how much of this did you fund" is a fact about the relationship, and a
    #: client checking a statement against their own books is adding up every payment they
    #: ever made. `service.credit_totals` is the one definition, shared with the operator's
    #: own wallet panel so two screens cannot disagree about one wallet.
    totals: CreditTotals
    #: Is this client's calling on us right now, and until when (D-536)? `None` for every
    #: account that has never had a trial. When it is present and active, `outbound_stopped`
    #: above is False whatever the balance says — the trial arm lives inside
    #: `credits_exhausted`, so this field EXPLAINS that verdict rather than competing with
    #: it, and no screen has to re-derive why a wallet at zero is still dialling.
    trial: TrialState | None


def _floor_days(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_DOWN))


async def read_runway(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    balance: Balance,
    now: datetime | None = None,
) -> tuple[Runway, Drawdown]:
    """The burn rate, the projection and the breakdown — from ONE pass over the window.

    One query, not four, and that is not only a performance choice: the buckets and the
    burn have to be measured over exactly the same rows, or the screen shows a breakdown
    that does not add up to the spending the projection was computed from. Summed in SQL
    over `NUMERIC` so the addition happens in the one place with an exact decimal type.

    `now` is injectable because a projection is a function of the clock and a test that
    could not fix the clock would be a test of `datetime.now()`.
    """
    at = now or datetime.now(UTC)
    since = at - timedelta(days=BURN_WINDOW_DAYS)

    row = (
        await session.execute(
            text(
                # RLS already scopes this; `tenant_id` is in the predicate as well because
                # it is what makes it an index scan on `ix_credit_ledger_tenant_recent`
                # (the same argument `read_credits` records), and because it makes the
                # answer depend on the argument rather than on which session it was handed.
                f"SELECT {DRAWDOWN_BUCKETS_SQL}, {CREDIT_ADDED_SQL}, "
                f"{REFUNDED_SQL} "
                "FROM credit_ledger "
                "WHERE tenant_id = :tid AND occurred_at >= :since"
            ),
            {"tid": tenant_id, "since": since, "ai_kind": OVERAGE_META_KIND},
        )
    ).first()
    # `Decimal(str(...))` on every column, never `Decimal(...)` — the convention every
    # other NUMERIC read in this tree keeps (`service._newest_balance` argues it): the day
    # a driver hands back a float, `Decimal(340.10)` carries the binary error into a figure
    # a client checks against their own books.
    sums = tuple(Decimal(str(value)) for value in row) if row is not None else (Decimal("0"),) * 7
    calls, ai_assist, adjustments, rental, expired, added, refunded = sums
    drawdown = Drawdown(
        calls_inr=calls,
        ai_assist_inr=ai_assist,
        adjustments_inr=adjustments,
        # Summed HERE, from the four buckets that were just measured, so the total on the
        # screen is by construction the sum of the rows beneath it — the identity
        # `usage_summary` keeps for the same reason, rather than a second aggregate that
        # can round differently from its own parts.
        spent_inr=calls + ai_assist + adjustments + rental,
        added_inr=added,
        refunded_inr=refunded,
        number_rental_inr=rental,
        expired_inr=expired,
    )

    # HOW LONG WE HAVE BEEN WATCHING. The first entry on the wallet, floored to whole days
    # and capped at the window — an account with two years of history has thirty days of
    # EVIDENCE here, because that is all the sum above measured, and dividing thirty days
    # of spending by seven hundred days would report a burn an order of magnitude low.
    first_at = (
        await session.execute(
            text("SELECT MIN(occurred_at) FROM credit_ledger WHERE tenant_id = :tid"),
            {"tid": tenant_id},
        )
    ).scalar()
    if first_at is None:
        observed_days = 0
    else:
        elapsed = (at - first_at).total_seconds() / 86400.0
        observed_days = min(int(elapsed), BURN_WINDOW_DAYS)

    if balance.is_exhausted:
        # Nothing to project. Said as its own basis rather than as "0 days", because an
        # owner reading a zero wants to know it is empty NOW, not that it will be soon.
        return (
            Runway(
                basis="empty",
                days=None,
                daily_burn_inr=None,
                history_days=observed_days,
                beyond_horizon=False,
            ),
            drawdown,
        )
    if observed_days < MIN_BURN_HISTORY_DAYS:
        return (
            Runway(
                basis="too_new",
                days=None,
                daily_burn_inr=None,
                history_days=observed_days,
                beyond_horizon=False,
            ),
            drawdown,
        )
    # THE BURN IS WHAT THE ACCOUNT CONSUMES: calls, AI help and the number rental. An
    # adjustment is an operator's one-off act on the wallet (a mis-recorded payment taken
    # back, a dispute hold, lapsed credit), so dividing it across the window projected a
    # ₹10,000 correction as ₹333 a day of spending for a month and shortened the runway by
    # that much. It stays in `spent_inr`, which says what left the wallet; refunds are left
    # out of both for the same reason.
    consumed = drawdown.calls_inr + drawdown.ai_assist_inr + drawdown.number_rental_inr
    if consumed <= 0:
        return (
            Runway(
                basis="no_burn",
                days=None,
                # ZERO, not None: "we watched for a month and you spent nothing" is a
                # measurement, and it is a different statement from "we could not measure".
                daily_burn_inr=Decimal("0"),
                history_days=observed_days,
                beyond_horizon=False,
            ),
            drawdown,
        )

    daily = consumed / Decimal(observed_days)
    projected = _floor_days(balance.amount_inr / daily)
    if projected > MAX_RUNWAY_DAYS:
        return (
            Runway(
                basis="projected",
                days=None,
                daily_burn_inr=daily,
                history_days=observed_days,
                beyond_horizon=True,
            ),
            drawdown,
        )
    return (
        Runway(
            basis="projected",
            days=projected,
            daily_burn_inr=daily,
            history_days=observed_days,
            beyond_horizon=False,
        ),
        drawdown,
    )


async def read_attempts(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    now: datetime | None = None,
    limit: int = ATTEMPT_LIMIT,
) -> list[TopUpAttemptRow]:
    """The newest top-up attempts, newest first — including the ones that went nowhere.

    THE POINT OF THIS READ is the rows a ledger cannot hold. A declined card moves no
    money, so it has no `credit_ledger` entry, so before `topup_attempts` existed a client
    whose payment failed came back to a screen indistinguishable from one they had never
    touched. `outcome` is derived against the clock here rather than in the browser, so
    "how old is too old" has one definition (`PENDING_GRACE_HOURS`).
    """
    at = now or datetime.now(UTC)
    rows = (
        await session.execute(
            text(
                "SELECT id, receipt, provider_order_id, provider_payment_id, amount_inr, "
                "pack_id, status, created_at FROM topup_attempts "
                "WHERE tenant_id = :tid ORDER BY created_at DESC, id DESC LIMIT :limit"
            ),
            {"tid": tenant_id, "limit": limit},
        )
    ).all()
    out: list[TopUpAttemptRow] = []
    for row in rows:
        status = str(row[6])
        started = row[7]
        if status == "created":
            aged_out = (at - started) > timedelta(hours=PENDING_GRACE_HOURS)
            outcome = "unfinished" if aged_out else "settling"
        else:
            outcome = status
        out.append(
            TopUpAttemptRow(
                id=UUID(str(row[0])),
                receipt=str(row[1]),
                provider_order_id=str(row[2]) if row[2] is not None else None,
                provider_payment_id=str(row[3]) if row[3] is not None else None,
                amount_inr=Decimal(str(row[4])),
                pack_id=str(row[5]) if row[5] is not None else None,
                status=status,
                outcome=outcome,
                started_at=started,
            )
        )
    return out


async def attempt_paid(session: AsyncSession, *, tenant_id: UUID, receipt: str) -> bool:
    """Has a payment been taken on the order behind this receipt? `authorized` counts: with
    auto-capture it becomes `captured` within moments, and the order already holds it."""
    return (
        await session.execute(
            text(
                "SELECT 1 FROM topup_attempts WHERE tenant_id = :tid AND receipt = :receipt "
                "AND status IN ('captured', 'authorized')"
            ),
            {"tid": tenant_id, "receipt": receipt},
        )
    ).first() is not None


async def record_attempt(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    receipt: str,
    amount_inr: Decimal,
    provider_order_id: str | None,
    pack_id: str | None,
) -> None:
    """Remember that a top-up was started. Idempotent on the receipt, by the index.

    `ON CONFLICT … DO UPDATE` rather than `DO NOTHING` for one reason: the intent route is
    idempotent on the receipt and replays a stored response, but a deployment can gain the
    API secret between two clicks in the same 15-minute window, and the second click is
    then the one that has an order id. Filling it in is right; overwriting a status is
    not, so `status` is deliberately absent from the SET list — a captured payment stays
    captured however many times the intent behind it is replayed.

    **THIS IS NOT MONEY AND MAY NOT REFUSE A PAYMENT.** It is called from the intent route
    after the order exists, and a failure to write it must never turn a live order into an
    error the client sees — so the caller runs it in its own session and swallows nothing
    silently: see `payment_routes.create_topup_intent`.
    """
    await session.execute(
        text(
            "INSERT INTO topup_attempts "
            "(id, tenant_id, receipt, provider_order_id, amount_inr, pack_id, status) "
            "VALUES (gen_random_uuid(), :tid, :receipt, :order_id, :amount, :pack, 'created') "
            "ON CONFLICT (tenant_id, receipt) DO UPDATE SET "
            "provider_order_id = COALESCE(EXCLUDED.provider_order_id, "
            "topup_attempts.provider_order_id), "
            "updated_at = now()"
        ),
        {
            "tid": tenant_id,
            "receipt": receipt,
            "order_id": provider_order_id,
            "amount": amount_inr,
            "pack": pack_id,
        },
    )


async def settle_attempt(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    order_id: str | None,
    payment_id: str | None,
    status: str,
) -> None:
    """Mark the attempt behind a provider event `captured` or `failed`.

    Keyed on the ORDER id, which is what both events carry and what our own row already
    holds. A payment we have no attempt row for (an order created before this table
    existed, or a payment made outside our checkout) updates nothing and is not an error:
    the wallet is credited by the ledger either way, and this table is a narrative, not a
    prerequisite.

    **`captured` IS TERMINAL AND `failed` MAY NOT OVERWRITE IT.** Razorpay's own
    documentation for its in-modal retry means a `payment.failed` for one attempt can be
    followed by a success on the same ORDER; the predicate below refuses to move a row out
    of `captured`, so a failed first card never re-labels a paid order as failed. The
    reverse is allowed on purpose — a `created` or `failed` row becoming `captured` is the
    money arriving, and that must always win.
    """
    if order_id is None:
        return
    await session.execute(
        text(
            "UPDATE topup_attempts SET status = :status, "
            "provider_payment_id = COALESCE(:payment_id, provider_payment_id), "
            "updated_at = now() "
            "WHERE tenant_id = :tid AND provider_order_id = :order_id "
            "AND status <> 'captured'"
        ),
        {
            "tid": tenant_id,
            "order_id": order_id,
            "payment_id": payment_id,
            "status": status,
        },
    )


async def tier_minutes(session: AsyncSession, *, tenant_id: UUID) -> tuple[TierMinutes, ...]:
    """The runway pair, labelled for a client. THE ONE PLACE it is composed.

    Public, and read by both surfaces that quote a client minutes: this module's own
    summary (the credits screen) and `workers/wallet_alerts.py` (the low-balance email that
    links to it). A client who reads "about 620 minutes left" in an email and a different
    figure on the screen it links to has been told the platform does not know; the old
    division had exactly that shape, with a live list rate on both ends of it.

    `lots.runway()` keys its answer `<tier>_minutes` — the shape its two other readers take
    — so the key is composed from `VOICE_TIERS` rather than typed twice here; a tier added
    to that tuple then appears on this screen without a second edit, which is the property
    that keeps the picker, the wallet and the alert quoting the same set of qualities.
    """
    minutes = await lot_runway(session, tenant_id=tenant_id)
    return tuple(
        TierMinutes(
            voice_tier=tier,
            label=voice_tier_label(tier),
            # `int(...)` truncates what `runway` has already floored to whole minutes; the
            # second flooring is a no-op and is here because the wire type is an integer.
            minutes=int(minutes[f"{tier}_minutes"]),
        )
        for tier in VOICE_TIERS
    )


async def read_wallet(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    prepaid: bool,
    outbound_stopped: bool,
    now: datetime | None = None,
) -> WalletSummary:
    """The wallet's own facts, from ONE balance read. The two VERDICTS are passed in.

    `outbound_stopped` is `compliance.service.credits_exhausted` and `prepaid` is the tier
    test behind it; both are asked by the ROUTE, once, so that this module cannot become a
    second credit gate — the one thing the founder's decision explicitly forbade.

    **THERE IS NO LONGER A RATE PARAMETER, AND ITS ABSENCE IS THE FIX (D-547).** This
    function used to take the live list price and divide the balance by it. A rate is not a
    property of a wallet any more: it is frozen on each LOT, at what that purchase was sold
    at, so the only honest answer is summed from the lots themselves and the caller has
    nothing left to decide. A tenant with no wallet still gets no minutes figure at all — a
    runway quoted to an invoiced client would be a number about nothing.
    """
    balance = await get_balance(session, tenant_id=tenant_id)
    runway, drawdown = await read_runway(session, tenant_id=tenant_id, balance=balance, now=now)
    trial = await read_trial(session, tenant_id=tenant_id)
    at = now or datetime.now(UTC)
    return WalletSummary(
        balance=balance,
        outbound_stopped=outbound_stopped,
        prepaid=prepaid,
        runway=runway,
        minutes_left=(
            # A TRIAL SUPPRESSES THE RUNWAY FIGURE (D-536), for `usage_summary`'s reason:
            # the wallet is not what limits this client's calling while we are funding it,
            # so a minutes-left number computed from the balance is a limit they will not
            # meet. `None` is this field's own word for "no answer"; the `trial` block says
            # why, and the screen says it in words.
            await tier_minutes(session, tenant_id=tenant_id)
            if prepaid and not (trial is not None and trial.is_active(at=at))
            else None
        ),
        drawdown=drawdown,
        totals=await credit_totals(session, tenant_id=tenant_id),
        trial=trial,
    )


#: The most live calls one rate read prices: the live pill's own page (`liveCalls.tsx`).
LIVE_RATE_CALLS_LIMIT: Final = 20

#: Each live, billed call of this account, and the engine and rate key of the engine agent it is
#: on: the rung its minutes bill at (`engine_minutes.client_voice_tier`). The call's own engine,
#: not the one in use, because calls finish where they began (D-1097). A trial test call is on
#: us, so it is not counted.
_LIVE_CALL_RATE_KEYS_SQL: Final = (
    "SELECT route.engine, route.engine_rate_key FROM calls c LEFT JOIN LATERAL ("
    "SELECT r.engine, r.engine_rate_key FROM engine_agent_routes r "
    "WHERE r.tenant_id = c.tenant_id AND r.agent_id = c.agent_id "
    "AND (r.engine_agent_ref = c.engine_agent_ref "
    "OR (c.engine_agent_ref IS NULL AND r.active)) "
    "ORDER BY r.active DESC, r.updated_at DESC LIMIT 1) route ON true "
    "WHERE c.status = 'in_progress' AND NOT c.trial_call "
    "ORDER BY c.created_at DESC LIMIT :limit"
)


@dataclass(frozen=True, slots=True)
class LiveRate:
    """What the calls running now cost this wallet a minute (W9.3)."""

    calls: int
    #: Summed at the rate frozen on the lot the next minute is drawn from
    #: (`lots.voice_tier_rates`' rule), per call's rung. None when it cannot be said: no
    #: open lot, a trial on us, or a call whose rung is not known.
    inr_per_min: Decimal | None


async def live_rate(
    session: AsyncSession, *, tenant_id: UUID, now: datetime | None = None
) -> LiveRate:
    """The live calls' cost a minute, from the server's own rates (hard rule 7)."""
    live = (
        await session.execute(text(_LIVE_CALL_RATE_KEYS_SQL), {"limit": LIVE_RATE_CALLS_LIMIT})
    ).all()
    calls = len(live)
    if calls == 0:
        return LiveRate(calls=0, inr_per_min=None)
    trial = await read_trial(session, tenant_id=tenant_id)
    if trial is not None and trial.is_active(at=now or datetime.now(UTC)):
        return LiveRate(calls=calls, inr_per_min=None)
    lots = await read_open_lots(session, tenant_id=tenant_id)
    if not lots:
        return LiveRate(calls=calls, inr_per_min=None)
    total = Decimal("0")
    for engine, key in live:
        tier = client_voice_tier(engine, key) if key is not None else None
        if tier is None:
            return LiveRate(calls=calls, inr_per_min=None)
        total += lots[0].rate_for(tier)
    return LiveRate(calls=calls, inr_per_min=total)


__all__ = [
    "ATTEMPT_LIMIT",
    "BURN_WINDOW_DAYS",
    "CREDIT_ADDED_SQL",
    "DRAWDOWN_BUCKETS_SQL",
    "LEDGER_LIMIT",
    "LIVE_RATE_CALLS_LIMIT",
    "MAX_RUNWAY_DAYS",
    "MIN_BURN_HISTORY_DAYS",
    "PENDING_GRACE_HOURS",
    "REFUNDED_SQL",
    "Drawdown",
    "LiveRate",
    "Runway",
    "TierMinutes",
    "TopUpAttemptRow",
    "WalletSummary",
    "attempt_paid",
    "live_rate",
    "read_attempts",
    "read_runway",
    "read_wallet",
    "record_attempt",
    "settle_attempt",
    "tier_minutes",
]
