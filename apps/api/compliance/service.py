"""The compliance gate — the ONE function every dispatch path must call.

Hard rule 5, stated as code: campaign launch, the D-21 "call this lead" button and the
instant-lead-callback webhook all place outbound calls, so they all pass through here.
There is **no bypass flag, not even for testing** — staging fixtures exist for that. A
`for_testing=True` parameter on this function would be the single most likely cause of
a real TRAI violation, because the one place it gets left on is production.

Checks, in the order that fails cheapest-first:

1. **Big red switch** — a global outbound halt beats every other consideration.
1b. **Account lifecycle** — a `suspended` or `churned` organization dials nothing. The
   status was written by nothing until the admin lifecycle route landed, so this was
   the check that made suspending a client stop their campaigns rather than recolour a
   row (`account_stopped_blocker`). Inbound is unaffected, like everything here.
2. **Spend caps** — a capped tenant's outbound is refused (TRD §9); inbound is
   unaffected, which is why this gate is outbound-only.
2b. **Prepaid credits** — a self-serve tenant with an empty wallet cannot dial (D-34).
   Checked for `self_serve`/`trial` only: a managed client is invoiced against a
   retainer, and blocking their calls over a credit balance they never bought would be
   an outage caused by a concept that does not apply to them.
2c. **Subscriber KYC and the no-cold-calls pledge (D-692)** — every tenant, whatever its
   tier, needs a verified KYC record (and a completed DigiLocker run when an admin has
   required one) and an accepted, current pledge before it may dial. These REPLACE the
   client's DLT entity chain and the bound DLT-registered number as the outbound
   precondition; `docs/ROADMAP.md` D-692 records why and the open counsel questions.
3. **Calling hours** — the PLATFORM window, 09:00-21:00 IST (SEC-COMP §2.5). India is
   one timezone, so there is nothing per-tenant to resolve; a campaign may NARROW its
   own window, and because that is a campaign fact rather than a number fact it is
   asked by `campaigns.service.campaign_dialable_now` at the same per-dial moment.
4. **DNC** — global + tenant entries, read LIVE. Additions must take effect before the
   next dispatch tick (hard rule 5), so this must never be cached.
5. **Disclosure line** — an agent without one may not dial at all.
5b. **Truthful-answer drift** — an agent the half-hourly sweep has PROVEN, within the
   last day, to be running a prompt with no truthful-answer directive in it may not
   dial (D-562, `truthful_answer_drift_blocker`). It is the one check here fed by a
   measurement of the voice platform rather than by a row somebody set, and it is
   scoped to that verdict alone: ordinary drift does not stop a client's calling.
6. **India-only destination** — a non-`+91` number is out of scope for the freeze
   (LEGAL-OPS-PLAYBOOK §14/§18) and refused before a line is seized (`destination_not_india`).
7. **The DLT regulatory layer — INACTIVE under D-692.** Calevate's TM registration, the
   client's PE-TM chain (`registration.outbound_entity_blockers`) and the agent's own
   DLT-registered header (`agents.service.agent_outbound_number_blocker`) are no longer
   asked by this gate. The functions and the data stay (hard rule 8); KYC and the pledge
   (2c) carry the outbound precondition instead.
7b. **The declared calling numbers (D-941, amends D-762).** From
   `a2p_declaration_enforced_from` (IST) an automated call from a number the client has not
   declared is unsolicited commercial communication under the TCCCPR amendment of 18 Sep
   2026, so every voice dial is refused unless the client's declaration covers every number
   the agent can present (`autodialer.a2p_dial_blocker`). Before that day nothing is
   refused. A WhatsApp message is not a call and does not ask it (`places_call=False`).

Inbound calls never reach this function: the caller initiated them, which is the
consent-clean property D-38 leads with.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time
from typing import TYPE_CHECKING, Any, Final
from uuid import UUID

from calevate_shared.call_script import (
    CallScript,
    compile_call_script,
    opening_line_of,
    outbound_opening_of,
)
from calevate_shared.calling_window import CALLING_HOURS_RULE as _CALLING_HOURS_RULE
from calevate_shared.calling_window import DEFAULT_WINDOW as _DEFAULT_WINDOW
from calevate_shared.calling_window import IST
from calevate_shared.engine import (
    DisclosurePosture,
    join_first_words,
    notice_fields,
    said_as_taught,
    said_notices,
)
from calevate_shared.opening_notices import first_words_disclose
from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.models import AGENT_READY_STATUS
from apps.api.agents.reconciliation import (
    TRUTHFUL_ANSWER_MISSING,
    TRUTHFUL_ANSWER_VERDICT_TTL_S,
)
from apps.api.billing.caps import ceiling_reached_at_zero
from apps.api.billing.dispute_hold import DISPUTE_HOLD_REASON, dispute_hold_active
from apps.api.billing.first_payment import has_paid
from apps.api.billing.platform_fee import (
    PLATFORM_FEE_PAUSE_REASON,
    platform_fee_paused,
)
from apps.api.billing.rates import PREPAID_TIERS
from apps.api.billing.service import current_billing_month, get_balance, plan_tier_of
from apps.api.billing.trials import trial_billing_active
from apps.api.callbacks.service import cancel_for_phones
from apps.api.compliance.autodialer import a2p_dial_blocker
from apps.api.compliance.call_notices import AI_NOTICE_SQL, RECORDING_NOTICE_SQL
from apps.api.compliance.caller_ref import ANONYMIZED_PREFIX
from apps.api.compliance.dnc_recall import enqueue_dnc_recall
from apps.api.compliance.engine_dnc import queue_engine_dnc_push
from apps.api.compliance.kyc import (
    DIGILOCKER_REQUIRED_REASON,
    KYC_MISSING_REASON,
    KycRecord,
    kyc_not_verified_reason,
    read_kyc,
)
from apps.api.compliance.models import (
    CALLBACK_SUPPRESSED_REASON,
    CONSENT_STATUSES,
    DNC_REMOVABLE_SOURCES,
)
from apps.api.compliance.outbound_pledge import pledge_blocker
from apps.api.compliance.pacing import (
    PERSON_ON_A_CALL_REASON,
    pacing_reason,
    person_on_a_call,
    person_pacing_opens_at,
)
from apps.api.compliance.pacing import PERSON_ON_A_CALL_RULE as _PERSON_ON_A_CALL_RULE
from apps.api.compliance.trial_access import (
    NOT_ON_TRIAL_REASON,
    NOT_ON_TRIAL_RULE,
    TRIAL_REFUSALS,
    read_trial_access,
)
from apps.api.core.alerting import record_compliance_block
from apps.api.core.errors import ProblemError
from apps.api.core.loadshed import get_platform_status
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.engine import engine_for
from apps.api.engine.capabilities import engine_capabilities
from apps.api.legal.service import agreements_blocker

if TYPE_CHECKING:
    # Type only: `agents.service` reaches this module through the gate's own imports.
    from apps.api.agents.service import LineDial

log = get_logger(__name__)

# IMPORTED, NOT DEFINED. The window is needed by `apps/voice-runtime`'s in-call callback
# tool, which may not import this module (hard rule 3;
# `tests/voice_runtime_import_surface_test.py` boots the service and reads `sys.modules`),
# so it lives in `calevate_shared.calling_window` with `IST`; one definition both
# deployables reach, rather than two spellings of a legal boundary.
DEFAULT_WINDOW = _DEFAULT_WINDOW

# The client-facing wording of the two tenant-level refusals, shared with the campaign
# launch gate so the same condition never gets explained two different ways.
SPEND_CAP_REASON = "This account has reached its spending cap for the month."
# ⚠ THE SECOND SENTENCE IS REVERSED AS OF 8 SEP 2026 AND USED TO READ "Incoming calls
# are still answered." (D-521). That was true of the code that day and D-551 made it
# false: at a balance of zero or below `agents.service.reconcile_inbound_answering`
# silences every answering agent through the engine, so the phone genuinely stops being
# answered and a caller hears `agents.service.CREDIT_STOP_MESSAGE` instead.
#
# Prepaid is the default motion, so this is the refusal most clients will eventually read
# — on a blocked lead, on the launch gate and on the readiness screen — and a reassurance
# here would be the most expensive false sentence in the product: the owner reads it, does
# nothing, and their callers go on being turned away. It therefore says BOTH halves and
# says that a top-up undoes both, matching `crm/attention.BLOCK_REMEDIES["no_credits"]`
# fact for fact — a client must not get two accounts of one event on two screens.
#
# What it deliberately does NOT do is tell the client what to say to a caller: the in-call
# message gives no reason (`agents.service.credit_stop_prompt`), and the screens that have
# room for it say so. This string has to fit beside a blocked lead.
NO_CREDITS_REASON = (
    "This account has no calling credit left, so we have stopped making outgoing calls "
    "and the agents are no longer answering incoming ones. Adding credit starts both "
    "again straight away."
)

#: The `consent_ledger` statuses that stop a dial (D-117). Derived from the ledger's own
#: vocabulary rather than spelled here — `granted` is the only member that is not a
#: refusal, so a status added to `CONSENT_STATUSES` tomorrow blocks by default and has to
#: be argued INTO the allowed set, which is the safe direction on a compliance gate.
DIAL_REFUSING_CONSENT_STATUSES: frozenset[str] = frozenset(CONSENT_STATUSES) - {"granted"}

#: The rule name the platform-wide outbound halt refuses under. NAMED HERE, beside the
#: gate that produces it, because a second reader now has to say the same word: the
#: dispatcher re-asks the halt per contact with the cache forced (see
#: `campaign_dispatch._dispatch_for_campaign`), and a literal spelled twice is a metric
#: label and a runbook query that drift apart the first time either is edited.
BIG_RED_SWITCH_RULE = "big_red_switch"
BIG_RED_SWITCH_REASON = "Outbound calling is halted platform-wide by the operations team."

#: THE DRAIN'S REFUSAL (D-544). Not a halt and not a shed: a planned maintenance window
#: has opened and the platform has stopped ACCEPTING new work while the work already
#: running finishes.
#:
#: It is a separate rule from `big_red_switch` because the two are separate facts an
#: operator reads on the same screen — a halt is somebody pulling a lever because
#: something is wrong, a drain is a window on the calendar doing exactly what it said it
#: would — and `compliance_blocks{rule=...}` is the metric that has to tell them apart
#: (`runbooks/campaign-stall.md` §8 promises it can).
#:
#: NOT A MEMBER OF `PERSON_LEVEL_REFUSALS`, which is the load-bearing half. A maintenance
#: refusal is a fact about the CLOCK, not about the person: the contact goes back on the
#: retry ladder rather than being settled, so a campaign stopped by a window resumes
#: through the same contacts it was working when the window opened. Settling them here
#: would be the founder's "must come back where it was" quietly failing — every contact
#: refused during the drain would be terminally done, and the campaign would complete
#: having never rung them.
MAINTENANCE_DRAIN_RULE = "platform_maintenance"
MAINTENANCE_DRAIN_REASON = (
    "Calevate is in a planned maintenance window, so no new calls are being started "
    "right now. Calls already in progress are finishing normally, your campaign keeps "
    "its place, and dialling resumes by itself when the window closes."
)

#: The refusal outside 09:00-21:00 IST (`calevate_shared.calling_window.CALLING_HOURS_RULE`,
#: shared with the engine adapter's refusal of the same hours) and its sentence.
CALLING_HOURS_RULE = _CALLING_HOURS_RULE
CALLING_HOURS_REASON = "Outbound calls are only placed between 9:00 and 21:00 IST."

#: The refusals that are facts about the PERSON, not about the account, the agent, the
#: paperwork or the clock — the ones that do not become false by waiting.
#:
#: A batch dialler has to know the difference, because it decides whether a refused
#: contact is SETTLED or goes back on the retry ladder. `dnc` was the dispatcher's own
#: hardcoded answer to that question and `no_consent` (D-117) was added to the gate
#: without it, so a person who had explicitly withdrawn permission was re-claimed,
#: re-gated and refused again every thirty minutes for as long as the campaign
#: existed — and because the contact never left `pending`, the campaign never
#: auto-completed and its `campaign.completed` event never fired.
#:
#: Named HERE, beside the rules that produce it, rather than in the dispatcher: a
#: consumer of this gate must not hold its own opinion about which of our refusals are
#: permanent, and the next per-person rule added to `check_dispatch` has one obvious
#: place to declare itself. Membership is deliberately conservative — everything not
#: listed is treated as transient and retried, which is the safe direction for a
#: SETTLEMENT decision (a retried contact is re-gated; a wrongly-settled one is not).
#: `destination_not_india` is the third, and it is here for the same defect this constant
#: was written about rather than for tidiness. `campaign_contacts.phone_e164` is written
#: once and never rewritten except by the erasure sweep, which settles the row terminally
#: in the same statement (`retention._CAMPAIGN_CONTACT_ERASE_SQL`) — so a contact refused
#: for being outside India is refused identically forever. Treated as transient it was
#: re-claimed, re-gated and refunded every thirty minutes for the life of the campaign,
#: and because it never left `pending` the campaign never auto-completed and its
#: `campaign.completed` event never fired: `no_consent`'s bug, one rule along.
#:
#: `add_contacts` closed the INGRESS (it counts well-formed foreign numbers as `foreign`
#: and stores none), and its own comment says the dispatcher "would claim, refuse
#: (`destination_not_india`) and never settle" — which was true and was left standing for
#: every row uploaded before that guard. Closing the door does not settle who is already
#: inside.
#:
#: The membership test the docstring above states is met: the freeze is a fact about the
#: DESTINATION, not about the account, the clock or the paperwork, and waiting does not
#: make a US number Indian. Lifting the freeze would leave these rows settled — but that
#: is a scope decision (LEGAL-OPS-PLAYBOOK §14/§18) that has to move contacts by
#: migration anyway, not something a retry ladder should be holding open in the meantime.
#: `consent_expired` is the FOURTH, and it is here because keeping it out was the same
#: defect a third time. The comment that excluded it argued "a re-grant makes the number
#: dialable again, so a batch dialler keeps such a contact on the retry ladder" — which is
#: true, and is ALSO true word for word of `no_consent`, whose `withdrawn` arm is lifted by
#: exactly the same re-grant and which is settled. Two contradictory doctrines for one
#: ledger, and the transient half produced the livelock this constant was written about:
#: an `expires_at` in the past only ever recedes further, so nothing the dispatcher does
#: or waits for lifts it, and the contact was re-claimed, re-gated and refunded every
#: thirty minutes for the life of the campaign while the campaign never auto-completed.
#: The membership test holds on the reading that decides settlements — "can waiting help?"
#: — rather than on the surface word "clock": `calling_hours` is about the clock and
#: becomes FALSE by waiting; a lapsed permission becomes more true. Only an affirmative
#: act by the PERSON lifts it, which is the definition of a person-level fact.
#: An account on the SERVICE/TRANSACTIONAL footing refused this dial because there is no
#: opt-in on file at all (D-624). Distinct from `no_consent`, which means an opt-in EXISTS
#: and says no — and the distinction is the operator's, not a nicety: one is fixed by
#: capturing consent, the other by never calling this person again.
NO_CONSENT_RECORD_RULE = "no_consent_record"

#: ⚠ `no_consent_record` IS PERSON-LEVEL, and getting this wrong is the livelock
#: `PERSON_LEVEL_REFUSALS` exists for. A missing opt-in does not become present by waiting
#: thirty minutes, so a batch dialler must SETTLE the contact rather than re-claim it every
#: tick for ever. Only an affirmative act by the person — a form, a booking, a reply, an
#: inbound call — lifts it, which is the membership test this set applies.
#: `destination_erased` is person-level for `destination_not_india`'s reason: the value is
#: a placeholder that never becomes a number again.
PERSON_LEVEL_REFUSALS: frozenset[str] = frozenset(
    {
        "dnc",
        "no_consent",
        "destination_not_india",
        "consent_expired",
        NO_CONSENT_RECORD_RULE,
        "destination_erased",
    }
)


async def outbound_requires_consent(session: AsyncSession, *, tenant_id: UUID) -> bool:
    """Is this account on the service/transactional footing (D-624)?

    Read from `organizations` rather than carried in the caller's arguments, because every
    caller of `check_dispatch` would otherwise have to fetch and pass it, and one that
    forgot would silently get the permissive answer — a fail-OPEN default on the one check
    standing in for a removed backstop. Asked only when the consent row is ABSENT, so the
    common path (a number with a ledger row, either way) costs nothing.

    A missing organization row answers FALSE rather than raising: `check_dispatch` is a
    gate whose other clauses have already resolved the tenant, so a row that vanished
    mid-request is a concurrent deletion, and refusing every dial on an account being
    deleted would be a worse failure than the permissive default it falls back to.
    """
    row = (
        await session.execute(
            text("SELECT outbound_requires_consent FROM organizations WHERE id = :tid"),
            {"tid": tenant_id},
        )
    ).first()
    return bool(row[0]) if row is not None else False


#: The India-only freeze, as a dial predicate. LEGAL-OPS-PLAYBOOK's scope is frozen to
#: Andhra Pradesh + Telangana / India-only B2B: no foreign clients, and its stop-list is
#: explicit that no US/EU/UK outbound goes out "just this once" (§18.8, §14). `+91` is the
#: only country code Calevate dials, so a destination that is not `+91` is refused at the
#: gate before a line is seized — the authoritative enforcement point for the freeze.
INDIA_E164_PREFIX = "+91"
DESTINATION_NOT_INDIA_REASON = (
    "Calevate places calls to Indian (+91) numbers only. This destination is outside "
    "India and cannot be dialled."
)
#: The account has rung this person `person_daily_call_cap` times in 24 hours (D-1046,
#: `compliance/pacing`). Transient: it lifts at `DispatchDecision.opens_at`.
PERSON_CONTACT_PACING_RULE = "person_contact_pacing"
PERSON_ON_A_CALL_RULE = _PERSON_ON_A_CALL_RULE
DESTINATION_ERASED_RULE = "destination_erased"
DESTINATION_ERASED_REASON = (
    "This person's number was deleted from this account, under a deletion request or at "
    "the end of its retention period, so there is no number left to call."
)


@dataclass(frozen=True, slots=True)
class DispatchDecision:
    allowed: bool
    reason: str | None = None
    rule: str | None = None
    #: When a refusal that lifts at a known instant lifts (`PERSON_CONTACT_PACING_RULE`), so
    #: a batch dialler can wait exactly that long; None for every other decision.
    opens_at: datetime | None = None


def ist_now() -> datetime:
    return datetime.now(IST)


def within_calling_hours(
    now_ist: datetime | None = None, window: tuple[time, time] = DEFAULT_WINDOW
) -> bool:
    """HALF-OPEN: `start <= t < end`, so 21:00:00 IST is OUTSIDE (D-311).

    The rule is written as a PROHIBITION, not as a permission: TCCCPR 2018 forbids a
    commercial communication "between 2100 hours and 0900 hours" (TRAI's own framing,
    carried forward from TCCCPR 2010 reg. 12 and unchanged by the Second Amendment of
    12 Feb 2025). 21:00:00 is the first instant of the forbidden band, not the last of
    the permitted one — so an inclusive upper bound, which is what this was, put a dial
    on the wrong side of it for the whole of the 21:00:00 second. A subscriber's
    complaint carries a wall-clock time, and "21:00" on a complaint is a violation on
    its face whatever our comparison operator thought.

    It also makes this repo say one thing about a time window: `agents/business_hours.
    is_after_hours` already uses `opens <= t < closes`, and two conventions for one
    concept is the drift CLAUDE.md names as a defect even when both work — with the
    extra property here that the two disagreed in the UNSAFE direction.

    The lower bound stays inclusive, and that asymmetry is the rule's: 09:00:00 is the
    first instant OUTSIDE the forbidden band, so the window opens on it.
    """
    current = (now_ist or ist_now()).time()
    start, end = window
    return start <= current < end


# The client-facing wording of the two lifecycle refusals. Shared with the campaign
# launch gate for the reason `SPEND_CAP_REASON` is: one condition, one sentence.
ACCOUNT_SUSPENDED_REASON = "This account is suspended and cannot place calls."
ACCOUNT_CLOSED_REASON = "This account is closed."

# The `organizations.status` values that stop outbound dialling. `prospect`,
# `onboarding` and `active` all dial: an onboarding client placing their first test call
# is the point of onboarding.
_STOPPED_STATUSES = {"suspended": ACCOUNT_SUSPENDED_REASON, "churned": ACCOUNT_CLOSED_REASON}


async def account_stopped_blocker(
    session: AsyncSession, *, tenant_id: UUID
) -> tuple[str, str] | None:
    """`(rule, reason)` if this ACCOUNT's lifecycle state stops its outbound, else None.

    `organizations.status` carried a five-value CHECK from the first migration and was
    written by NOTHING until the admin lifecycle route landed; the only reader was the
    health board's ended-account filter (`admin/health.py`). That made "suspend this
    client" a change of colour on a screen — the campaigns kept dialling, which for a
    client we suspended over complaints or non-payment is a compliance problem and not
    merely a billing one. This is the predicate that makes the status mean something.

    It sits in the DIAL gate rather than in the dispatcher because `check_dispatch` is
    the one function every outbound path calls (hard rule 5): the campaign tick, the
    D-21 "call this lead" button, the instant-lead-callback webhook and the WhatsApp
    escalation all pass through it, and a suspension has to stop all four. It is asked
    again in `campaigns.service.launch_blockers`, under this same rule name, for the
    reason that gate asks about caps and credits: a campaign that launches "ready" and is
    then refused on every contact is worse than a launch button that says why.

    INBOUND IS UNTOUCHED, deliberately and for the reason the whole gate is
    outbound-only: a suspended client's own customers still ring their number, and
    dropping those calls punishes the caller. Suspension stops US dialling OUT.

    FAILS CLOSED. A tenant whose row is not visible — soft-deleted, or an id from
    another tenant under RLS — is refused rather than waved through: every other answer
    here is "we could not confirm this account may dial", and dialling on that is the
    error that cannot be taken back.
    """
    row = (
        await session.execute(
            text("SELECT status, deleted_at FROM organizations WHERE id = :tid"),
            {"tid": tenant_id},
        )
    ).first()
    if row is None:
        return ("account_missing", ACCOUNT_CLOSED_REASON)
    status, deleted_at = str(row[0]), row[1]
    if deleted_at is not None:
        return ("account_closed", ACCOUNT_CLOSED_REASON)
    reason = _STOPPED_STATUSES.get(status)
    if reason is None:
        return None
    # Two literal pairs rather than one conditional: `scripts/check_docs_drift.
    # emitted_rule_names` reads rule names off string-first tuples, and a conditional
    # expression hid `account_suspended` from it.
    if status == "suspended":
        return ("account_suspended", reason)
    return ("account_closed", reason)


async def spend_capped(session: AsyncSession, *, tenant_id: UUID) -> bool:
    """Has this tenant hit its monthly cap? (TRD §9.)

    Split out of `check_dispatch` because the campaign LAUNCH gate asks the identical
    question (SEC-COMP §3 lists per-tenant caps among the launch blockers). One
    implementation, two callers: a campaign that launches "ready" and is then refused
    on every dial is the shape this prevents.

    **The month is part of the question.** The flag is only ever written by the post-call
    pipeline's meter, which runs when a call completes — so a capped tenant meters
    nothing, and the flag cannot clear itself. For a tenant with inbound traffic that
    resolves on its own (inbound is never gated, so it still meters and rolls the month
    over). For an outbound-only tenant — a campaign client, exactly the kind that hits a
    cap — it is a deadlock: capped in July, refused every dial in August, no call ever
    completes to clear it, forever. Reading the month here makes a stale cap stop being
    a cap at the billing boundary rather than at the mercy of the next metered call. The
    same reasoning applies to a raised ceiling: it takes effect immediately instead of
    on the next call that manages to get through.

    A month with no counters yet is asked whether a ceiling is reached at zero: a zero cap
    (the client's stop button) armed last month sits on a stale row, and the first dials
    of the new month would otherwise go out until one completed and the meter re-armed it.
    """
    row = (
        await session.execute(
            text("SELECT capped, month FROM spend_state WHERE tenant_id = :tid"),
            {"tid": tenant_id},
        )
    ).first()
    if row is not None and str(row[1]) == current_billing_month():
        return bool(row[0])
    return await ceiling_reached_at_zero(session, tenant_id=tenant_id)


# The tiers whose identity we have not verified out of band. `credits_exhausted` draws
# the same line for the same shape of reason, and it is named ONCE so the two predicates
# cannot drift into disagreeing about which motion a tenant is on.
#
# ⚠ **IT WAS NOT NAMED ONCE, AND THE PREDICATE THIS COMMENT NAMES WAS THE ONE SPELLING IT
# OUT.** `credits_exhausted` carried the literal `("self_serve", "trial")` four lines
# above this constant, which is the exact defect the sentence above claims to have closed
# — the same shape `usage_summary` had when it spelled `PREPAID_TIERS` both ways four
# lines apart. What it would have cost: a fourth prepaid tier added to this tuple and not
# to that literal is a motion whose wallet the METER goes on draining while the DIAL GATE
# stops refusing an empty one, so the balance runs negative and nothing stops it.
#
# **DERIVED FROM `billing.rates.PREPAID_TIERS`, NOT RESTATED.** There is one fact here —
# which plan tiers pay up front — and it already had a home in the lowest money module,
# where `usage_summary`, `charge_for_call` and the meter all read it. Two constants with
# identical contents in two packages is the same defect one level up: the money side and
# the gate side would go on agreeing right up until somebody edited one. The NAME stays,
# because five modules import it and because "the tiers we have not verified out of band"
# is the compliance-side reason for caring about the same set.
#
# ⚠ **AND D-521 SPLIT THEM APART AGAIN, ON PURPOSE. READ THIS BEFORE RE-DERIVING IT.**
# The derivation above was right about the mechanism and wrong about the premise: it
# assumed there is ONE fact here. There are two, and they had the same answer only while
# every prepaid account was an unattended signup:
#
#   * **`PREPAID_TIERS` — does this account pay from a wallet?** D-521 made that the
#     default, so it now also contains `prepaid`;
#   * **`SELF_SERVE_TIERS` — did a STRANGER open this account?** The admin hold queue
#     (`admin/holds.py`) and the directory's holds badge pre-filter on it. `kyc_blocker`
#     asked it until D-692 made KYC an every-tier outbound precondition, and the
#     first-campaign hold until D-783 removed it. `prepaid` is a tier an OPERATOR types
#     into the wizard for a client they have met, so it does NOT join this set: had it,
#     the migration that moved every existing tenant onto prepaid would have put every
#     client on the stranger-signup work list.
#
# Spelled literally rather than derived from `PREPAID_TIERS` because it is now a
# DIFFERENT fact, not a copy of one. What the derivation was protecting — that the wallet
# never drains for a tier the dial gate does not stop — survives as CONTAINMENT rather
# than equality, and `tests/plan_tier_split_test.py` asserts it: every member here must be
# in `PREPAID_TIERS`, and every member of `PLAN_TIERS` must be accounted for by one branch
# or the other. A new tier that reaches neither is the failure both spellings exist for.
SELF_SERVE_TIERS: Final[tuple[str, ...]] = ("self_serve", "trial")


async def credits_exhausted(session: AsyncSession, *, tenant_id: UUID) -> bool:
    """PREPAID tiers only (D-34, widened by D-521). A `managed` client is invoiced
    against a retainer, so blocking them over a wallet they never bought would be an
    outage caused by a concept that does not apply to them. Shared with the launch gate
    for the same reason `spend_capped` is.

    **IT ASKS `PREPAID_TIERS`, NOT `SELF_SERVE_TIERS`, AND THOSE STOPPED BEING ONE
    QUESTION WITH D-521.** The question here is "does this account pay from a wallet",
    which is the money set; the identity gates below ask the other one. Reading the
    compliance alias here would have left every `prepaid` tenant — i.e. nearly all of
    them — dialling on an empty wallet, which is the defect D-521 was raised to fix.

    ⚠ **"INBOUND SURVIVES A ZERO BALANCE AND MUST GO ON DOING SO" IS WITHDRAWN, AND THIS
    DOCSTRING USED TO SAY IT.** The founder reversed it on 8 Sep 2026, and the sentence it
    rested on — "a clinic whose phone stops being answered because a top-up lapsed is a
    clinic that leaves" — turned out to be an argument for a state nobody could pay for:
    inbound passed through no gate AND `workers/pipeline.py` debited every answered minute
    anyway, so the wallet went unboundedly negative and we absorbed it. Answering for free
    was never the alternative on offer.

    **WHAT THIS PREDICATE NOW DECIDES, AND WHAT IT STILL DOES NOT.** It is still reached
    from `check_dispatch` (which refuses an inbound-only agent with `agent_inbound_only`
    before it asks any money question) and from the campaign launch and dispatch gates. It
    is ALSO now the question `agents.service.reconcile_inbound_answering` asks before it
    tells the engine what an answering agent should say, and the question
    `workers/pipeline.py` asks before it debits an inbound call. It does not gate an
    inbound call itself, because nothing of ours is reached before the vendor answers one:
    the enforcement is durable state at the engine, applied on the edge.

    ONE DEFINITION, ASKED BY EVERY SURFACE. That is what makes the phone, the wallet, the
    dial gate, the admin health board and the client's own credits screen incapable of
    disagreeing about whether this account has run out.
    """
    tier = await plan_tier_of(session, tenant_id)
    if tier not in PREPAID_TIERS:
        return False
    # A TRIAL BYPASSES THE CREDIT GATE ENTIRELY (D-536), and the arm is HERE rather than
    # beside the call in `check_dispatch`, on purpose.
    #
    # The founder explicitly refused the alternative — grant the client credit and let the
    # ordinary gate honour it — because the ledger would then assert they were given money
    # nobody gave them, which is the lie D-39 declined to seed opening balances over. So a
    # trial writes nothing to `credit_ledger` and this predicate learns one more reason a
    # wallet may not stop a dial.
    #
    # PUTTING IT IN THE PREDICATE BUYS THREE THINGS A SECOND `if` IN THE GATE COULD NOT.
    # The gate's ORDER is untouched, which matters: the audit's finding that an inbound
    # line survives a zero balance rests on `agent_inbound_only` being answered before any
    # money question, and it still is. Every OTHER reader of this predicate — the admin
    # health board, `legal/readiness.py`, the campaign launch and dispatch gates, the
    # client's own wallet summary and the attention queue's `no_credits` copy — gets the
    # same answer without any of them learning what a trial is. And there stays exactly ONE
    # definition of "this account may not dial for want of money", which is the property
    # this whole function was extracted to hold.
    #
    # ONLY THIS GATE. KYC, the agreements, the spend cap, calling hours, DNC, consent, the
    # AI disclosure, the India-only destination, and the DLT chain
    # are all unchanged and all still bite. A trial is a BILLING state; there is no reading
    # of "everything is on us" that reaches TRAI.
    if await trial_billing_active(session, tenant_id=tenant_id):
        return False
    balance = await get_balance(session, tenant_id=tenant_id)
    return balance.is_exhausted


async def kyc_blocker(session: AsyncSession, *, tenant_id: UUID) -> tuple[str, str] | None:
    """`(rule, reason)` if subscriber KYC blocks this tenant's outbound, else None.

    Returns the PAIR rather than a bool because the two failures are different facts
    with different next actions — nothing filed at all, versus filed and not cleared —
    and both the dial gate and the launch preview must name them identically. Split out
    here, and not inlined into `check_dispatch`, for exactly the reason `spend_capped`
    is: `campaigns.service.launch_blockers` asks the same question, and a campaign that
    launches "ready" and is then refused on every dial is the shape that produces.

    EVERY TIER (D-692): with the client DLT requirement gone, a managed account's identity
    is no longer proven by a Principal Entity registration, so this is what proves it.
    The third rule is the admin's "require DigiLocker" override, which holds outbound
    until a run completes after the requirement was set (`KycRecord.digilocker_outstanding`).
    """
    return kyc_rule(await read_kyc(session, tenant_id=tenant_id))


def kyc_rule(record: KycRecord) -> tuple[str, str] | None:
    """`kyc_blocker`'s decision on a record already read: the held-accounts queue reads every
    self-serve client's record in one scan (`admin/holds.py`) and asks this, so the queue and
    the dial gate cannot disagree."""
    if not record.recorded or record.status == "not_started":
        return ("kyc_missing", KYC_MISSING_REASON)
    if not record.is_verified:
        return ("kyc_not_verified", kyc_not_verified_reason(str(record.status)))
    if record.digilocker_outstanding:
        return ("kyc_digilocker_required", DIGILOCKER_REQUIRED_REASON)
    return None


async def outbound_pledge_blocker(
    session: AsyncSession, *, tenant_id: UUID
) -> tuple[str, str] | None:
    """`(rule, reason)` if the no-cold-calls pledge blocks this tenant's outbound (D-692).

    Re-exported from `compliance.outbound_pledge` so every gate composes it from this
    module, beside `kyc_blocker`, the way the launch preview and the dial gate already do.
    """
    return await pledge_blocker(session, tenant_id=tenant_id)


def dial_refusal_for_agent_status(
    status: str, *, trial_call: bool = False
) -> tuple[str, str] | None:
    """`(rule, reason)` when an agent in `status` may not dial, `None` when it may.

    ONE LINE OF `check_dispatch`, LIFTED OUT SO A GUARD CAN RUN IT (D-440). It is not a
    refactor for its own sake: the agent lifecycle grew a fourth state and this test is
    the only thing standing between a retired agent and a phone, yet nothing in the tree
    could ask it a question. `scripts/check_compliance_invariants.py` now exercises this
    over the WHOLE `AGENT_STATUSES` vocabulary and fails the build if more than one state
    is dialable, or if the launch gate and this one stop agreeing about which — so a fifth
    status enrolls itself in the check on the day it is declared, and the widening that
    used to be one green character (`status not in ("live", "archived")`) is red.

    AN ALLOW-LIST OF EXACTLY ONE, and deny-by-default is the point: a state this function
    has never heard of is refused, so the failure mode of a forgotten state is an agent
    that cannot dial rather than one that can.

    A FREE-TRIAL TEST CALL ADMITS ONE MORE, the ready state (D-853): during a trial the
    owner tries any agent they have got ready on their own phone, without switching it on
    to take calls. Only the `trial_call` path asks with it, `check_dispatch` also requires
    that agent to be published, and the invariants check holds this set to exactly the live
    one plus the state `prepare_agent` moves to.
    """
    if status == "live":
        return None
    if trial_call and status == AGENT_READY_STATUS:
        return None
    if trial_call and status == "draft":
        return (AGENT_NOT_READY_RULE, AGENT_NOT_READY_REASON)
    return ("agent_not_live", "This agent is not live yet.")


#: A direct call (call-back, call again, Make a call, a new lead's call, a follow-up) for an
#: agent that holds no engine agent of its own, with no running campaign holding the person
#: and no live inbound line in its voice to place it through (D-1019 D1). Only assignments
#: hold an engine agent, so there is nothing to ring through; the sentence names the fix.
NO_ASSIGNMENT_RULE: Final = "no_assignment_to_call_through"
NO_ASSIGNMENT_REASON: Final = (
    "This agent is not working anywhere that can place this call. Start a campaign or put an "
    "inbound line live for it, then try again."
)


#: A trial test call from an agent nobody has got ready (D-853).
AGENT_NOT_READY_RULE: Final = "agent_not_ready"
AGENT_NOT_READY_REASON: Final = (
    "Get this agent ready first: press Get it ready on its page, then give it a test call."
)


#: The rule and the wording of the one refusal that comes from a MEASUREMENT of the voice
#: platform rather than from a row somebody set (D-562).
TRUTHFUL_ANSWER_DRIFT_RULE = "truthful_answer_drift"
#: Client-facing, and it has to be: this refusal appears on a blocked lead and on the
#: launch gate like every other. It says WHAT is wrong in the client's own terms (the
#: agent has stopped carrying the rule that makes it answer honestly), what we did about
#: it (stopped its outgoing calls), and the ONE action that fixes it (publish it again).
#: It names no prompt text (hard rule 6) and blames nobody: the usual cause is an edit
#: made on the voice platform's own dashboard, and the client may not have made it.
TRUTHFUL_ANSWER_DRIFT_REASON = (
    "This agent is no longer carrying the rule that makes it tell a caller it is an AI, "
    "so we have stopped it placing calls. Publishing the agent again restores the rule "
    "and the calling; if it was edited directly on the voice platform, undo that first."
)


async def truthful_answer_drift_blocker(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    agent_id: UUID,
    campaign_id: UUID | None = None,
    every_holder: bool = False,
    inbound_line_id: UUID | None = None,
) -> tuple[str, str] | None:
    """DETECTION BECAME ENFORCEMENT HERE (D-562). Has the drift sweep PROVEN, recently,
    that this agent is running a prompt with no truthful-answer directive in it?

    ═══ WHAT WAS WRONG ═══

    Hard rule 5 says an agent always answers truthfully when a caller asks whether it is
    an AI or whether the call is recorded, and that it is "verified against the engine on
    every publish and every drift sweep". Both verifications existed and only one of them
    did anything. The publish read-back REFUSES (`agents/service.publish_agent` rolls the
    transaction back on `not_applied`), but the half-hourly sweep — the only instrument
    that can ever see a vendor-dashboard edit or a prompt-length truncation, because
    nothing of ours runs in either case — wrote a verdict to a column, emailed a count,
    and stopped. Every call path went on dialling. The window between the sweep proving an
    agent could no longer answer that question honestly and a human reading the email was
    unbounded, and during it a client's line went on placing regulated outbound calls.

    ═══ WHY IT IS THIS VERDICT ONLY, AND NOT DRIFT ═══

    `not_applied` covers every provable divergence there is, whitespace in a client's
    script included. Halting a paying client's calling on a cosmetic difference would be a
    worse failure than the one being fixed here, and an outage that arrives twice an hour
    is one an operator disarms. So the sweep records WHICH property failed
    (`agents/reconciliation.recorded_drift_state`) and exactly one value reaches this
    function. An agent that has merely drifted keeps calling and keeps its alert.

    ═══ THE STALE VERDICT FAILS OPEN, AND THAT IS A DECISION ═══

    A verdict is evidence about the instant it was taken, and the ONLY thing that can
    restate or clear one is the sweep itself: `record_drift` is its sole writer, and a
    publish that fixes the agent does not touch the column. So a refusal that never expired
    would be, precisely, a refusal that the sweep's own death makes permanent — the
    operator republishes the agent, the engine is correct, and the calling stays stopped
    until a cron nobody has noticed is dead comes back. That is not a compliance posture;
    it converts a worker outage into an unrecoverable client outage, and it does it while
    every agent that drifted AFTER the cron died dials freely, because no verdict was ever
    written for them. Enforcing the last frozen snapshot is arbitrary rather than strict.

    So the refusal lives exactly as long as the measurement behind it
    (`TRUTHFUL_ANSWER_VERDICT_TTL_S`, a day — an order of magnitude more than the sweep
    needs to come round to every live object, asserted at import in
    `workers/engine_reconciliation.py`). Past it the system degrades to what it did before
    this function existed, WITH the alarms for the real fault already ringing: the sweep
    alerts `WORKER_TERMINAL`/`engine_drift_sweep_abandoned` when it cannot run, and the ops
    console reads `EngineDriftSummary.oldest_checked_at`, which exists for exactly this —
    "a number that stops moving means the cron is not running". The expiry is logged at
    WARNING with the agent id so the transition is visible in its own right; it raises no
    NEW alarm on purpose, because the cause is the sweep and the sweep alarms for itself.

    ONE INDEXED READ on `ix_engine_agent_routes_tenant (tenant_id, agent_id)`. The table is
    the RLS-exempt routing bridge, so a tenant session may read it; `tenant_id` is in the
    predicate anyway rather than being trusted to the exemption.

    ALL ACTIVE ROUTES FOR THE AGENT, not just its own vendor object: an experiment arm is
    a separate row with its own script and its own live callers (D-380), and an arm that
    has lost the directive is answering real people. The freshest such verdict decides —
    if that one has expired then every one of them has.

    SCOPED PER HOLDER for campaigns (D-1003). A campaign dials through its own engine agent,
    so `campaign_id` asks that engine agent's verdict alone: one campaign that lost the rule
    stops its own calls, not its voice's other campaigns. Without it the campaigns' routes
    are left out, so a campaign's verdict never stops its agent's own dials; the agent's own
    route, its arms, its lines and its test copy are asked as before. `every_holder` asks
    all of them, for a test call through a line's holder. `inbound_line_id` asks one live
    line's engine agent alone, for a call placed through it (D-1019), as `campaign_id` does.
    """
    holder = (
        "AND campaign_id = :cid "
        if campaign_id is not None
        else "AND inbound_line_id = :lid "
        if inbound_line_id is not None
        else ""
        if every_holder
        else "AND campaign_id IS NULL "
    )
    row = (
        await session.execute(
            text(
                "SELECT drift_checked_at, "
                "drift_checked_at > now() - make_interval(secs => :ttl) AS fresh "
                "FROM engine_agent_routes "
                "WHERE tenant_id = :tid AND agent_id = :aid AND active "
                "AND drift_state = :missing " + holder + "ORDER BY drift_checked_at DESC "
                "NULLS LAST LIMIT 1"
            ),
            {
                "tid": tenant_id,
                "aid": agent_id,
                "cid": campaign_id,
                "lid": inbound_line_id,
                "missing": TRUTHFUL_ANSWER_MISSING,
                "ttl": TRUTHFUL_ANSWER_VERDICT_TTL_S,
            },
        )
    ).first()
    if row is None:
        return None
    # `fresh` is NULL exactly when `drift_checked_at` is — a state `record_drift` cannot
    # produce, since it writes both in one statement. Treated as stale rather than as
    # fresh: a verdict we cannot date is a verdict we cannot say is current, and the
    # direction the rest of this function argues for is the one to be consistent about.
    if not bool(row[1]):
        log.warning(
            "truthful_answer_drift_verdict_expired",
            extra={
                "tenant_id": str(tenant_id),
                "agent_id": str(agent_id),
                # An age, not a timestamp: what an operator needs is how long ago the
                # sweep last confirmed this, and the console shows the same shape.
                "verdict_ttl_s": TRUTHFUL_ANSWER_VERDICT_TTL_S,
            },
        )
        return None
    return (TRUTHFUL_ANSWER_DRIFT_RULE, TRUTHFUL_ANSWER_DRIFT_REASON)


async def latest_call_consent(
    session: AsyncSession, *, tenant_id: UUID, phone_e164: str
) -> Row[Any] | None:
    """`(status, expires_at)` of this person's newest call consent, or None when none is on
    file. The one read the dial gate and a booking both answer from."""
    return (
        await session.execute(
            text(
                "SELECT status, expires_at FROM consent_ledger "
                "WHERE tenant_id = :tid AND phone_e164 = :phone AND purpose = 'callback' "
                "ORDER BY captured_at DESC, id DESC LIMIT 1"
            ),
            {"phone": phone_e164, "tid": tenant_id},
        )
    ).first()


async def account_dial_blockers(
    session: AsyncSession, *, tenant_id: UUID, trial_call: bool
) -> list[tuple[str, str]]:
    """Every ACCOUNT-level refusal of an outbound call, as `(rule, reason)`, in the order the
    dial gate asks them.

    `check_dispatch` refuses with the first one. The admin health board lists them all,
    passing `trial_call` as "is this account on a free trial", so it judges the call the
    account is actually allowed to place (a test call on a trial, a live call otherwise) and
    cannot report a refusal the dial would not make. The account's lifecycle state is not
    here: `check_dispatch` asks it before the agent, and `account_stopped_blocker` answers
    it for anyone else.
    """
    found: list[tuple[str, str]] = []
    # A FREE-TRIAL ACCOUNT PLACES TEST CALLS AND NOTHING ELSE (D-697), and only it does.
    # First, because KYC is not open to a trial account and must not be the refusal it reads.
    trial = await read_trial_access(session, tenant_id=tenant_id)
    # After the first payment the owner's test call is the paid one (D-859), from the
    # account's own number; `agents/trial_calls` asks what it needs beyond this gate.
    if trial_call and trial is None and not await has_paid(session, tenant_id=tenant_id):
        found.append((NOT_ON_TRIAL_RULE, NOT_ON_TRIAL_REASON))
    if trial is not None and not trial_call:
        found.append(TRIAL_REFUSALS["live_outbound"])
    if trial is not None and trial.blocker is not None:
        found.append(trial.blocker)

    # Before the money questions on purpose: "we do not know who you are" outranks "you
    # have run out of credit", and answering in the other order would tell an unverified
    # account to top up when topping up will not let them dial. A test call is not asked:
    # KYC opens only after payment.
    if not trial_call:
        blocked_on_kyc = await kyc_blocker(session, tenant_id=tenant_id)
        if blocked_on_kyc is not None:
            found.append(blocked_on_kyc)
    # The no-cold-calls pledge (D-692), beside KYC because together they replace the DLT
    # entity chain as "who may dial", and before the money for KYC's reason.
    unpledged = await outbound_pledge_blocker(session, tenant_id=tenant_id)
    if unpledged is not None:
        found.append(unpledged)

    # THE AGREEMENTS, after "who are you" and before the money for the same reason KYC is.
    # An account that has not accepted its Data Processing Addendum is one we have no
    # instrument to process its callers' personal data under, which outranks whether its
    # wallet is full. This gate is the one that reaches the paths the campaign gates
    # cannot: the D-21 "call this lead" button, the instant requested-callback webhook and
    # the WhatsApp escalation all pass through `check_dispatch` and never through
    # `launch_blockers`.
    unaccepted = await agreements_blocker(session, tenant_id=tenant_id)
    if unaccepted is not None:
        found.append(unaccepted)

    if await spend_capped(session, tenant_id=tenant_id):
        found.append(("spend_cap", SPEND_CAP_REASON))
    # A disputed payment (D-699) and an unpaid platform fee past its grace (D-707) pause
    # OUTBOUND only; `check_dispatch` asks `agent_inbound_only` before this function, so an
    # answering line is untouched. Paying the fee lifts it on the next dial: this reads the
    # payments ledger, not a flag.
    if await dispute_hold_active(session, tenant_id=tenant_id):
        found.append(("payment_dispute", DISPUTE_HOLD_REASON))
    if await platform_fee_paused(session, tenant_id=tenant_id):
        found.append(("platform_fee_overdue", PLATFORM_FEE_PAUSE_REASON))
    # Credits gate every account (D-707: one pricing model, prepaid credits), asked after
    # `agent_inbound_only` for the same reason, which keeps an inbound line answering at a
    # zero balance.
    if await credits_exhausted(session, tenant_id=tenant_id):
        found.append(("no_credits", NO_CREDITS_REASON))
    return found


async def person_level_refusal(
    session: AsyncSession, *, tenant_id: UUID, phone_e164: str
) -> DispatchDecision | None:
    """The gate's questions about the PERSON at this number, in the gate's order, or None
    when none refuses. `check_dispatch` asks them after the account and agent questions;
    a caller that books a dial for later (the swipe's call-back, D-869) asks them now,
    because no wait lifts them (`PERSON_LEVEL_REFUSALS`)."""
    # The India-only freeze, enforced at the destination. A non-+91 number is out of
    # scope for this product (LEGAL-OPS-PLAYBOOK §14/§18) and must never be dialled, on
    # any path — the campaign dispatch tick and the single-lead/callback paths all reach
    # here. Cheap (no query) and per-number, so it sits with the other per-destination
    # checks. `normalize_phone` deliberately stays country-agnostic — it also normalises
    # numbers for DNC/consent suppression, where a foreign number is a valid thing to
    # suppress — so the freeze is enforced HERE, at the dial decision, not in the shared
    # normaliser.
    if not phone_e164.startswith(INDIA_E164_PREFIX):
        return DispatchDecision(
            allowed=False,
            rule="destination_not_india",
            reason=DESTINATION_NOT_INDIA_REASON,
        )
    # The placeholder an erasure or a retention sweep writes over a number starts `+91`, so
    # the freeze above lets it through. Every table that holds a dialable number is
    # anonymised in place rather than deleted, which makes this the one check that holds
    # whichever of them a future path reads a destination from.
    if phone_e164.startswith(ANONYMIZED_PREFIX):
        return DispatchDecision(
            allowed=False,
            rule=DESTINATION_ERASED_RULE,
            reason=DESTINATION_ERASED_REASON,
        )

    # LIVE read, never cached: an opt-out captured mid-call must block the very next
    # dispatch. Covers both the tenant's own list and global entries (RLS lets a tenant
    # read global rows precisely so this query can see them).
    blocked = (
        await session.execute(
            text(
                "SELECT 1 FROM dnc_list WHERE phone_e164 = :phone "
                "AND (tenant_id = :tid OR tenant_id IS NULL) LIMIT 1"
            ),
            {"phone": phone_e164, "tid": tenant_id},
        )
    ).first()
    if blocked:
        return DispatchDecision(
            allowed=False,
            rule="dnc",
            reason="This number is on the do-not-call list.",
        )

    # Beside the DNC list because it is the same KIND of fact — this person, not this
    # account — and different in what it records: DNC is "stop calling me", this is
    # "never agreed to be called at all" (D-117).
    #
    # ABSENCE IS NOT A REFUSAL, and that asymmetry is the whole design. Most dialable
    # leads have no `consent_ledger` row: a number typed in by staff, a CSV import, a
    # caller who rang US. Treating silence as `declined` would refuse every one of them
    # and be met as an outage rather than a rule. So only an explicit latest `declined`
    # or `withdrawn` blocks, which is also the ledger's own doctrine — the current state
    # of a `(tenant, phone, purpose)` is the LATEST row for it, and a withdrawal is a new
    # row rather than an edit of the grant.
    #
    # `callback` rather than `marketing`: this gate governs whether we may TELEPHONE this
    # person, which is what a lead-ad opt-in question does or does not grant. The
    # `messaging` purpose has its own gate on the WhatsApp path and must not be conflated
    # — a person may accept a call and refuse a message, and both answers are theirs.
    consent = await latest_call_consent(session, tenant_id=tenant_id, phone_e164=phone_e164)
    # ⚠ **AND ON A SERVICE/TRANSACTIONAL ACCOUNT, ABSENCE *IS* A REFUSAL — D-624.** The
    # asymmetry above is not weakened; it is made per-account, because what stood behind it
    # was removed for some accounts and not others.
    #
    # The permissive default was right while the client's DLT Principal-Entity registration
    # was the backstop: the REGISTRATION separated a relationship call from a cold list, and
    # the ledger did not have to. An account sold on a SERVICE/TRANSACTIONAL footing has no
    # such registration, and its entire position is that it calls the client's own existing
    # consenting customers about those customers' own bookings — which is the classification
    # TRAI's promotional-versus-transactional line turns on. Leave the permissive default on
    # such an account and that position is an INTENTION: a client with a quiet month uploads
    # a prospect list, nothing refuses, and the first anyone knows is a complaint under a
    # rule that disconnects "all telecom resources of the sender" (TCCCPR Reg 25(6)).
    #
    # Checked HERE rather than beside the DLT block below, and the placement is the point: on
    # these accounts consent REPLACES the registration, so it must be asked in the same
    # breath as the rest of the person-level questions and not inside a DLT branch they may
    # never enter.
    if consent is None and await outbound_requires_consent(session, tenant_id=tenant_id):
        return DispatchDecision(
            allowed=False,
            rule=NO_CONSENT_RECORD_RULE,
            reason=(
                "This account only calls people who have agreed to be contacted, and there "
                "is no opt-in on file for this number. Capture consent — a form, a booking, "
                "a reply, an inbound call — before dialling."
            ),
        )
    if consent is not None:
        status, expires_at = str(consent[0]), consent[1]
        if status in DIAL_REFUSING_CONSENT_STATUSES:
            return DispatchDecision(
                allowed=False,
                rule="no_consent",
                reason=(
                    "This person has not agreed to be called. The lead was captured without "
                    "an opt-in, or the permission was withdrawn."
                ),
            )
        # RESPECT AN EXPLICIT EXPIRY, INVENT NONE. The messaging leg goes stale on a DERIVED
        # 365-day window (`consent.py`); this gate deliberately does not, because a default
        # validity window for VOICE consent is a counsel decision, not code's
        # (LEGAL-OPS-PLAYBOOK §10.7/§20, hard rule 11). What it does honour is an expiry the
        # record itself set: a `granted` row whose `expires_at` has already passed no longer
        # authorises a dial, mirroring `consent.py`'s own expiry check. An ABSENT `expires_at`
        # is unchanged behaviour — allowed — with the per-tick DND/DLT re-scrub as the
        # freshness control. PERSON-LEVEL: a lapsed permission is not undone by waiting, so
        # a batch dialler SETTLES such a contact rather than re-claiming it every thirty
        # minutes for ever — see `PERSON_LEVEL_REFUSALS`, which records why the opposite
        # classification this line used to assert was the same livelock a third time.
        if expires_at is not None and expires_at <= datetime.now(UTC):
            return DispatchDecision(
                allowed=False,
                rule="consent_expired",
                reason=(
                    "This person's permission to be called has expired. Capture a fresh "
                    "opt-in before dialling this number again."
                ),
            )
    return None


async def person_contact_pacing_refusal(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    phone_e164: str,
    trial_call: bool,
    own_number_attested: bool,
) -> DispatchDecision | None:
    """The account has rung this person `person_daily_call_cap` times in 24 hours (D-1046).

    Not part of `person_level_refusal`: a call-back booked for later asks that function at
    booking, and three calls today say nothing about tomorrow. A test call to the owner's own
    attested number is bounded by the trial's daily cap instead, so an owner rehearsing their
    agent is not stopped after three tries; a test call to any other number is counted.

    Before the count, whether a call with them is on now: two doors can find one person at the
    same time (a campaign and a call-back, two people pressing Call), and the second call
    reaches a busy line or interrupts the first."""
    if trial_call and own_number_attested:
        return None
    if await person_on_a_call(session, tenant_id=tenant_id, phone_e164=phone_e164):
        return DispatchDecision(
            allowed=False, rule=PERSON_ON_A_CALL_RULE, reason=PERSON_ON_A_CALL_REASON
        )
    cap = get_settings().person_daily_call_cap
    opens_at = await person_pacing_opens_at(
        session, tenant_id=tenant_id, phone_e164=phone_e164, cap=cap
    )
    if opens_at is None:
        return None
    return DispatchDecision(
        allowed=False,
        rule=PERSON_CONTACT_PACING_RULE,
        reason=pacing_reason(cap, opens_at),
        opens_at=opens_at,
    )


#: The dial refused because the agent's first words would not say a notice switched on.
DISCLOSURE_NOT_SAID_RULE: Final = "disclosure_not_said"


def _first_words_disclose(agent: Sequence[Any]) -> bool:
    """Do the first words this agent's dial would carry say each notice switched on (D-971)?

    Composed with `join_first_words`, the one composer every dial goes through: the opening
    line in its own words, else the stored sentence beside it. A guard on that composer rather
    than a second policy: it fails only if the composer drops a notice.

    The opening and the woven notice words are read as `compose_first_utterance` reads them
    (in their taught form, `said` from the compiled script), so the gate checks the greeting
    the engine speaks: without `said` it would compose a greeting that keeps the stored
    sentence where the spoken one drops it, and pass a line whose woven words were lost.

    A "both" agent opens the calls it places with its own placed-call opening (D-920), so
    that opening is checked too: the account's switch governs both directions (D-1021) and
    each opening says the notices in its own words."""
    ai_on, recording_on, recording_line, language, body, business_name = agent[4:10]
    business = str(business_name or "")
    posture = DisclosurePosture(
        ai_disclosure_line=str(agent[0]),
        ai_disclosure_enabled=bool(ai_on),
        recording_notice_line=str(recording_line or ""),
        recording_notice_enabled=bool(recording_on),
    )
    # The engine the agent was published on records its calls or not, whatever is selected
    # for new work now (D-1097): an engine switch leaves this agent where it is.
    engine_ref = agent[3]
    capabilities = (
        engine_capabilities(engine_for(str(engine_ref))) if engine_ref else engine_capabilities()
    )
    fields = notice_fields(posture, call_is_recorded=capabilities.records_audio)
    ai_notice = fields["ai_notice"]
    openings = [(opening_line_of(body), False)]
    if str(agent[2]) == "both" and outbound_opening_of(body):
        openings.append((outbound_opening_of(body), True))
    for opening, placed in openings:
        said = said_notices(body, business=business, placed=placed)
        first_words = join_first_words(
            fields["opening_line"],
            said_as_taught(opening, body=body, business=business),
            ai_notice=ai_notice,
            language=str(language),
            said=said,
        )
        if not first_words_disclose(
            first_words,
            ai_notice=ai_notice,
            recording_notice=fields["opening_line"].removeprefix(ai_notice).strip(),
            said=said,
        ):
            return False
    return True


async def _campaign_opening_body(
    session: AsyncSession, *, campaign_id: UUID, agent_id: UUID
) -> str | None:
    """The campaign's compiled script, whose opening its engine agent speaks (D-1003), or
    None for a campaign with no script of its own, which speaks its agent's."""
    from apps.api.agents.script_builder import campaign_collect_fields

    raw = (
        await session.execute(
            text("SELECT script FROM campaigns WHERE id = :cid"), {"cid": campaign_id}
        )
    ).scalar_one_or_none()
    if not raw:
        return None
    collect = await campaign_collect_fields(session, campaign_id)
    return compile_call_script(CallScript.model_validate(raw), collect=collect)


async def check_dispatch(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    agent_id: UUID,
    phone_e164: str,
    trial_call: bool = False,
    own_number_attested: bool = False,
    halt_read_by_caller: bool = False,
    places_call: bool = True,
    through_line: bool = False,
    campaign_id: UUID | None = None,
    number_id: UUID | None = None,
    line: LineDial | None = None,
    unassigned: bool = False,
    through_test_copy: bool = False,
) -> DispatchDecision:
    """Returns a decision rather than raising, so callers can render *why* a button is
    disabled — SURFACES §2b asks for blocked features to be visibly explained instead
    of silently missing.

    Voice and WhatsApp callers ask the same checks but one: the calling-number declaration
    (7b) governs calls, so a WhatsApp send passes `places_call=False`. The default is the
    stricter one, so a caller that forgets the flag gets more checks, not fewer. The
    messaging leg's own consent gate (`resolve_escalation_destination`'s opt-in) runs at its
    call site, beside this one.

    `trial_call` marks a TEST CALL to the owner's phone (D-697, `agents/trial_calls.py`). A
    trial account is refused every other outbound call; a test call is placed by a trial
    account, or after the first payment by a paid one from its own number (D-859). It may
    come from any READY agent, live or published and not taking calls, including one that
    only answers calls (D-853). A test call is not asked for KYC (it
    unlocks only after payment);
    it is still asked the halt, the drain, the account, the
    agent and its truthful answers (hard rule 5), the pledge, the agreements, the spend cap,
    the India-only destination, the do-not-call list and consent, and calling hours unless
    the owner attested the number as their own (`own_number_attested`, founder 23 Oct
    2026).

    `through_line` is a test call rung through an inbound line's own engine agent (Phase 3b,
    `inbound/publish.line_test_dial`), not the agent's: the agent is only the line's voice and
    need not be ready or published itself, because the engine agent dialled is the line's,
    published and read back before the dial or not dialled at all. Only with `trial_call`;
    every other check is asked as for any test call. A campaign's test call passes it too.

    `campaign_id` is a call rung through that campaign's own engine agent (D-1003): the
    first words checked are the campaign's own opening (`_campaign_opening_body`), and the
    truthful-answer verdict read is that engine agent's (`truthful_answer_drift_blocker`).

    `number_id` is the number the dial will present when the caller chose one (a campaign's
    calling number), so the declaration is asked of that number rather than of the agent's.

    `line` and `unassigned` are what `agents/dial_through.dial_through` found for a
    direct call (D-1019). `line` is a live inbound line the call is placed through: the line's
    engine agent may place calls (D2), so an agent that only answers is not refused, the
    truthful-answer verdict read is that engine agent's, and the declaration is asked of the
    number that dial presents. `unassigned` is a direct call with nothing to ring through:
    refused `NO_ASSIGNMENT_RULE`, after the checks on the platform, the account and the
    agent's own state, so the more serious refusal is the one read.

    `through_test_copy` is a test call rung through the agent's developer-workspace test
    copy (D-1019): a ready agent holding no engine agent of its own is not refused as not
    ready, because the engine agent dialled is the copy, published before the dial.

    The big red switch is read FRESH, past the process memo and the Redis copy, unless
    `halt_read_by_caller`: a click-to-dial is one read per click, and a halt set in another
    process must stop the very next one rather than up to `loadshed`'s memo later, because
    a dial placed after `dial_recall`'s one scan is never recalled. Only the dispatch ticks,
    which read the switch fresh themselves just before calling here once per contact, pass
    True."""
    platform = await get_platform_status(force_refresh=not halt_read_by_caller)
    if platform.outbound_halted:
        return DispatchDecision(
            allowed=False,
            rule=BIG_RED_SWITCH_RULE,
            reason=BIG_RED_SWITCH_REASON,
        )
    # THE DRAIN, SECOND — after the halt and before everything else (D-544). Second
    # because a halt is the more serious fact and an operator reading one refusal should
    # read that one; before everything else for the reason the halt is first, which is
    # that both are TRUE OF EVERY DIAL ON THE PLATFORM and cost one already-cached read.
    # Checking them after the per-tenant work would spend a dozen queries to reach an
    # answer that did not depend on any of them.
    #
    # `accepting_new_work` and not `mode == "maintenance"`: the whole point of the two
    # states is that DRAINING refuses new work while the load-shed mode is still `normal`
    # and the portal is still open. Reading the mode here would let the platform keep
    # dialling for the entire drain, which is the one thing a drain cannot survive — every
    # new call restarts the clock it is waiting on.
    if not platform.accepting_new_work:
        return DispatchDecision(
            allowed=False,
            rule=MAINTENANCE_DRAIN_RULE,
            reason=MAINTENANCE_DRAIN_REASON,
        )

    # Before the agent, the paperwork and the money: an account we have STOPPED does not
    # get to be told its agent is unpublished. Costs one primary-key read on a row this
    # session is already scoped to.
    stopped = await account_stopped_blocker(session, tenant_id=tenant_id)
    if stopped is not None:
        rule, reason = stopped
        return DispatchDecision(allowed=False, rule=rule, reason=reason)

    agent = (
        await session.execute(
            text(
                # `ai_disclosure_line`, not the legacy bundle (D-163). The gate asks
                # whether this agent HAS an AI disclosure on file, which is still
                # mandatory; whether it is volunteered at the top of the call is the
                # account's switch (D-1021), which decides what the first words must say
                # (`_first_words_disclose`) and is not itself a dial blocker.
                "SELECT a.ai_disclosure_line, a.status, a.direction, a.engine_agent_ref, "
                f"{AI_NOTICE_SQL}, {RECORDING_NOTICE_SQL}, a.recording_notice_line, "
                "a.language_primary, (SELECT pv.body FROM prompt_versions pv "
                "WHERE pv.id = COALESCE(a.live_prompt_id, a.system_prompt_id)), "
                # The business name the spoken opening is written with (`said_as_taught`).
                "o.name "
                "FROM agents a LEFT JOIN organizations o ON o.id = a.tenant_id "
                "WHERE a.id = :aid AND a.tenant_id = :tid AND a.deleted_at IS NULL"
            ),
            {"aid": agent_id, "tid": tenant_id},
        )
    ).first()
    if agent is None:
        # A SENTENCE, like every other refusal in this gate. `reason` is not an internal
        # label: the CRM dial routes hand it straight to the browser as `blocked_reason`
        # and the client reads it under a greyed-out button, so "Agent not found." left
        # them with our word for a row and nothing to do about it. It says the same thing
        # for a deleted agent and for one belonging to another account — deliberately, so
        # this stays a refusal and not a way to ask whether an id exists.
        return DispatchDecision(
            allowed=False,
            rule="agent_missing",
            reason=(
                "That agent is no longer on this account, so it cannot place calls. "
                "Pick a different agent."
            ),
        )
    disclosure, status, direction, engine_ref = agent[:4]
    if not disclosure or not str(disclosure).strip():
        # Belt and braces: the column is NOT NULL with a length CHECK, so reaching this
        # means something bypassed the schema. Refuse loudly rather than dial.
        return DispatchDecision(
            allowed=False,
            rule="disclosure_missing",
            reason="This agent has no AI disclosure line and may not place calls.",
        )
    spoken: Sequence[Any] = agent
    if campaign_id is not None:
        body = await _campaign_opening_body(session, campaign_id=campaign_id, agent_id=agent_id)
        if body is not None:
            spoken = (*agent[:8], body, *agent[9:])
    if not _first_words_disclose(spoken):
        return DispatchDecision(
            allowed=False,
            rule=DISCLOSURE_NOT_SAID_RULE,
            reason=(
                "This agent's first words do not say the notices switched on, so it may not "
                "place calls. Put its script live again; if this stays, contact support."
            ),
        )
    line_test = trial_call and through_line and str(status) != "archived"
    refusal = (
        None if line_test else dial_refusal_for_agent_status(str(status), trial_call=trial_call)
    )
    dialled_ref = line.ref if line is not None else engine_ref
    if (
        refusal is None
        and trial_call
        and not dialled_ref
        and not line_test
        and not through_test_copy
    ):
        # Ready means published: a test call is placed by the engine agent it rings, and a
        # `paused` agent that was never published has none.
        refusal = (AGENT_NOT_READY_RULE, AGENT_NOT_READY_REASON)
    if refusal is not None:
        rule, reason = refusal
        return DispatchDecision(allowed=False, rule=rule, reason=reason)
    if unassigned:
        return DispatchDecision(allowed=False, rule=NO_ASSIGNMENT_RULE, reason=NO_ASSIGNMENT_REASON)
    # A test call may come from an agent that only answers calls (D-853): the owner hears
    # its greeting as the first words. A call placed through a live line is placed by the
    # line's engine agent, which may place calls (D-1019 D2). Every other dial refuses it.
    if direction == "inbound" and not trial_call and line is None:
        return DispatchDecision(
            allowed=False,
            rule="agent_inbound_only",
            reason="This agent only answers calls; it cannot place them.",
        )

    # THE LAST AGENT-SHAPED CHECK, and the only one in this gate that comes from a
    # measurement of the voice platform rather than from a row (D-562). Here because it is
    # about THIS AGENT and costs one indexed read, and after the cheap column checks above
    # for the reason they are ordered as they are; before the account's paperwork and money
    # because "your agent has stopped telling callers it is an AI" outranks "your wallet is
    # empty" — an operator who tops up must not then discover the real refusal.
    truthful = await truthful_answer_drift_blocker(
        session,
        tenant_id=tenant_id,
        agent_id=agent_id,
        campaign_id=campaign_id,
        every_holder=through_line and campaign_id is None,
        inbound_line_id=line.line_id if line is not None else None,
    )
    if truthful is not None:
        rule, reason = truthful
        return DispatchDecision(allowed=False, rule=rule, reason=reason)

    # The account's paperwork and money, in the order `account_dial_blockers` asks them.
    # After the agent checks, so a test call still meets hard rule 5.
    account_refusals = await account_dial_blockers(
        session, tenant_id=tenant_id, trial_call=trial_call
    )
    if account_refusals:
        rule, reason = account_refusals[0]
        return DispatchDecision(allowed=False, rule=rule, reason=reason)

    # A FREE TRIAL'S CALLS AT ONCE (F7). Its agents live in our developer workspace, whose
    # vendor-side cap cannot be split per client, so the cap is counted here; a paying
    # client's is held by its own workspace (`tenancy/call_lines`). Only a trial account
    # places a test call, so only a test call asks.
    if trial_call:
        from apps.api.tenancy.call_lines import call_lines_blocker

        busy = await call_lines_blocker(session, tenant_id=tenant_id)
        if busy is not None:
            rule, reason = busy
            return DispatchDecision(allowed=False, rule=rule, reason=reason)

    # A test call the owner places to a number they have attested as their own is not a
    # commercial communication to a subscriber, which is what the 21:00-09:00 band forbids;
    # without the attestation the trial could ring anyone at night, so it keeps the window.
    # The same exemption is carried to the engine as `CallContext.rings_at_any_hour` (D-872).
    if not (trial_call and own_number_attested) and not within_calling_hours():
        return DispatchDecision(
            allowed=False,
            rule=CALLING_HOURS_RULE,
            reason=CALLING_HOURS_REASON,
        )

    person = await person_level_refusal(session, tenant_id=tenant_id, phone_e164=phone_e164)
    if person is not None:
        return person

    # After the permanent facts about the person, so a number on the do-not-call list reads
    # as that rather than as "called too often". How often a phone RINGS, so a message is not
    # asked: the missed-call message goes out after a campaign's last try, which with the
    # standard three tries is the call that reaches the cap.
    pacing = (
        await person_contact_pacing_refusal(
            session,
            tenant_id=tenant_id,
            phone_e164=phone_e164,
            trial_call=trial_call,
            own_number_attested=own_number_attested,
        )
        if places_call
        else None
    )
    if pacing is not None:
        return pacing

    # THE DLT LAYER IS INACTIVE UNDER D-692. This branch used to refuse on Calevate's TM
    # registration and the client's PE-TM chain (`registration.outbound_entity_blockers`)
    # and on the agent's DLT-registered header (`agents.service.agent_outbound_number_blocker`).
    # The founder decided on 8 Oct 2026 that clients do not register on DLT and Calevate
    # does not register as a telemarketer; KYC and the no-cold-calls pledge, asked above,
    # replace both. `docs/ROADMAP.md` D-692 names the counsel questions that stay open.

    # THE DECLARED CALLING NUMBERS (D-941), last because it is the most specific refusal and
    # an account-level one: a client should read "do not call this person" first, and a
    # campaign contact refused here stays pending rather than settled (it is transient).
    if places_call:
        campaign_ref = (
            None
            if campaign_id is None or trial_call
            else (
                await session.execute(
                    text("SELECT engine_agent_ref FROM campaigns WHERE id = :cid"),
                    {"cid": campaign_id},
                )
            ).scalar_one_or_none()
        )
        undeclared = await a2p_dial_blocker(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            trial_call=trial_call,
            own_number_attested=own_number_attested,
            number_id=number_id,
            campaign_ref=str(campaign_ref) if campaign_ref else None,
            line=line,
        )
        if undeclared is not None:
            rule, reason = undeclared
            return DispatchDecision(allowed=False, rule=rule, reason=reason)

    return DispatchDecision(allowed=True)


async def assert_dispatch_allowed(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID, phone_e164: str
) -> None:
    """The raising form, for code paths that have no UI to explain a refusal."""
    decision = await check_dispatch(
        session, tenant_id=tenant_id, agent_id=agent_id, phone_e164=phone_e164
    )
    if decision.allowed:
        return
    record_compliance_block(rule=decision.rule or "unknown")
    # Log the RULE and the tenant, never the number (hard rule 6).
    log.info("dispatch_blocked", extra={"rule": decision.rule, "tenant_id": str(tenant_id)})
    raise ProblemError.business_rule(
        f"dispatch_blocked_{decision.rule}",
        decision.reason or "This call cannot be placed.",
        remediation="Resolve the blocking condition and try again.",
    )


async def add_to_dnc(
    session: AsyncSession, *, tenant_id: UUID, phone_e164: str, source: str
) -> None:
    """Tenant-scope only. A global entry is not a tenant-reachable write (see the
    dnc_list migration) — the RLS WITH CHECK enforces that, not this function.

    **A SUPPRESSION'S SOURCE ONLY EVER GETS STRONGER (D-189).** This used to be
    `ON CONFLICT DO NOTHING`, which is right for the row and wrong for the `source`
    column, and the gap was reachable by an ordinary sequence: a client pastes a number
    into their do-not-call page (`manual`), that same person later calls and says "stop
    calling me", and `record_call_optout` finds the row already there and changes
    nothing. The entry keeps `source = 'manual'`, `dnc.is_removable` therefore returns
    True, the screen offers a delete button, and `remove_entry` honours it — so the
    caller's opt-out is deleted by the account it was made against and the number goes
    back in the dial pool. That is hard rule 5's "can never be removed" failing on the
    most ordinary path there is, and TCCCPR's ninety-day bar on re-soliciting an
    opted-out subscriber with it (see `compliance/optout.py` for the sourcing).

    So the conflict UPGRADES: an existing row whose source is client-deletable is
    rewritten to the incoming non-deletable one, and nothing else is ever rewritten.
    The predicate is stated in both directions on purpose — the update fires only when
    the OLD source is removable AND the NEW one is not — so the write is monotone: a
    `manual` add can never weaken a `call_optout` row, and two opt-outs on one number
    are still a no-op.

    `added_at` is deliberately left alone. It is when this number stopped being
    dialable, the suppression has been continuous since, and moving it forward would
    misdate a fact the client may have to show a TSP.

    REJECTED: doing the upgrade in `record_call_optout` as a follow-up UPDATE. It is the
    same write, split in two, with a window between them in which the row says something
    neither caller believes — and `add_to_dnc` is the one statement every dial-gate
    reader is documented against.
    """
    inserted = (
        await session.execute(
            text(
                "INSERT INTO dnc_list (id, tenant_id, phone_e164, scope, source, added_at, "
                "created_at) VALUES (gen_random_uuid(), :tid, :phone, 'tenant', :source, now(), "
                "now()) ON CONFLICT (tenant_id, phone_e164) DO UPDATE "
                "SET source = EXCLUDED.source "
                "WHERE dnc_list.source = ANY(:removable) AND EXCLUDED.source <> ALL(:removable) "
                # `xmax = 0` only on a row this statement inserted, not on one it upgraded.
                "RETURNING (xmax = 0)"
            ),
            {
                "tid": tenant_id,
                "phone": phone_e164,
                "source": source,
                "removable": list(DNC_REMOVABLE_SOURCES),
            },
        )
    ).scalar()
    if inserted:
        # D-1049: the client's CRM hears of a new suppression. Imported here: `integrations`
        # reaches this module at import time.
        from apps.api.integrations.events import emit_dnc_added

        await emit_dnc_added(session, tenant_id=tenant_id, phones=[phone_e164], source=source)
    # D-428(b): pull back any dial the vendor is already holding for this number, in this
    # transaction so the recall shares the suppression's fate.
    #
    # UNCONDITIONALLY, unlike the bulk writers, and that is a correctness choice rather
    # than a shortcut. They enqueue only for numbers that were newly inserted because a
    # re-import of an unchanged list would otherwise enqueue the whole list. Here there is
    # no list: the common caller is `record_call_optout`, where somebody is ON a call
    # saying stop, and "the row already existed" does not mean no dial is queued — the
    # earlier recall may have been capped, or a campaign may have queued another dial
    # since. Skipping the case where the suppression is not new would skip exactly the
    # case where a second dial had time to appear.
    await enqueue_dnc_recall(session, tenant_id=tenant_id, phones=[phone_e164])
    # D-691: and onto the client's own voice platform workspace list, where it has one.
    await queue_engine_dnc_push(session, tenant_id=tenant_id, phones=[phone_e164])
    # D-514's SECOND door, which this writer never had. The gate at fire time is the
    # enforcement and it covers this number already (`dnc` is in `PERSON_LEVEL_REFUSALS`,
    # read uncached per number, so the promise settles `refused` on the very next tick).
    # What was missing is the HONESTY half D-514 built for the console's bulk paste and
    # for nothing else: until this line, a caller who said "stop calling me" mid-call had
    # their number suppressed and their client's Call-backs screen went on naming a time
    # we were going to ring them at. The path where the PERSON THEMSELVES asked was the
    # one path still advertising the promise.
    #
    # Same transaction as the suppression, `dnc.add_numbers`' reason: a suppression that
    # rolls back must not leave a call-back cancelled for something that never happened.
    # A `dialing` row is deliberately left alone by `cancel_for_phones` — that dial may be
    # ringing as we write.
    cancelled = await cancel_for_phones(
        session, phones=[phone_e164], reason=CALLBACK_SUPPRESSED_REASON
    )
    if cancelled:
        # Ids and counts (hard rule 6).
        log.info(
            "dnc_cancelled_callbacks",
            extra={"tenant_id": str(tenant_id), "cancelled": cancelled},
        )


__all__ = [
    "ACCOUNT_CLOSED_REASON",
    "ACCOUNT_SUSPENDED_REASON",
    "BIG_RED_SWITCH_REASON",
    "BIG_RED_SWITCH_RULE",
    "CALLING_HOURS_REASON",
    "CALLING_HOURS_RULE",
    "DEFAULT_WINDOW",
    "DESTINATION_NOT_INDIA_REASON",
    "DIAL_REFUSING_CONSENT_STATUSES",
    "INDIA_E164_PREFIX",
    "MAINTENANCE_DRAIN_REASON",
    "MAINTENANCE_DRAIN_RULE",
    "NO_ASSIGNMENT_REASON",
    "NO_ASSIGNMENT_RULE",
    "NO_CREDITS_REASON",
    "PERSON_CONTACT_PACING_RULE",
    "PERSON_LEVEL_REFUSALS",
    "PERSON_ON_A_CALL_REASON",
    "PERSON_ON_A_CALL_RULE",
    "SELF_SERVE_TIERS",
    "SPEND_CAP_REASON",
    "TRUTHFUL_ANSWER_DRIFT_REASON",
    "TRUTHFUL_ANSWER_DRIFT_RULE",
    "DispatchDecision",
    "account_dial_blockers",
    "account_stopped_blocker",
    "add_to_dnc",
    "assert_dispatch_allowed",
    "check_dispatch",
    "credits_exhausted",
    "ist_now",
    "kyc_blocker",
    "kyc_rule",
    "latest_call_consent",
    "outbound_pledge_blocker",
    "outbound_requires_consent",
    "person_contact_pacing_refusal",
    "spend_capped",
    "truthful_answer_drift_blocker",
    "within_calling_hours",
]
