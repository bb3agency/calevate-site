"""TRIAL PERIODS — N days on us, and what happens at both ends of them (D-536).

The founder, in their own words: *"any client can be given any no.of days of trail period
where the no.of days can be entered as trail period and for those no.of days we don't bill
anything to the client and everything is on us and their dashboard should show the usage
and all but should not charge them anything and when the trail is lifted or over or
stopped by calevate the numbers should start form 0 again across the client"*.

Five decisions carry it, and each is a thing that could have been built the obvious way
and would have been wrong.

--------------------------------------------------------------------------------
1. A TRIAL IS NOT `plan_tier = 'trial'`
--------------------------------------------------------------------------------
`organizations.plan_tier` already has a `trial` member and it is NOT this. That column
answers two STANDING questions about a motion — does this account pay from a wallet
(`billing/rates.PREPAID_TIERS`) and did a stranger sign it up unattended
(`compliance/service.SELF_SERVE_TIERS`) — and it has no clock in it. This module answers a
third, TEMPORARY one: is this account, right now, inside a period we agreed to fund?

The two are orthogonal in both directions, which is what settles it. A `managed` client on
a retainer can be given a fortnight on us (the founder said "any client"). A `trial`-tier
self-serve signup is a stranger who pays from a wallet and has no funded period at all —
which is precisely the account `SELF_SERVE_TIERS` names. Folding the clock into the tier
would have made `plan_tier` mean three things,
and the third would have silently changed the answers to the other two: putting a client on
a trial would have moved the account across the tier line the hold queue draws,
i.e. turned a commercial gift into a compliance regression. Nothing in this module reads or
writes `plan_tier`, and nothing that reads `plan_tier` reads this.

--------------------------------------------------------------------------------
2. IT BYPASSES THE CREDIT GATE. IT IS NOT A GRANT, AND IT IS NOT A COMPLIANCE EXEMPTION
--------------------------------------------------------------------------------
The obvious implementation — grant the client credit and let the ordinary gate honour it —
was put to the founder and REFUSED, on the ground that the ledger would then assert they
were given money nobody gave them. `credit_ledger` is the evidence of what moved; a row
saying "+₹20,000, goodwill" for a period in which no rupee changed hands is a lie about
money, and it would land in the same `granted_inr` figure D-535 built to keep goodwill
credit OUT of revenue. So a trial writes NOTHING to the ledger, and the gate grows an arm.

**THE ARM IS INSIDE `compliance.service.credits_exhausted`, NOT BESIDE IT IN
`check_dispatch`**, and that is the whole of the integration. Putting it in the predicate
rather than in the gate body buys three things a second `if` could not: the gate's ORDER is
untouched (the audit's finding that inbound survives a zero balance rests on
`agent_inbound_only` being answered before any money question, and it still is); every
OTHER reader of the same predicate — the admin health board, `legal/readiness.py`, the
campaign launch gate, the client's own wallet summary — gets the same answer without any of
them learning what a trial is; and there stays exactly one definition of "this account may
not dial for want of money".

**ONLY THE CREDIT GATE.** KYC, the agreements, the spend cap, calling hours, DNC, consent,
the AI disclosure, the India-only destination and the DLT chain
all still bite, unchanged. A trial is a BILLING state. There is no reading of "everything is
on us" that reaches TRAI.

**AND BECAUSE IT MOVES THE PREDICATE WITHOUT MOVING MONEY, IT PUBLISHES ITS OWN EDGE**
(D-577). Since D-551 an empty wallet also silences a client's answering agents at the
engine, and the job that decides that (`workers/inbound_cutover.apply_inbound_credit_state`)
is published by the LEDGER — which a trial never touches. So `start_trial` enqueues it in
the trial row's own transaction: an operator opens a trial for a client at zero precisely
because their line is down, and an edge that only fired on the way down would leave this
product able to silence a client and unable to un-silence them. See `start_trial`.

--------------------------------------------------------------------------------
3. USAGE IS METERED AND DISPLAYED. THE WALLET IS NOT DEBITED
--------------------------------------------------------------------------------
`usage_events` records every minute and its `unit_cost_paid` — OUR real supplier cost —
throughout the trial, exactly as it always did. That is not incidental: it is the only
reason anybody can answer "what is this trial costing us", which is the mitigation the
founder chose in place of a spend ceiling (see below). What does not happen is
`billing.service.charge_for_call` against the client's wallet, and the decision is taken in
`apps/workers/pipeline.py` on the instant the call STARTED (`trial_covers`) rather than on
its end or the clock at settlement — a top-up can convert the trial while the call is
running, an ARQ retry ladder or a reconciliation poller can settle a call hours after it
ended, and a call that was free when it began stays free (D-1013). The
decision is stamped on the call's rows (`TRIAL_COVERED_META_KEY`), because the rows are
dated at the call's end.

--------------------------------------------------------------------------------
4. NO SPEND CEILING, BY EXPLICIT CHOICE — SO DAYS ARE BOUNDED TWICE AND COST IS PUBLISHED
--------------------------------------------------------------------------------
The unbounded-liability argument was put to the founder and they chose days only. This
module does not add a cap and must not grow one. What it does instead is the other half of
the same sentence: `trial_cost_to_us_inr(...)` sums `usage_events.unit_cost_paid` over the
trial's own window and the admin trial route publishes it, because "no ceiling" and "no
visibility" together is how this becomes expensive silently. `MAX_TRIAL_DAYS` is enforced
at the API boundary AND as a CHECK on the table, because days are the only bound the
arrangement has and a bound that only a route enforces is not a bound against a script.

--------------------------------------------------------------------------------
5. ENDING IS A PERIOD BOUNDARY, AND NOTHING IS DELETED
--------------------------------------------------------------------------------
"When the trail is lifted or over or stopped ... the numbers should start from 0 again."
That is a BILLING PERIOD BOUNDARY, which is how the industry already models the end of a
trial: Stripe's subscription billing cycle anchors by default to the trial end date, i.e.
the moment a trial ends IS the start of a fresh period rather than a mid-period event
(docs.stripe.com/billing/subscriptions/billing-cycle, read via web search summary 4 Sep
2026 — the host is egress-blocked from this container, so what was read is the summary and
not the page; treated as a design precedent, never as a fact about our own system).

So the counters restart the way a fresh month restarts them, and hard rule 4 is untouched:

* **Nothing is deleted from any ledger.** `usage_events`, `credit_ledger`, `audit_log` and
  every other append-only table keep every row. The DB triggers would refuse anyway.
* **The client's own usage figures are FLOORED at the boundary.** `counter_epoch` returns
  the instant the current counting period began — the trial's start while it runs, its end
  once it is over — and `billing.service.usage_summary` and `billing.wallet` pass it as a
  lower bound. Our own margin and cost reads (`billing/attribution.py`, `tier_usage`,
  `margin_for_tenant`, the invoice) are deliberately NOT floored: what a trial cost us must
  stay true and countable for ever.
* **`spend_state` is ZEROED at the boundary**, because it is a live counter that cannot be
  filtered by an epoch — the same act its own month-roll performs on the 1st. It is not a
  ledger and is not in `db/registry.APPEND_ONLY_TABLES`.

Because the epoch moves with the boundary, the money question a client's screen asks
answers itself: every minute counted during a trial is trial-covered, and every minute
counted afterwards is not. No mid-month apportionment exists to get wrong.

--------------------------------------------------------------------------------
AND WHAT HAPPENS TO A CLIENT WHO DOES NOT BUY
--------------------------------------------------------------------------------
`erase_after` is stamped when a NON-CONVERTING trial ends: the grace period the founder
sets, frozen onto the row at that moment so it cannot move under a client already inside
the window. `apps/workers/trials.py` files a TENANT ERASURE through the machinery that
already exists (`compliance/tenant_erasure.py`) — it does not erase anything itself, and
there is deliberately no second eraser in this tree.

A CONVERTING client's `erase_after` stays NULL for ever. Their leads, calls and transcripts
are the value they just built, and one of those callers may be a patient waiting to be rung
back.

--------------------------------------------------------------------------------
6. SINCE D-697 A TRIAL IS OUTBOUND TEST CALLS, UNTIL THE FIRST PAYMENT
--------------------------------------------------------------------------------
The founder narrowed what a trial is for (9 Oct 2026): experiencing Calevate. An account on
a trial that has not yet paid (`compliance/trial_access.py`) may build agents and place test
calls from the one shared trial number (`agents/trial_calls.py`), and nothing else: no
inbound, campaigns, numbers, KYC or live outbound. Each refusal lives in the gate it belongs
to. A trial now carries free test-call MINUTES beside its days, counted from the `calls` rows
marked `trial_call`, and ends at whichever runs out first, or at once on the first payment
(`billing/first_payment.on_payment_credited`, which converts it). The billing semantics
above are unchanged: a trial writes nothing to the ledger.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.billing.caps import lock_tenant_spend_state, recompute_capped
from apps.api.compliance.audit import write_audit
from apps.api.core.context import Principal
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.reliability.service import enqueue_outbox

if TYPE_CHECKING:
    from apps.api.billing.cost_breakdown import CostBreakdown

log = get_logger(__name__)

#: `billing.service.INBOUND_CUTOVER_JOB`, RESTATED AS A LITERAL rather than imported, for
#: the two reasons `workers/pipeline.py` restates it — and here the first is not a choice.
#:
#: `billing/service.py` imports `counter_epoch` and `read_trial` FROM THIS MODULE, so an
#: import back the other way is a cycle. And `scripts/check_job_wiring.py` resolves a job
#: name only as a literal or a module-level constant IN THE FILE THAT ENQUEUES IT —
#: deliberately shallow — so the name has to be spelled here whichever way the imports ran.
#: `tests/trial_inbound_recovery_test.py` holds the two spellings in step, exactly as
#: `tests/inbound_credit_cutover_test.py` does for the pipeline's copy; without that a
#: rescued client's phone would stay dead because the outbox published a name no worker
#: answers to, and arq drops it with a warning nothing reads.
INBOUND_CUTOVER_JOB: Final = "apply_inbound_credit_state"

#: The status of a trial that is still running. Spelled once; four modules compare it.
TRIAL_ACTIVE: Final = "active"
#: How a trial began (`TenantTrial.origin`): the account's birth trial, or a gift an
#: operator gave. Only a gift waives a month's plan fee and platform fee.
TRIAL_ORIGIN_SIGNUP: Final = "signup"
TRIAL_ORIGIN_OPERATOR: Final = "operator"

#: How a trial ended. `converted` is the one that keeps the client's data.
TRIAL_CONVERTED: Final = "converted"
TRIAL_EXPIRED: Final = "expired"
TRIAL_STOPPED: Final = "stopped"

#: The outcomes a HUMAN may name when ending a trial early. `expired` is absent on purpose:
#: it is the clock's own verdict and an operator who wants it can simply let the clock run,
#: while accepting it from a route would let a stopped trial be recorded as one that ran its
#: course — a different fact about the same client.
TRIAL_HUMAN_OUTCOMES: Final = (TRIAL_CONVERTED, TRIAL_STOPPED)

#: The bounds on a trial's length. ONE day because a zero-day trial is one nobody got;
#: 365 because past a year the word for the arrangement is a plan and not a trial. Mirrored
#: by `ck_tenant_trials_days_range` — the founder chose days with NO spend ceiling, so the
#: days are the only bound this arrangement has and they are bounded in both places.
MIN_TRIAL_DAYS: Final = 1
MAX_TRIAL_DAYS: Final = 365

#: The bounds on a trial's free test-call minutes (D-697), mirrored by
#: `ck_tenant_trials_free_minutes_range`.
MIN_FREE_MINUTES: Final = 1
MAX_FREE_MINUTES: Final = 1000

#: How long after a NON-CONVERTING trial ends before that client's personal data is erased.
#:
#: A PLATFORM DEFAULT WITH A PER-TRIAL OVERRIDE, rather than a `Settings` field or a column
#: on `organizations`. The founder sets it; what they set is a term of THIS arrangement with
#: THIS client, so it belongs on the trial row and is frozen there when the trial ends — a
#: live setting would move the erasure date of a client already inside their grace window,
#: which is a data-protection promise changing after it was made.
#:
#: THIRTY DAYS because it has to be long enough for a client who is going to buy to actually
#: buy: `wallet.PENDING_GRACE_HOURS` says a payment can still be settling a day later, and a
#: small Indian business deciding on a spend does it over a week or two, not overnight. It
#: is also the horizon the rest of this system already speaks in — `deletion.py` completes an
#: erasure within 30 days of a verified request, and Sarvam's own default content retention
#: is 30 days after last access — so a client's data does not outlive the trial by a period
#: nobody can explain. DPDP §8(7) is the reason there is a deadline at all: once the purpose
#: is served, keeping personal data is a storage-limitation breach in itself.
DEFAULT_ERASURE_GRACE_DAYS: Final = 30

#: The bounds on that grace period, applied wherever an operator may name one.
MIN_ERASURE_GRACE_DAYS: Final = 1
MAX_ERASURE_GRACE_DAYS: Final = 180

#: The `ended_reason` the CLOCK writes. A fixed sentence rather than an empty column: the
#: same field carries an operator's own words when a human ends a trial, and a NULL there
#: would read as "nobody said" rather than "nobody had to".
EXPIRY_REASON: Final = "The trial ran to its end date."
#: The `ended_reason` the sweep writes when the free minutes ran out first (D-697).
MINUTES_USED_REASON: Final = "The trial's free minutes were used."
#: The `ended_reason` the first payment writes when it converts a trial (D-697).
PAID_REASON: Final = "The client added credit."

_SELECT = (
    "SELECT id, tenant_id, days, started_at, ends_at, status, ended_at, ended_reason, "
    "erase_after, erasure_filed_at, started_by, free_minutes, origin FROM tenant_trials"
)

#: The newest trial for one tenant. `started_at DESC, id DESC` matches
#: `ix_tenant_trials_tenant_recent`, so the plan walks to one row instead of sorting the
#: account's history — the shape `_newest_balance` takes on the ledger.
_NEWEST = f"{_SELECT} WHERE tenant_id = :tid ORDER BY started_at DESC, id DESC LIMIT 1"


@dataclass(frozen=True, slots=True)
class TrialState:
    """One trial, as every surface reads it. No money and no personal data."""

    id: UUID
    tenant_id: UUID
    days: int
    started_at: datetime
    ends_at: datetime
    status: str
    ended_at: datetime | None
    ended_reason: str | None
    erase_after: datetime | None
    erasure_filed_at: datetime | None
    #: WHO put this client on a trial. Published on the operator's read, because "who
    #: agreed to carry this account for a month" is the first question asked about a trial
    #: nobody remembers, and the `audit_log` row — the durable record — is not on the screen
    #: an operator is looking at. An `admin_users.id`: this is written from an admin-realm
    #: principal, and the FK said `users.id` until b2f74a19d3c8, which made every start a
    #: 500. NULL once that person's operator row is removed (`SET NULL`): a leaver must not
    #: pin a client's trial history, and the audit row survives them.
    started_by: UUID | None
    #: The test-call minutes this trial carries (D-697), or None on a trial opened before
    #: minutes existed, which is bounded by its days alone.
    free_minutes: int | None = None
    #: `TRIAL_ORIGIN_SIGNUP` (the account's birth trial) or `TRIAL_ORIGIN_OPERATOR` (a gift).
    origin: str = TRIAL_ORIGIN_OPERATOR

    def is_active(self, *, at: datetime) -> bool:
        """Is this client inside a funded period at `at`?

        **THE CLOCK IS ASKED AS WELL AS THE STATUS, AND THAT IS NOT BELT-AND-BRACES.** The
        row is moved to `expired` by a sweep that runs once a day, so between the end
        instant and the next tick a row still reads `active`. Trusting the column alone
        would hand out free calling for up to a day per trial, silently, on the one path
        where the mistake is a real cost rather than a stale word. Reading the clock makes
        the sweep a BOOKKEEPING job — it records what already happened — which is the only
        kind of scheduled job whose lateness is harmless.
        """
        return self.status == TRIAL_ACTIVE and at < self.ends_at

    @property
    def covered_until(self) -> datetime:
        """The instant this trial stopped covering calls: `ended_at` when a person ended it
        early, otherwise `ends_at`.

        `min`, not `ended_at or ends_at`: a trial closed by an operator or a first payment
        AFTER its own end date — inside the up-to-a-day gap before the sweep records it —
        carries an `ended_at` later than `ends_at`, and the calls in between were paid.
        `ON_TRIAL_ROW_SQL` spells the same boundary as `LEAST(...)`.
        """
        return min(self.ends_at, self.ended_at) if self.ended_at is not None else self.ends_at

    def days_remaining(self, *, at: datetime) -> int | None:
        """Whole days left, or None once the trial is over.

        CEILING, not floor: a client with four hours left has "1 day", because the number
        on their screen is how many more days they may call and rounding it down to zero
        would tell someone with a working service that it has already stopped. Never
        negative — an active row past its end date reads 0, which with `is_active` False
        is the honest pair.
        """
        if not self.is_active(at=at):
            return None
        seconds = (self.ends_at - at).total_seconds()
        return max(0, -int(-seconds // 86400))


def _state(row: Any) -> TrialState:
    """Build the state from `_SELECT`'s column order, in ONE place — every reader below
    shares it so a column added to the SELECT cannot be unpacked two different ways."""
    return TrialState(
        id=UUID(str(row[0])),
        tenant_id=UUID(str(row[1])),
        days=int(row[2]),
        started_at=row[3],
        ends_at=row[4],
        status=str(row[5]),
        ended_at=row[6],
        ended_reason=str(row[7]) if row[7] is not None else None,
        erase_after=row[8],
        erasure_filed_at=row[9],
        started_by=UUID(str(row[10])) if row[10] is not None else None,
        free_minutes=int(row[11]) if row[11] is not None else None,
        origin=str(row[12]),
    )


async def read_trial(session: AsyncSession, *, tenant_id: UUID) -> TrialState | None:
    """This tenant's NEWEST trial, or None if they have never had one.

    Newest rather than "the open one", because every screen that asks about a trial also
    has to render the one that just ended — "your trial finished on the 3rd" is the
    sentence a client needs, and a reader that could only see open rows would show them
    nothing at all.
    """
    row = (await session.execute(text(_NEWEST), {"tid": tenant_id})).first()
    return _state(row) if row is not None else None


async def trial_billing_active(
    session: AsyncSession, *, tenant_id: UUID, at: datetime | None = None
) -> bool:
    """Is this client's calling on us right now? THE predicate the credit gate asks.

    A function rather than a property on the state so the callers that need only the
    yes/no — the dial gate, the meter — pay for one indexed row read and nothing else, and
    so there is exactly one spelling of the question in the tree.
    """
    trial = await read_trial(session, tenant_id=tenant_id)
    return trial is not None and trial.is_active(at=at or datetime.now(UTC))


async def trial_covers(session: AsyncSession, *, tenant_id: UUID, at: datetime) -> bool:
    """Was this client inside a funded period at instant `at`? THE meter's question.

    Distinct from `trial_billing_active` because the two ask about different instants and
    the difference is money. The gate asks about NOW: may this call be placed. The meter
    asks about THEN: was the call that just settled free when it STARTED (the meter passes
    the call's start). A call can start inside a trial and end or settle after it — a
    top-up converting the trial mid-call, an ARQ retry ladder, or the reconciliation poller
    picking up a call the webhook lost — and charging a client for a call that was free
    when it began is the one direction of error they will notice and be right about.

    Bounded at BOTH ends by the trial's own instants, so a trial stopped early does not go
    on covering calls placed after the operator stopped it. `ended_at` beats `ends_at`
    whenever a human ended it first; for a trial that ran its course the two are the same
    boundary and `LEAST` picks either.

    EVERY trial is asked, not only the newest, as `ON_TRIAL_ROW_SQL` asks: the sign-up
    trial is replaced by an operator's (D-853), and a call spoken inside the first that
    settles after the second opened was free when it was spoken.
    """
    found = await session.execute(text(_TRIAL_COVERS_SQL), {"tid": tenant_id, "at": at})
    return bool(found.scalar())


_TRIAL_COVERS_SQL: Final = (
    "SELECT EXISTS (SELECT 1 FROM tenant_trials WHERE tenant_id = :tid "
    "AND started_at <= :at AND :at < LEAST(ends_at, COALESCE(ended_at, ends_at)))"
)


#: The `usage_events.meta` key the meter stamps with its trial decision (`trial_covers` at
#: the call's START). The rows are dated at the call's END, so a call that began inside a
#: trial and ended after a first payment converted it cannot be classified from
#: `occurred_at`; the decision travels on the row instead.
TRIAL_COVERED_META_KEY: Final = "trial_covered"

#: `trial_covers` as a predicate on a `usage_events` row, for the readers that split a month
#: into calls a trial paid for and calls the client paid for. In order:
#:
#: 1. the meter's own stamp on a metered call row;
#: 2. for a correction row (`unit_type = 'other'`, written later beside a call by
#:    `cost_unit` or `engine_charges` and carrying no stamp), the stamp on its call's rows;
#: 3. for a row with no stamp anywhere (metered before the stamp existed, a number's
#:    rental, an AI row), `occurred_at` inside any trial window — which is exactly what the
#:    meter asked of those rows when it wrote them. EVERY trial is consulted, not only the
#:    newest: a call covered by an earlier trial stays covered after a later one opens.
ON_TRIAL_ROW_SQL: Final = (
    "COALESCE("
    f"(usage_events.meta ->> '{TRIAL_COVERED_META_KEY}')::boolean, "
    "CASE WHEN usage_events.unit_type = 'other' AND usage_events.call_id IS NOT NULL THEN "
    f"(SELECT bool_or((m.meta ->> '{TRIAL_COVERED_META_KEY}')::boolean) FROM usage_events m "
    "WHERE m.tenant_id = usage_events.tenant_id AND m.call_id = usage_events.call_id) END, "
    "EXISTS (SELECT 1 FROM tenant_trials tt WHERE tt.tenant_id = usage_events.tenant_id "
    "AND usage_events.occurred_at >= tt.started_at "
    "AND usage_events.occurred_at < LEAST(tt.ends_at, COALESCE(tt.ended_at, tt.ends_at))))"
)

_TRIAL_OVERLAPS_SQL = (
    "SELECT EXISTS (SELECT 1 FROM tenant_trials WHERE tenant_id = :tid "
    "AND started_at < :next AND LEAST(ends_at, COALESCE(ended_at, ends_at)) > :start)"
)


async def trial_overlaps(
    session: AsyncSession, *, tenant_id: UUID, start: datetime, end: datetime
) -> bool:
    """Did any trial of this tenant cover part of `[start, end)`? Lets a screen say "free
    trial" for a month a trial ran in even when no call was placed in it."""
    found = await session.execute(
        text(_TRIAL_OVERLAPS_SQL), {"tid": tenant_id, "start": start, "next": end}
    )
    return bool(found.scalar())


_GIFT_MONTH_SQL: Final = (
    "SELECT EXISTS (SELECT 1 FROM tenant_trials WHERE tenant_id = :tid AND origin = :gift "
    "AND started_at < :next AND LEAST(ends_at, COALESCE(ended_at, ends_at)) > :start)"
)


async def gift_trial_in_month(session: AsyncSession, *, tenant_id: UUID, month: str) -> bool:
    """Did a GIFT trial (`TRIAL_ORIGIN_OPERATOR`) touch this IST billing month, even in
    part? Such a month owes no plan fee on the statement and no platform fee (founder,
    23 Nov 2026). The account's birth trial does not count: its sign-up month and the
    month it converts in are billed as usual."""
    from apps.api.billing.plans import ist_month_window

    start, end = ist_month_window(month)
    found = await session.execute(
        text(_GIFT_MONTH_SQL),
        {"tid": tenant_id, "gift": TRIAL_ORIGIN_OPERATOR, "start": start, "next": end},
    )
    return bool(found.scalar())


async def counter_epoch(session: AsyncSession, *, tenant_id: UUID) -> datetime | None:
    """The instant this client's CURRENT counting period began, or None if it is the month.

    THE ONE DEFINITION of the boundary "the numbers start from 0 again" is measured from,
    read by the client's usage panel and by their wallet drawdown and by nothing else.

    * A trial that is RUNNING → its `started_at`. Everything the client has used inside the
      period is what the period shows.
    * A trial that has ENDED → the instant it stopped covering calls (`covered_until`). A
      fresh period, exactly as the 1st of a month is a fresh period. Not `ended_at` alone:
      a trial closed after its end date would hide the paid calls between the two.
    * No trial ever → None, and every client-facing figure is the plain IST billing month
      it has always been. An account that never had a trial must not acquire a second,
      invisible window.

    It returns None rather than the month's own start when there is no trial, because the
    callers already have a month window and this is a FLOOR applied on top of it. Answering
    with the month start would work today and would be a second, duplicate definition of the
    month boundary the moment either moved.

    `service.counting_window` floors only the running trial's view with it (D-1023): a
    period after a trial is the whole IST month less the rows a trial covered, so paid
    calls placed before a trial given to a paying account stay on that month's bill.
    """
    trial = await read_trial(session, tenant_id=tenant_id)
    if trial is None:
        return None
    return trial.started_at if trial.status == TRIAL_ACTIVE else trial.covered_until


async def trial_cost_to_us_inr(
    session: AsyncSession, *, tenant_id: UUID, trial: TrialState
) -> Decimal:
    """What this trial has cost CALEVATE, from `usage_events.unit_cost_paid`.

    THE OTHER HALF OF "NO SPEND CEILING". The founder was shown the unbounded-liability
    argument and chose days only; this is the visibility that makes that choice survivable,
    and the admin trial route publishes it. It is OUR supplier cost and is never published
    to a client — the client panel has never shown `unit_cost_paid` and must not start here
    (`billing/service.py`: "our supplier pricing is commercially ours").

    Summed in SQL over NUMERIC (hard rule 7), bounded by the trial's own instants rather
    than by a billing month, because the question is about the arrangement and not about
    January.
    """
    return (await trial_cost_breakdown(session, tenant_id=tenant_id, trial=trial)).total_inr


async def trial_cost_breakdown(
    session: AsyncSession, *, tenant_id: UUID, trial: TrialState
) -> CostBreakdown:
    """`trial_cost_to_us_inr`, split into calls, other rows, the assistant and knowledge.

    The same reader the Spend screen and the Overview use over the month
    (`billing/cost_breakdown.py`), so the three screens cannot disagree about one row.
    """
    # Imported here rather than at module scope: `billing/service.py` imports this module,
    # and `cost_breakdown` imports `billing/service.py`, so a top-level import is a cycle.
    from apps.api.billing.cost_breakdown import read_cost_breakdown

    return await read_cost_breakdown(
        session,
        tenant_id=tenant_id,
        start=trial.started_at,
        end=trial.covered_until,
    )


async def lock_tenant_trial(session: AsyncSession, tenant_id: UUID) -> None:
    """Serialize every trial write for this tenant for the rest of the transaction.

    Taken BEFORE the "is one already open?" read, for the reason
    `billing.service.lock_tenant_credits` spells out: a dedupe check outside a lock is the
    check-then-write hole two concurrent requests both walk through. Its own key namespace,
    never the credit lock's — a trial write must not queue behind a busy wallet. A payment
    that converts a trial holds both, the credit lock first; nothing takes this one before
    the credit lock, so the pair cannot deadlock.
    """
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"trial:{tenant_id}"},
    )


async def start_trial(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    days: int,
    actor_user_id: UUID | None,
    erasure_grace_days: int = DEFAULT_ERASURE_GRACE_DAYS,
    free_minutes: int | None = None,
    at: datetime | None = None,
    origin: str = TRIAL_ORIGIN_OPERATOR,
) -> TrialState:
    """Open a trial. Does not commit — the caller's audit row shares the transaction.

    `origin` is `operator` (a gift, the default for this operator-facing function) or
    `signup`, which only `start_new_account_trial` passes.

    Refuses a second open trial by NAME (409) rather than letting `ux_tenant_trials_active`
    surface as a 500: an operator who clicks twice must be told the client is already on a
    trial and when it ends, which is the answer they were actually looking for.

    `erasure_grace_days` IS WRITTEN NOW, as `ends_at + grace`, and that is the point rather
    than an eager side effect: `end_trial` re-derives the agreed period from
    `erase_after - ends_at`, so a trial stopped early keeps the grace agreed on the day it
    opened instead of picking up whatever the setting has since become. It only ever
    ERASES if the trial ends without the client converting — a sale clears the column —
    and it is re-frozen against `ended_at` at that moment (see `end_trial`) so it cannot
    move under a client already inside their window.
    """
    now = at or datetime.now(UTC)
    if not MIN_TRIAL_DAYS <= days <= MAX_TRIAL_DAYS:
        raise ProblemError.business_rule(
            "invalid_trial_days",
            f"A trial runs for between {MIN_TRIAL_DAYS} and {MAX_TRIAL_DAYS} days.",
            remediation="Enter the number of days the client was promised.",
        )
    if not MIN_ERASURE_GRACE_DAYS <= erasure_grace_days <= MAX_ERASURE_GRACE_DAYS:
        raise ProblemError.business_rule(
            "invalid_erasure_grace",
            (
                "The grace period before a non-converting client's data is erased must be "
                f"between {MIN_ERASURE_GRACE_DAYS} and {MAX_ERASURE_GRACE_DAYS} days."
            ),
            remediation="Leave it unset to use the platform default of "
            f"{DEFAULT_ERASURE_GRACE_DAYS} days.",
        )
    if free_minutes is not None and not MIN_FREE_MINUTES <= free_minutes <= MAX_FREE_MINUTES:
        raise ProblemError.business_rule(
            "invalid_trial_minutes",
            f"A trial carries between {MIN_FREE_MINUTES} and {MAX_FREE_MINUTES} free minutes.",
            remediation="Enter the test-call minutes the client was promised.",
        )

    await lock_tenant_trial(session, tenant_id)
    existing = await read_trial(session, tenant_id=tenant_id)
    if existing is not None and existing.status == TRIAL_ACTIVE:
        raise ProblemError.conflict(
            "trial_already_open",
            "This client is already on a trial.",
            remediation=(
                "End the current trial first — convert it if they have bought, or stop it "
                "— and then start a new one if that is what you meant."
            ),
        )

    trial_id = uuid7()
    # Derived from the typed number ONCE, here, so the end date and the days a client was
    # promised cannot disagree. Both are stored: the typed number is what the founder
    # agreed and what an operator will look for when a client quotes it back.
    ends_at = now + timedelta(days=days)
    # THE AGREED GRACE, STAMPED AT START AND NOT AT END. It is a term of THIS arrangement
    # with THIS client, so it must not be re-read from a default at erasure time — a
    # platform default that moved would move the erasure date of a client already inside
    # their window, which is a data-protection promise changing after it was made. Written
    # provisionally against the SCHEDULED end; `end_trial` re-applies the same span from the
    # real end instant, and clears it outright if the client converts.
    row = (
        await session.execute(
            text(
                "INSERT INTO tenant_trials "
                "(id, tenant_id, days, started_at, ends_at, status, erase_after, "
                " started_by, free_minutes, origin, created_at, updated_at) "
                "VALUES (:id, :tid, :days, :start, :end, 'active', :erase_after, :by, "
                " :minutes, :origin, :start, :start) "
                "RETURNING id, tenant_id, days, started_at, ends_at, status, ended_at, "
                "ended_reason, erase_after, erasure_filed_at, started_by, free_minutes, origin"
            ),
            {
                "id": trial_id,
                "tid": tenant_id,
                "days": days,
                "start": now,
                "end": ends_at,
                "erase_after": ends_at + timedelta(days=erasure_grace_days),
                "by": actor_user_id,
                "minutes": free_minutes,
                "origin": origin,
            },
        )
    ).first()
    assert row is not None  # RETURNING on a single-row INSERT
    # The trial's start is a period boundary like its end (D-1023): the live counters move
    # to the trial view the panel now shows.
    await reset_client_counters(session, tenant_id=tenant_id)
    # THE RESCUE EDGE (D-577). Opening a trial is one of the three ways an account stops
    # being exhausted, and it was the only one that told nobody.
    #
    # `compliance.service.credits_exhausted` reads three facts — the plan tier, THIS
    # predicate, and the balance — and only the balance is a ledger entry, so only the
    # balance had a publisher: `billing.service.record_entry` enqueues this same job on
    # every crossing of zero, in either direction. A trial moves no money by explicit
    # decision (see this module's header), so nothing crossed and nothing was published,
    # and a client already silenced for an empty wallet went on hearing
    # `agents.service.CREDIT_STOP_MESSAGE` until somebody happened to republish an agent.
    # That is the wrong half of the edge to be missing: the operator opens a trial BECAUSE
    # the line is down.
    #
    # THE SAME MECHANISM AS EVERY OTHER EDGE, not a second one. Through the OUTBOX, in the
    # caller's transaction (BACKEND-PATTERNS §4), so a promise to bring a phone line back
    # cannot outlive a rolled-back trial row — nor be lost by one that committed. The
    # payload carries the tenant and nothing else, because the job RE-READS the predicate
    # rather than trusting a verdict that was true when it was queued; that is also what
    # makes this harmless for a tenant who was never silenced (`unchanged`), and what lets
    # it be enqueued unconditionally instead of asking a question here whose answer the
    # worker asks again anyway.
    #
    # The DOWNWARD twin — a trial ending over a wallet that was always empty — is not
    # published here. It has its own path already (`workers/pipeline.py`'s backstop, named
    # in `workers/inbound_cutover.py`), and a second publisher for one edge is the
    # duplication this comment exists to avoid.
    await enqueue_outbox(
        session,
        job=INBOUND_CUTOVER_JOB,
        payload={"tenant_id": str(tenant_id)},
    )
    log.info(
        "trial_started",
        extra={
            "tenant_id": str(tenant_id),
            "trial_id": str(trial_id),
            "days": days,
            "erasure_grace_days": erasure_grace_days,
        },
    )
    return _state(row)


async def start_new_account_trial(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    actor: Principal | None,
    ip: str | None,
    reason: str,
) -> TrialState:
    """The trial every new account starts with, signed up or invited (D-703, D-853), on
    the console's terms, and its audit row. Called inside the account's birth transaction,
    so no new account exists without its trial.

    `started_by` stays NULL: it names an operator who chose terms, and nobody chose these.
    An operator's own trial later replaces this one (`replace_open_trial`)."""
    settings = get_settings()
    trial = await start_trial(
        session,
        tenant_id=tenant_id,
        days=settings.self_serve_trial_days,
        actor_user_id=None,
        free_minutes=settings.self_serve_trial_free_minutes,
        origin=TRIAL_ORIGIN_SIGNUP,
    )
    await write_audit(
        session,
        action="trial.started",
        actor=actor,
        actor_type=None if actor is not None else "user",
        tenant_id=tenant_id,
        object_type="tenant_trials",
        object_id=str(trial.id),
        ip=ip,
        summary={
            "days": str(settings.self_serve_trial_days),
            "free_minutes": str(settings.self_serve_trial_free_minutes),
            "reason": reason,
        },
    )
    return trial


#: The `ended_reason` of a trial an operator's own trial replaced (D-853).
REPLACED_REASON: Final = "Replaced by the trial Calevate set for this account."


async def replace_open_trial(
    session: AsyncSession, *, tenant_id: UUID, at: datetime | None = None
) -> TrialState | None:
    """Close this tenant's open trial so an operator's trial can replace it (D-853), and
    return what it was; None when no trial is open. Does not commit: the caller starts the
    replacement in the same transaction, so the account is never between trials.

    Not `end_trial`, because a replaced trial did not end in any of its three ways: it is
    recorded `stopped` with `REPLACED_REASON` and NO erasure date, since the client is
    still on a trial and the replacement carries its own. The counting period restarts at
    the replacement's start, as at any trial boundary (`counter_epoch`), so the live
    counters are zeroed here as `end_trial` zeroes them."""
    now = at or datetime.now(UTC)
    await lock_tenant_trial(session, tenant_id)
    trial = await read_trial(session, tenant_id=tenant_id)
    if trial is None or trial.status != TRIAL_ACTIVE:
        return None
    await session.execute(
        text(
            "UPDATE tenant_trials SET status = :status, ended_at = :at, ended_reason = :why, "
            "erase_after = NULL, updated_at = :at WHERE id = :id AND status = 'active'"
        ),
        {"status": TRIAL_STOPPED, "at": now, "why": REPLACED_REASON, "id": trial.id},
    )
    await reset_client_counters(session, tenant_id=tenant_id)
    log.info(
        "trial_replaced",
        extra={"tenant_id": str(tenant_id), "trial_id": str(trial.id)},
    )
    return trial


async def end_trial(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    outcome: str,
    reason: str,
    at: datetime | None = None,
) -> TrialState:
    """Close the open trial and START A FRESH COUNTING PERIOD. Does not commit.

    Three things happen together, in one transaction, because a client whose trial ended
    and whose counters did not restart is showing a bill for calls we said were free:

    1. The row moves to its terminal status with `ended_at` = the boundary instant. That
       instant is what `counter_epoch` publishes, so every client-facing usage figure is
       floored at it from the next read onwards — nothing is deleted and no ledger is
       touched (hard rule 4).
    2. `erase_after` is FROZEN at `ended_at + the agreed grace` for a non-converting
       client, and CLEARED for a converting one. A client who bought keeps their leads,
       calls and transcripts; that is the value they just built.
    3. `spend_state` is zeroed. It is a live counter that no epoch can filter — the cap
       machinery reads it directly — and zeroing it is exactly what its own month-roll
       does on the 1st. It is not a ledger and is not append-only.

    The grace period is re-derived from what the row already carries (`erase_after` was
    stamped at start from the trial's own end date), so an operator who stops a trial early
    gets the SAME number of grace days they agreed, measured from the real end.
    """
    now = at or datetime.now(UTC)
    if outcome not in (TRIAL_CONVERTED, TRIAL_EXPIRED, TRIAL_STOPPED):
        raise ProblemError.business_rule(
            "invalid_trial_outcome",
            "A trial ends as converted, expired or stopped.",
        )

    await lock_tenant_trial(session, tenant_id)
    trial = await read_trial(session, tenant_id=tenant_id)
    if trial is None or trial.status != TRIAL_ACTIVE:
        raise ProblemError.conflict(
            "no_open_trial",
            "This client is not on a trial.",
            remediation="Start one first if that is what you meant.",
        )

    # HOW MANY GRACE DAYS WERE AGREED, recovered from the row rather than re-read from the
    # default — a trial started with a 60-day grace must not silently get 30 because it was
    # stopped early. `erase_after` was stamped at start as `ends_at + grace`, so the
    # difference is the agreed period and it is re-applied from the REAL end instant.
    grace = (
        trial.erase_after - trial.ends_at
        if trial.erase_after is not None
        else timedelta(days=DEFAULT_ERASURE_GRACE_DAYS)
    )
    erase_after = None if outcome == TRIAL_CONVERTED else now + grace

    await session.execute(
        text(
            "UPDATE tenant_trials SET status = :status, ended_at = :at, ended_reason = :why, "
            "erase_after = :erase_after, updated_at = :at "
            "WHERE id = :id AND status = 'active'"
        ),
        {
            "status": outcome,
            "at": now,
            "why": reason,
            "erase_after": erase_after,
            "id": trial.id,
        },
    )
    await reset_client_counters(session, tenant_id=tenant_id)
    if outcome == TRIAL_CONVERTED:
        # A converted trial may keep call-backs, which its agents were told not to offer
        # (`agents/service._load_agent` reads the restriction at publish time), and its
        # agents belong in its own workspace (D-859): both are owed with this write, once
        # that workspace is active (`go_live.after_payment.refresh_agents_after_payment`).
        from apps.api.go_live.after_payment import refresh_agents_after_payment

        await refresh_agents_after_payment(session, tenant_id=tenant_id, reason="trial_converted")
        # A converted account is a paying one and is owed its own voice workspace, whether
        # the trial ended by a first payment or by an operator. Idempotent, and the plan's
        # customer cap is enforced where the workspace is created
        # (`workers/engine_workspaces`), so a refusal there is alarmed, not lost.
        from apps.api.tenancy.engine_workspace import queue_workspace_provisioning

        await queue_workspace_provisioning(session, tenant_id=tenant_id)
    log.info(
        "trial_ended",
        extra={
            "tenant_id": str(tenant_id),
            "trial_id": str(trial.id),
            "outcome": outcome,
        },
    )
    return TrialState(
        id=trial.id,
        tenant_id=trial.tenant_id,
        days=trial.days,
        started_at=trial.started_at,
        ends_at=trial.ends_at,
        status=outcome,
        ended_at=now,
        ended_reason=reason,
        erase_after=erase_after,
        erasure_filed_at=trial.erasure_filed_at,
        started_by=trial.started_by,
        free_minutes=trial.free_minutes,
        origin=trial.origin,
    )


async def reset_client_counters(session: AsyncSession, *, tenant_id: UUID) -> None:
    """Restart the LIVE counters at a period boundary. Deletes nothing.

    `spend_state` is a single derived row per tenant carrying this month's minutes, our
    cost, what the client owes, and whether the cap has bitten. Every one of those is a
    figure the client sees or the gate enforces, none of them is evidence, and the row is
    already reset wholesale when the month rolls (`_counter_increment`'s upsert). Resetting
    it here is the same act at a different boundary.

    **THE APPEND-ONLY LEDGERS ARE NOT TOUCHED AND MUST NOT BE.** `usage_events` and
    `credit_ledger` keep every row; what changes for the client is the WINDOW their screen
    counts over (`counter_epoch`), not the rows. The DB triggers would refuse anyway, which
    is the point of hard rule 4 — this function could not do the wrong thing if it tried.

    The two counters the ceilings are judged on are not zeroed but SET to the new period's
    figures (D-1023): `minutes_used` to `service.period_minutes` and `billed_inr` to
    `service.period_billed_inr`, the same window and the same pricing the meter charges
    each call into. So the caller must have written the trial row first. The expiry sweep
    dates a trial's end to its end date, and paid calls placed between that instant and
    the sweep are in the new period; zeroing them would let either ceiling be passed.
    `spend_used` is OUR cost and no ceiling reads it, so it restarts at zero as before.

    `capped` is then re-derived from those counters through `caps.recompute_capped` rather
    than cleared or carried: a flag left set would refuse calls on a ceiling the corrected
    counters have not reached, and a flag cleared outright would disarm a ceiling of ZERO,
    which zero counters have already reached — the client's own stop button. The
    spend-state lock is taken first, as every writer of the flag takes it.
    """
    # Imported here: `billing/service.py` imports this module.
    from apps.api.billing.service import current_billing_month, period_billed_inr, period_minutes

    await lock_tenant_spend_state(session, tenant_id)
    month = current_billing_month()
    minutes = await period_minutes(session, tenant_id=tenant_id, month=month)
    billed = await period_billed_inr(session, tenant_id=tenant_id, month=month)
    # A row stamped with another month is left at zeros: the meter rolls it on its next call.
    await session.execute(
        text(
            "UPDATE spend_state SET "
            "minutes_used = CASE WHEN month = :month THEN CAST(:minutes AS numeric) ELSE 0 END, "
            "billed_inr = CASE WHEN month = :month THEN CAST(:billed AS numeric) ELSE 0 END, "
            "spend_used = 0, capped = false WHERE tenant_id = :tid"
        ),
        {"tid": tenant_id, "month": month, "minutes": minutes, "billed": billed},
    )
    await recompute_capped(session, tenant_id=tenant_id)


async def mark_erasure_filed(
    session: AsyncSession, *, trial_id: UUID, at: datetime | None = None
) -> None:
    """Stamp that the tenant erasure for this trial has been FILED.

    What makes the sweep idempotent. The erasure itself is executed and certified by
    `compliance/tenant_erasure.py` and `apps/workers/retention.py`; this column only records
    that we asked, so a sweep that runs again tomorrow does not file a second request
    (`request_tenant_erasure` would return the open one, but a job that re-asks every night
    for ever is a job nobody can tell from a broken one).
    """
    await session.execute(
        text("UPDATE tenant_trials SET erasure_filed_at = :at, updated_at = :at WHERE id = :id"),
        {"at": at or datetime.now(UTC), "id": trial_id},
    )


_TRIAL_SECONDS_SQL: Final = (
    "SELECT COALESCE(SUM(COALESCE(duration_s, 0)), 0) FROM calls "
    "WHERE tenant_id = :tid AND trial_call AND created_at >= :since"
)
#: A dial that rang nobody (`not_placed_reason`: refused for full lines, lost, never placed by
#: the engine) is not a test call the daily cap counts, as `paid_test_calls.PLACED_TODAY_SQL`
#: does not count one for a paying account.
_TRIAL_CALLS_SQL: Final = (
    "SELECT count(*) FROM calls WHERE tenant_id = :tid AND trial_call AND created_at >= :since "
    "AND not_placed_reason IS NULL"
)


async def trial_seconds_used(session: AsyncSession, *, tenant_id: UUID, trial: TrialState) -> int:
    """Seconds of test calls this trial has used (D-697): every `trial_call` row since it
    started. A call still running counts as nothing until its length is recorded, which the
    one-call-at-a-time line and the per-call cut-off bound to one call's worth."""
    row = await session.execute(
        text(_TRIAL_SECONDS_SQL), {"tid": tenant_id, "since": trial.started_at}
    )
    return int(row.scalar() or 0)


async def trial_calls_since(session: AsyncSession, *, tenant_id: UUID, since: datetime) -> int:
    """Test calls this account has placed since `since`: the daily cap's count."""
    row = await session.execute(text(_TRIAL_CALLS_SQL), {"tid": tenant_id, "since": since})
    return int(row.scalar() or 0)


def minutes_of(seconds: int) -> int:
    """Whole minutes, rounded UP: a client who has used 61 seconds has used 2 minutes."""
    return -(-seconds // 60)


__all__ = [
    "DEFAULT_ERASURE_GRACE_DAYS",
    "EXPIRY_REASON",
    "INBOUND_CUTOVER_JOB",
    "MAX_ERASURE_GRACE_DAYS",
    "MAX_FREE_MINUTES",
    "MAX_TRIAL_DAYS",
    "MINUTES_USED_REASON",
    "MIN_ERASURE_GRACE_DAYS",
    "MIN_FREE_MINUTES",
    "MIN_TRIAL_DAYS",
    "ON_TRIAL_ROW_SQL",
    "PAID_REASON",
    "REPLACED_REASON",
    "TRIAL_ACTIVE",
    "TRIAL_CONVERTED",
    "TRIAL_COVERED_META_KEY",
    "TRIAL_EXPIRED",
    "TRIAL_HUMAN_OUTCOMES",
    "TRIAL_STOPPED",
    "TrialState",
    "counter_epoch",
    "end_trial",
    "gift_trial_in_month",
    "lock_tenant_trial",
    "mark_erasure_filed",
    "minutes_of",
    "read_trial",
    "replace_open_trial",
    "reset_client_counters",
    "start_new_account_trial",
    "start_trial",
    "trial_billing_active",
    "trial_calls_since",
    "trial_cost_breakdown",
    "trial_cost_to_us_inr",
    "trial_covers",
    "trial_overlaps",
    "trial_seconds_used",
]
