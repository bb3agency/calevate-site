"""Campaign lifecycle: draft → launch gate → dispatch → retries (FLOWS §5).

The two design centers:

**The launch gate returns NAMED blockers, not a boolean.** SURFACES §2b requires the
launch button to be "disabled with reasons listed until green", and SEC-COMP §3 names
the reasons: template approved, number series matches classification (140⇔promotional,
160/standard⇔service-transactional), contacts DNC-scrubbed, calling window sane. A
boolean gate produces a support ticket; a named gate produces a to-do list.

**Launch scrubs; dispatch re-checks.** The DNC scrub at launch marks known-blocked
contacts `dnc_blocked` so the client sees the real dialable count before committing.
But a number can join the list BETWEEN launch and dial (an opt-out from another call,
hard rule 5's propagation requirement), so the dispatcher runs the full compliance
gate again per contact at dial time. The scrub is UX; the per-dial check is the law.

**That scrub is the TENANT list, and §3 certifies two.** The national customer
preference register is not ours to read — an access provider's DLT platform scrubs a
list we submit and returns a reference, a count and a verdict valid to the end of the
day (`apps/api/compliance/preference_scrub.py` carries the sources). So the national
half is a recorded RUN rather than a query, `national_dnd_scrub_missing` /
`national_dnd_scrub_expired` refuse a promotional campaign without a current one, and
`dnc_scrubbed_at` finally records when our own scrub happened. Before this
pair, "scrubbed against both lists" and "scrubbed against one" were indistinguishable
from every screen.

**And the paperwork is re-read every tick, not only at launch.** `launch_blockers` is a
photograph of §3 taken when the button was clicked; a campaign then runs for days, over
which a registrar can reject the voice template, a TSP can pull the number's header, a
client's Principal Entity registration can be suspended, and Calevate's own telemarketer
registration can lapse. `dispatch_blockers` asks that subset again, under the SAME rule
names, once per campaign per dispatch tick — see its docstring for why `check_dispatch`
structurally cannot.

State transitions are CAS (BACKEND-PATTERNS §5) and go through
`db.transition.transition_status`, which turns `rowcount == 0` into the three answers it
actually stands for: the campaign already holds the requested status (success — the
second click is the same request), it moved to a DIFFERENT status (409
INVALID_STATUS_TRANSITION, naming what was found), or no visible campaign has that id
(404). Never silently retried, and never a read-then-write.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from functools import wraps
from typing import Any, Final, cast
from uuid import UUID

from calevate_shared.calling_window import IST
from calevate_shared.engine_scope import scope_of
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents import caller_help
from apps.api.agents.lifecycle import assert_assignable, hold_agent_for_campaign_start
from apps.api.agents.service import (
    NEEDS_A_NUMBER_RULES,
    NUMBER_INBOUND_ONLY_REASON,
    NUMBER_INBOUND_ONLY_RULE,
    NUMBER_MISSING_REASON,
    NUMBER_MISSING_RULE,
    NUMBER_NOT_ON_CARRIER_REASON,
    NUMBER_NOT_ON_CARRIER_RULE,
    caller_lines,
    engine_agent_allowance_blocker,
    number_stayed_behind,
    outbound_number_provider,
)
from apps.api.agents.where_it_works import engine_of_holder
from apps.api.agents.workspace_slots import SlotHolder
from apps.api.billing.dispute_hold import DISPUTE_HOLD_REASON, dispute_hold_active
from apps.api.billing.plans import NOW_SQL, plan_in_effect_sql
from apps.api.billing.platform_fee import (
    PLATFORM_FEE_PAUSE_REASON,
    PLATFORM_FEE_RULE,
    platform_fee_paused,
)
from apps.api.campaigns import engine_agent as campaign_engine_agent
from apps.api.campaigns.business_window import day_open, effective_hours_sql, validated_days
from apps.api.campaigns.models import (
    CAMPAIGN_STATUSES,
    CONSENT_SOURCES,
    REFUSED_CONSENT_SOURCES,
    TEMPLATE_STATUSES,
)
from apps.api.campaigns.notes import starting_fields
from apps.api.compliance import service as compliance_clock
from apps.api.compliance.autodialer import (
    A2P_DECLARATION_NOT_YET_EFFECTIVE_RULE,
    a2p_declaration_blocker,
    a2p_dial_blocker,
    enforcement_active,
)
from apps.api.compliance.models import PE_REGISTRATION_STATUSES, TM_LINK_STATUSES
from apps.api.compliance.pacing import recently_called_waiting
from apps.api.compliance.preference_scrub import national_dnd_blocker, read_current_scrub
from apps.api.compliance.promo_checks import script_promotional_blocker
from apps.api.compliance.registration import refuse_promotional_without_registration
from apps.api.compliance.service import (
    BIG_RED_SWITCH_REASON,
    BIG_RED_SWITCH_RULE,
    DEFAULT_WINDOW,
    INDIA_E164_PREFIX,
    NO_CREDITS_REASON,
    SPEND_CAP_REASON,
    account_dial_blockers,
    account_stopped_blocker,
    credits_exhausted,
    dial_refusal_for_agent_status,
    kyc_blocker,
    outbound_pledge_blocker,
    spend_capped,
    truthful_answer_drift_blocker,
    within_calling_hours,
)
from apps.api.compliance.trial_access import trial_blocker
from apps.api.core.errors import InvalidStatusTransitionError, ProblemError
from apps.api.core.loadshed import get_platform_status
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.like import contains_pattern
from apps.api.db.ownership import assert_visible
from apps.api.db.result import rowcount_of
from apps.api.db.session import session_tenant, tenant_session
from apps.api.db.transition import transition_status
from apps.api.engine import on_engine
from apps.api.engine.dial_lines import outbound_line_pool
from apps.api.ingest.lead_policy import business_holidays, load_plan
from apps.api.ingest.service import normalize_phone
from apps.api.integrations import events as integration_events
from apps.api.legal.service import agreements_blocker
from apps.api.tenancy.call_lines import read_call_lines
from apps.api.tenancy.engine_workspace import engine_has_workspaces, resolve_workspace

log = get_logger(__name__)

# No gate matches a number's series to a campaign's classification (D-692, no client DLT;
# the series map and the ordinary-number sender attestation it implied were removed by
# D-775). A campaign dials from the number bound to its agent, whatever its series.

# WHICH CLASSIFICATIONS A BULK CAMPAIGN MAY CARRY — `transactional` is deliberately absent.
#
# A campaign is a list dialled over hours or days. A transactional voice call is defined by a
# clock that starts on one recipient's own action: amended TCCCPR Regulation 2(bt), "in
# response to Customer initiated transaction within thirty minutes of the transaction", and
# non-promotional with it. No campaign can hold that property, because the thirty minutes
# belong to each contact separately and the scheduler knows nothing about them — so a
# `transactional` campaign is a claim that is false by construction, not one that happens to
# be false. (REPORTED — research-agent reading of the Second Amendment Regulations 2025,
# founder-relayed; `docs/evidence/number-series-inbound-vs-outbound-2026-09-13.md` §3.1, which
# also states the rule this constant implements: nothing in our vocabulary or our gate should
# let "transactional" and "service" be used interchangeably. `trai.gov.in` is egress-blocked
# from this container, so nobody here has opened the gazette text.)
#
# WHAT THIS DOES NOT DO, stated because the opposite is the tempting claim: it closes no
# escape that `service` does not equally offer. Every gate in this module treats the two
# identically, including their absence from
# `preference_scrub.PREFERENCE_SCRUBBED_CLASSIFICATIONS`.
# Since D-692 nothing in the gate stops a promotional list being filed as `service`: the
# DLT template that used to (`dlt_template_mismatch`) cannot exist without a client DLT
# registration. The client's no-cold-calls pledge (`compliance/outbound_pledge.py`) is
# the undertaking that covers it.
#
# The genuinely time-boxed call is not lost with it. `ingest/service.py` dials within seconds
# of a customer's own form submission and `callbacks/service.py` dials a callback that caller
# asked for mid-call; neither carries a classification, so neither is widened by this refusal
# and neither claims the lighter obligations a classification would.
DIALABLE_CAMPAIGN_CLASSIFICATIONS: frozenset[str] = frozenset({"promotional", "service"})

TRANSACTIONAL_CAMPAIGN_REASON = (
    "A campaign cannot be transactional. A transactional call is one placed within thirty "
    "minutes of a transaction the customer themselves started, which a list dialled over "
    "hours or days cannot be. File this as a service campaign if it is a non-promotional "
    "message to your own customers — a reminder, a confirmation, a follow-up — or as "
    "promotional if it offers, markets or sells anything. A call that really is within thirty "
    "minutes of a customer's own action is placed by the instant-callback path, which is "
    "triggered by that customer, not by a campaign."
)
#: The wording per refused classification. A classification with no entry still refuses —
#: the verdict is the membership test above, so a fourth classification added to
#: `campaigns.models.CAMPAIGN_CLASSIFICATIONS` is refused until somebody decides it belongs,
#: which is the safe direction for a gate that governs who may be telephoned.
CLASSIFICATION_REFUSALS: dict[str, str] = {"transactional": TRANSACTIONAL_CAMPAIGN_REASON}

#: `spread`: each retry rings at a different time of day than the try that went unanswered
#: (`campaigns/call_timing.spread_retry_at`). On for every campaign made from now; a stored
#: policy without the key keeps the plain gaps it was made with (`retry_spread_on`).
DEFAULT_RETRY_POLICY: dict[str, Any] = {
    "max_attempts": 3,
    "backoff_minutes": [30, 120],
    "spread": True,
}
#: Every gap a client may ever be offered between tries, in minutes, up to the code ceiling
#: (`CAMPAIGN_RETRY_GAP_CEILING_MINUTES`, a week). A fixed menu rather than a free number: a
#: gap under fifteen minutes rings somebody back before they can reach the phone they just
#: missed. Which of them are offered is the console's `campaign_retry_gap_max_minutes`
#: (`retry_gap_choices`).
RETRY_GAP_MENU: Final[tuple[int, ...]] = (15, 30, 60, 120, 240, 1440, 2880, 4320, 10_080)


def max_retry_attempts() -> int:
    """How many times a campaign may try one person: the console's
    `campaign_max_retry_attempts` (5 by default, D-773)."""
    return get_settings().campaign_max_retry_attempts


def retry_gap_choices() -> tuple[int, ...]:
    """The gaps offered now: the menu up to the console's `campaign_retry_gap_max_minutes`
    (a day by default). Never empty: the menu's first gap is the setting's floor."""
    longest = get_settings().campaign_retry_gap_max_minutes
    return tuple(gap for gap in RETRY_GAP_MENU if gap <= longest)


def max_concurrency() -> int:
    """The most calls at once a campaign may ask for: the console's
    `campaign_max_concurrency` (10 by default)."""
    return get_settings().campaign_max_concurrency


def validated_concurrency(concurrency: int) -> int:
    """`concurrency` if the console allows it, else a 422 naming the limit."""
    limit = max_concurrency()
    if not 1 <= concurrency <= limit:
        raise ProblemError(
            kind="validation",
            code="campaign_concurrency_invalid",
            title="Choose how many calls at once",
            detail=f"Choose between 1 and {limit} calls at once.",
        )
    return concurrency


def validated_retry_policy(
    max_attempts: int, gaps: list[int], spread: bool | None = None
) -> dict[str, Any]:
    """The stored retry policy, or a 422 naming what is wrong with it.

    `gaps` holds one entry per retry, so its length is `max_attempts - 1`; the dispatcher's
    `_record_failure` reads gap N after the Nth unanswered attempt. `spread` None leaves the
    key out, so an edit keeps the campaign's stored choice (`controls.update_draft`).
    """
    attempts_max = max_retry_attempts()
    if not 1 <= max_attempts <= attempts_max:
        raise ProblemError(
            kind="validation",
            code="campaign_retry_attempts_invalid",
            title="Choose how many tries",
            detail=f"Choose between 1 and {attempts_max} tries per person.",
        )
    choices = retry_gap_choices()
    if len(gaps) != max_attempts - 1 or any(gap not in choices for gap in gaps):
        raise ProblemError(
            kind="validation",
            code="campaign_retry_gaps_invalid",
            title="Choose the gap between tries",
            detail=(
                "Give one gap for each retry, each one of "
                f"{', '.join(str(gap) for gap in choices)} minutes."
            ),
        )
    policy: dict[str, Any] = {"max_attempts": max_attempts, "backoff_minutes": list(gaps)}
    if spread is not None:
        policy["spread"] = spread
    return policy


def retry_spread_on(stored: object) -> bool:
    """Does this stored policy move retries to another time of day? Only when it says so: a
    policy stored before the switch existed dials with the plain gaps it was made with."""
    return isinstance(stored, dict) and stored.get("spread") is True


def retry_policy_view(stored: object) -> dict[str, Any]:
    """The policy a campaign dials under, read the way the dispatcher reads it."""
    policy = stored if isinstance(stored, dict) else {}
    attempts = int(policy.get("max_attempts", DEFAULT_RETRY_POLICY["max_attempts"]))
    gaps = policy.get("backoff_minutes") or DEFAULT_RETRY_POLICY["backoff_minutes"]
    return {
        "max_attempts": attempts,
        "gaps_minutes": [int(gaps[min(i, len(gaps) - 1)]) for i in range(attempts - 1)],
        "spread": retry_spread_on(stored),
    }


# The client-facing wording of the two provenance refusals and the two DLT-entity ones,
# kept beside each other so the same condition is never explained two different ways.
NO_PROVENANCE_REASON = (
    "Record where this list's consent came from and when it was collected. A list we "
    "cannot trace to a consent cannot be dialled."
)
PURCHASED_LIST_REASON = (
    "This list is recorded as purchased. Calevate does not dial bought or rented "
    "contact lists, because there is no record of the customers having agreed to be called."
)
#: The campaign's number is still in Calevate's account, so its agent cannot call from it.
NUMBER_NOT_MOVED_RULE = "number_not_in_agent_account"
NUMBER_NOT_MOVED_REASON = (
    "This number is still being moved into your account, so your agent can't call from it "
    "yet. Calevate moves it; nothing to do on your side."
)

#: A start whose campaign has no engine agent published for its calls: the platform refused
#: it, maintenance, a read-back that did not hold, our own account's plan being full. Those
#: are ours to fix. The client workspace's allowance keeps the gate's own rule
#: (`engine_agent_allowance_full`), so the owner reads the launch gate's words and knows that
#: fix is theirs. Also the rule `scheduling.claim_slot_at_start` records a refused start under.
START_NOT_READY_RULE: Final = "campaign_not_ready_to_call"
START_NOT_READY_REASON: Final = "Couldn't get ready to call. Press Start again."


@dataclass(frozen=True, slots=True)
class LaunchBlocker:
    rule: str
    reason: str
    #: For `engine_agent_allowance_full` only: what holds each calling setup, so the
    #: checklist can link to what frees one (`agents/workspace_slots`).
    holders: tuple[SlotHolder, ...] = ()


@dataclass(frozen=True, slots=True)
class _CampaignFacts:
    """One read of everything both gates ask about — the campaign, its number and its
    agent. Shared so `launch_blockers` and `dispatch_blockers` cannot drift into asking
    the same question two different ways."""

    status: str
    classification: str
    number_id: UUID | None
    #: The carrier the number is held on and the legs it was bought for: a campaign that
    #: dials on our carrier must present a number that carrier holds for outgoing calls.
    number_provider: str | None
    number_direction: str | None
    agent_id: UUID
    agent_status: str | None
    disclosure: str | None
    agent_direction: str | None
    agent_deleted: bool
    consent_source: str | None
    #: WHEN the list's consent was collected. Written and validated by
    #: `_validated_provenance` since the provenance gate shipped, and read by NOTHING
    #: until `_consent_age_blocker` below — the column existed, the date was true, and a
    #: list collected in 2019 launched today with a green gate.
    consent_collected_at: datetime | None
    #: The number's and the agent's handles on the voice platform: a number is lent only
    #: to an agent in the workspace that holds it.
    number_engine_ref: str | None = None
    agent_engine_ref: str | None = None
    #: The client's own workspace, where the campaign's engine agent is made, for an agent
    #: that holds no engine agent of its own (D-1019); None otherwise.
    client_workspace: str | None = None
    #: The number is on another engine's account than the campaign is on, or was given up, and
    #: another of the client's numbers makes its calls instead (`agents.service._chosen_line`).
    another_number_calls: bool = False
    #: It chose no number, and the client has none its calls could be made from.
    no_number: bool = False

    @property
    def dialler_scope(self) -> str | None:
        """The workspace the call is placed from: the agent's own engine agent's while it
        holds one, else the client's workspace."""
        return scope_of(self.agent_engine_ref) if self.agent_engine_ref else self.client_workspace


async def _campaign_facts(session: AsyncSession, campaign_id: UUID) -> _CampaignFacts:
    row = (
        await session.execute(
            text(
                "SELECT c.status, c.classification, "
                "  n.id AS number_id, "
                "  c.agent_id, "
                # A number given up makes no calls on any engine.
                "  CASE WHEN n.released_at IS NULL THEN n.provider END AS number_provider, "
                "  n.direction AS number_direction, "
                # The AI sentence, not the legacy bundle (D-163) — the launch gate asks
                # whether the agent HAS one on file, which is still mandatory. Whether it
                # is volunteered at the top of the call is the account's AI notice (D-1021),
                # the tenant's own decision, and never a launch blocker.
                "  a.status AS agent_status, a.ai_disclosure_line, "
                "  a.direction AS agent_direction, a.deleted_at AS agent_deleted_at, "
                "  c.consent_source, c.consent_collected_at, "
                "  n.engine_number_ref, a.engine_agent_ref, c.tenant_id "
                "FROM campaigns c "
                "LEFT JOIN phone_numbers n ON n.id = c.number_id "
                "JOIN agents a ON a.id = c.agent_id "
                "WHERE c.id = :cid"
            ),
            {"cid": campaign_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Campaign")
    # Only asked when the agent holds no engine agent of its own (D-1019): the campaign's own
    # engine agent is then made in the client's workspace.
    client_workspace = None if row[13] else await resolve_workspace(session, UUID(str(row[14])))
    callable_lines = (
        await caller_lines(session, agent_id=row[3], workspace=client_workspace)
        if outbound_number_provider() is not None
        else None
    )
    stood_in = row[2] is not None and await number_stayed_behind(session, row[2])
    return _CampaignFacts(
        status=str(row[0]),
        classification=str(row[1]),
        number_id=row[2],
        agent_id=row[3],
        number_provider=row[4],
        number_direction=row[5],
        agent_status=row[6],
        disclosure=row[7],
        agent_direction=row[8],
        agent_deleted=row[9] is not None,
        consent_source=row[10],
        consent_collected_at=row[11],
        number_engine_ref=row[12],
        agent_engine_ref=row[13],
        client_workspace=client_workspace,
        another_number_calls=stood_in
        and bool(
            await caller_lines(session, agent_id=row[3], workspace=client_workspace)
            if callable_lines is None
            else callable_lines
        ),
        no_number=row[2] is None and callable_lines == [],
    )


def _consent_blockers(facts: _CampaignFacts) -> list[LaunchBlocker]:
    """On what consent this list may be dialled — SEC-COMP §3's fourth bullet.

    Who may dial (KYC and the no-cold-calls pledge, D-692) is asked by `launch_blockers`
    and per dial by `check_dispatch`; the DLT entity chain this helper used to ask is
    inactive under D-692.
    """
    blockers: list[LaunchBlocker] = []

    # SEC-COMP §3, fourth bullet: consent provenance for the list. NULL is "nobody has
    # said", which is what every campaign predating the columns honestly reports —
    # refused by name rather than defaulted into a consent nobody gave.
    if facts.consent_source is None:
        blockers.append(LaunchBlocker("consent_provenance_missing", NO_PROVENANCE_REASON))
    elif facts.consent_source in REFUSED_CONSENT_SOURCES:
        blockers.append(LaunchBlocker("consent_source_refused", PURCHASED_LIST_REASON))
    else:
        # Only once the source is present and permitted: telling a client their consent
        # is too old when they have not recorded one at all is the wrong next action, and
        # a purchased list is refused outright however recent it is.
        stale = _consent_age_blocker(facts.consent_collected_at)
        if stale is not None:
            blockers.append(stale)

    return blockers


def _consent_age_blocker(collected_at: datetime | None) -> LaunchBlocker | None:
    """Is this list's consent too old to dial on? SEC-COMP §3's fourth bullet, aged.

    **THE MECHANISM IS OURS; THE NUMBER IS NOT.** `campaigns.consent_collected_at` has
    been written, enum-paired and refused-if-in-the-future since the provenance gate
    shipped, and nothing anywhere read it — so the gate proved that a date EXISTED and
    never that it was recent. Our own research says consent is time-boxed in both
    directions under the TCCCPR Second Amendment of 12 Feb 2025
    (`apps/api/compliance/consent.py`, the researched note: transaction-tied consent to
    seven days, inferred consent to the life of the relationship), and the messaging leg
    already ages an opt-in for exactly that reason. What that research does NOT give is a
    period for an uploaded marketing list, so the threshold is
    `settings.campaign_consent_max_age_days` — a config row whose default (365) is stated
    as ours-by-analogy with the messaging window and whose authority is counsel, routed
    through LEGAL-OPS-PLAYBOOK §20 (hard rule 11: no sentence here may claim the number
    is the law's). `0` turns the age check off and leaves every other provenance blocker
    running.

    A NULL DATE IS NOT A BLOCKER HERE. `_validated_provenance` makes source and date
    inseparable — you cannot have one without the other — so by the time this runs a
    present source means a present date. A row that predates the columns has neither and
    is already refused by `consent_provenance_missing`, which is the accurate reason.
    """
    max_age = get_settings().campaign_consent_max_age_days
    if max_age <= 0 or collected_at is None:
        return None
    collected = collected_at if collected_at.tzinfo else collected_at.replace(tzinfo=UTC)
    if collected + timedelta(days=max_age) > datetime.now(UTC):
        return None
    return LaunchBlocker(
        "consent_too_old",
        # The AGE, never the date: a launch preview is a client-facing surface and the
        # actionable half is "re-collect it", not a timestamp they already have on file.
        f"The consent recorded for this list is more than {max_age} days old. Calevate "
        "does not dial a list on a permission that has aged out. Re-confirm the contacts' "
        "consent and record the new date before launching.",
    )


def _classification_blocker(classification: str) -> LaunchBlocker | None:
    """Can this classification be TRUE of a campaign at all?"""
    if classification in DIALABLE_CAMPAIGN_CLASSIFICATIONS:
        return None
    return LaunchBlocker(
        "classification_not_campaignable",
        CLASSIFICATION_REFUSALS.get(
            classification,
            f"A campaign cannot be {classification}. File it as a service campaign if it is "
            "a non-promotional message to your own customers, or as promotional if it "
            "offers, markets or sells anything.",
        ),
    )


def _channel_blockers(facts: _CampaignFacts) -> list[LaunchBlocker]:
    """WHAT this campaign may say, and from WHERE.

    UNDER D-692 THE DLT HALF OF THIS IS INACTIVE. A campaign used to need an approved DLT
    voice template of its own class and a DLT-registered 140/160-series number bound to its
    agent. Clients no longer register on DLT, so neither can exist; the template and
    number-registration columns stay (hard rule 8) and are no longer asked. What remains:

    * the classification must be one a campaign can carry (`transactional` cannot be);
    * if the campaign names a number, the calls must actually come from it: on a carrier we
      dial through, held on it for outgoing calls. Any of the client's numbers will do; it
      is lent to the campaign's agent at each dial. A campaign with no number dials from
      its agent's own line, or the client's oldest.
    """
    blockers: list[LaunchBlocker] = []

    misclassified = _classification_blocker(facts.classification)
    if misclassified is not None:
        blockers.append(misclassified)

    if facts.no_number:
        return [*blockers, LaunchBlocker(NUMBER_MISSING_RULE, NUMBER_MISSING_REASON)]
    if facts.number_id is None or facts.another_number_calls:
        return blockers
    # Any of the client's numbers may carry any of its agents' calls (founder, 4 Nov 2026):
    # the dial lends it to the campaign's agent (`agents.service._lend_client_number`).
    refused = number_dial_refusal(facts.number_provider, facts.number_direction)
    if refused is not None:
        # One reason per number: a number this engine does not hold has no workspace in it.
        return [*blockers, refused]
    # The number is lent to the campaign's agent at each dial, which the platform does only
    # inside one workspace: a Calevate-held number recorded for the client but not yet moved
    # into its workspace refuses every dial (`engine_number_other_workspace`).
    if (
        outbound_number_provider() is not None
        and facts.number_engine_ref
        and (facts.agent_engine_ref or facts.client_workspace)
        and scope_of(facts.number_engine_ref) != facts.dialler_scope
    ):
        blockers.append(LaunchBlocker(NUMBER_NOT_MOVED_RULE, NUMBER_NOT_MOVED_REASON))

    return blockers


def number_dial_refusal(provider: str | None, direction: str | None) -> LaunchBlocker | None:
    """Why a number cannot carry this platform's outgoing calls, or None when it can.

    One predicate for the launch gate and the campaign number picker (`GET
    /v1/campaigns/numbers`'s `places_calls`), so the picker never offers a number the gate
    then refuses. On an engine with no outbound carrier of its own any number passes.
    """
    carrier = outbound_number_provider()
    if carrier is None:
        return None
    if provider != carrier:
        return LaunchBlocker(NUMBER_NOT_ON_CARRIER_RULE, NUMBER_NOT_ON_CARRIER_REASON)
    if direction not in ("outbound", "both"):
        return LaunchBlocker(NUMBER_INBOUND_ONLY_RULE, NUMBER_INBOUND_ONLY_REASON)
    return None


def _where_it_calls_from[**P, R](
    ask: Callable[P, Awaitable[R]],
) -> Callable[P, Coroutine[Any, Any, R]]:
    """Ask on the engine the campaign is on, or will start on: which numbers can make its calls
    is that engine's to say, and while agents are being moved it is not always the selected
    one (D-1097)."""

    @wraps(ask)
    async def asked(*args: P.args, **kwargs: P.kwargs) -> R:
        named = cast(dict[str, Any], kwargs)
        with on_engine(
            await engine_of_holder(cast(AsyncSession, args[0]), campaign_id=named["campaign_id"])
        ):
            return await ask(*args, **kwargs)

    return asked


@_where_it_calls_from
async def dispatch_blockers(
    session: AsyncSession, *, tenant_id: UUID, campaign_id: UUID
) -> list[LaunchBlocker]:
    """Every §3 condition that must STILL be true at dial time, by the same names.

    **The launch gate is a photograph; a campaign runs for days.** Between the click and
    the ring, the registrar can reject the voice template, a TSP can pull the number's
    header registration, the client's Principal Entity registration can be suspended,
    the client can withdraw Calevate's TM authorisation, and Calevate's own telemarketer
    registration can lapse — SEC-COMP §1's 5-complaints-in-10-days rule suspends a
    telemarketer, which is precisely the moment dialling must stop. None of that is
    exotic; all of it is the registrar and the TSPs doing their job to a live campaign.

    `compliance.service.check_dispatch` cannot ask any of it. That gate is per NUMBER
    and per AGENT — the platform halt, the agent, the tenant's cap and wallet, the hour,
    the DNC list — and it is called from three surfaces that have no campaign at all.
    These are CAMPAIGN facts, so they are asked here, once per campaign per tick, by the
    dispatcher, inside the transaction that claims the contacts.

    What is deliberately NOT here:

    - the launch-only questions — `status`, `no_contacts`, `all_contacts_dnc`. A running
      campaign is not a draft and its contact list is being consumed by design;
    - anything `check_dispatch` already asks per contact (agent, spend cap, credits,
      calling hours, DNC). Asking twice would make the two gates disagree the first time
      one of them changed.

    RESUME is the reason this cannot live only at launch. `set_campaign_status` moves a
    campaign from `paused` back to `running` with a bare CAS and no gate, so a campaign
    can sit paused for a week — long enough for any of the above — and come back running
    with nothing having re-read the paperwork.
    """
    facts = await _campaign_facts(session, campaign_id)
    # The agreements, for the reason everything else in this list is re-asked: a MATERIAL
    # new version of the Terms or the DPA falls due while a campaign is mid-flight, and a
    # campaign that keeps dialling to the end of its list under a superseded agreement is
    # the same failure as one dialling on a lapsed registration.
    unaccepted = await agreements_blocker(session, tenant_id=tenant_id)
    # The national DND scrub is the one rule here with a deadline we can predict to the
    # second: a provider's scrub is valid only to 23:59:59 IST of the day it was run, so
    # a campaign that launched on a valid scrub is dialling an unscrubbed list by
    # morning. Asking it once at launch would make the expiry decorative.
    unscrubbed = await national_dnd_blocker(
        session, campaign_id=campaign_id, classification=facts.classification
    )
    return [
        *([LaunchBlocker(*unaccepted)] if unaccepted is not None else []),
        *_consent_blockers(facts),
        *_channel_blockers(facts),
        # The script its calls speak changes while it runs (its own is saved straight onto
        # its calls; its agent's is put live independently and only warns), so an offer
        # added after launch is refused here or it is spoken on every remaining call.
        *await _promotional_script_blockers(session, facts, campaign_id),
        *([LaunchBlocker(*unscrubbed)] if unscrubbed is not None else []),
    ]


async def _promotional_script_blockers(
    session: AsyncSession, facts: _CampaignFacts, campaign_id: UUID
) -> list[LaunchBlocker]:
    """A non-promotional campaign whose spoken script is promotional (D-943): its own, or
    its agent's live one when it has none (`promo_checks.campaign_script_report`)."""
    if facts.agent_deleted:
        return []
    promotional = await script_promotional_blocker(
        session,
        campaign_id=campaign_id,
        agent_id=facts.agent_id,
        classification=facts.classification,
    )
    return [] if promotional is None else [LaunchBlocker(*promotional)]


def tenant_line_ceiling(configured: int | None, pool: int) -> int:
    """FLOWS §5 rule 3 under rules 1+2: a tenant's plan ceiling, clamped to the outbound pool.

    A ceiling larger than the whole pool is not a ceiling: the first tenant in the spend
    order could take every line, which is what rules 1+2 prevent. A tenant with no plan row
    is allowed the pool. The clamp is here rather than a CHECK on `plans` because the pool
    is computed from live settings, and a plan row selling more lines than exist is a
    commercial promise to correct with a person, not a row to refuse. It is a cap, never a
    floor; the dispatcher's starvation alarm covers the absence of floors.

    The dispatcher budgets with this, and the campaign screen states the same figure
    (`effective_concurrency`), so "up to N at once" is the number that dials.
    """
    ceiling = pool if configured is None else int(configured)
    return max(0, min(ceiling, pool))


async def effective_concurrency(session: AsyncSession, *, tenant_id: UUID, slider: int) -> int:
    """The most calls this campaign can have at once right now: its slider, under the plan's
    ceiling, under the shared outbound pool, under the account's own call lines (the
    dispatcher budgets with the same three). Other campaigns of the same account share the
    lines, so this is the most, not a promise."""
    configured = (
        await session.execute(
            text(f"SELECT ({plan_in_effect_sql('concurrency_ceiling', at=NOW_SQL)})"),
            {"tid": tenant_id},
        )
    ).scalar()
    lines = (await read_call_lines(session, tenant_id=tenant_id)).lines
    return min(slider, tenant_line_ceiling(configured, outbound_line_pool()), lines)


#: Why a paused campaign is paused, as one word, over `campaigns c` (D-773). The automatic
#: pausers record themselves (`auto_pause_reason`, the maintenance and healer markers);
#: a pause with none of them was made by a person. NULL when the campaign is not paused.
PAUSE_REASON_SQL = (
    "CASE WHEN c.status <> 'paused' THEN NULL "
    "WHEN c.auto_pause_reason IS NOT NULL THEN c.auto_pause_reason "
    "WHEN c.paused_by_maintenance_id IS NOT NULL THEN 'maintenance' "
    "WHEN c.paused_by_heal_id IS NOT NULL THEN 'healer' "
    "ELSE 'person' END"
)


@dataclass(frozen=True, slots=True)
class StoppedCampaign:
    id: UUID
    name: str
    since: datetime
    #: The gate's own rule: no number that can call, or one the client has not confirmed.
    rule: str


#: A client's running campaigns asked about at once; the newest first.
_STOPPED_CAMPAIGNS_MAX: Final = 20


async def campaigns_stopped_by_their_number(
    session: AsyncSession, *, tenant_id: UUID
) -> list[StoppedCampaign]:
    """The running campaigns with people left to call that ring nobody because of the number
    they would ring from: their own stayed on an engine they have left and the client has no
    other (D-1097), or the one that took its place is not among the calling numbers the client
    confirmed (D-941). The gates decide; nothing is asked for an account whose numbers are all
    where calls are made now and confirmed."""
    if not await _a_number_may_stop_calls(session, tenant_id=tenant_id):
        return []
    rows = (
        await session.execute(
            text(
                "SELECT c.id, c.name, c.updated_at FROM campaigns c "
                "WHERE c.status = 'running' AND c.archived_at IS NULL AND EXISTS (SELECT 1 FROM "
                "campaign_contacts k WHERE k.campaign_id = c.id AND k.status = 'pending') "
                "ORDER BY c.updated_at DESC, c.id LIMIT :n"
            ),
            {"n": _STOPPED_CAMPAIGNS_MAX},
        )
    ).all()
    found: list[StoppedCampaign] = []
    for campaign_id, name, since in rows:
        blocker = await _number_stops_it(session, tenant_id=tenant_id, campaign_id=campaign_id)
        # One confirmed from a day still to come needs nothing from anybody.
        if blocker is not None and blocker.rule != A2P_DECLARATION_NOT_YET_EFFECTIVE_RULE:
            found.append(
                StoppedCampaign(id=campaign_id, name=str(name), since=since, rule=blocker.rule)
            )
    return found


async def _a_number_may_stop_calls(session: AsyncSession, *, tenant_id: UUID) -> bool:
    numbers = (
        await session.execute(
            text(
                "SELECT e164, provider FROM phone_numbers "
                "WHERE released_at IS NULL AND direction IN ('outbound', 'both')"
            )
        )
    ).all()
    carrier = outbound_number_provider()
    if carrier is not None and any(provider != carrier for _e164, provider in numbers):
        return True
    return not numbers or (
        enforcement_active()
        and await a2p_declaration_blocker(
            session, tenant_id=tenant_id, caller_ids=[str(row[0]) for row in numbers]
        )
        is not None
    )


@_where_it_calls_from
async def _calls_from(
    session: AsyncSession, *, campaign_id: UUID, chosen: str | None
) -> str | None:
    """The number that shows on the handset: the campaign's, or the one that makes its calls
    while its own is on an engine it has left."""
    facts = await _campaign_facts(session, campaign_id)
    if not facts.another_number_calls:
        return chosen
    lines = await caller_lines(session, agent_id=facts.agent_id, workspace=facts.client_workspace)
    return lines[0].e164


@_where_it_calls_from
async def _number_stops_it(
    session: AsyncSession, *, tenant_id: UUID, campaign_id: UUID
) -> LaunchBlocker | None:
    """Why the number this campaign rings from stops every one of its calls, or None."""
    facts = await _campaign_facts(session, campaign_id)
    for blocker in _channel_blockers(facts):
        if blocker.rule in NEEDS_A_NUMBER_RULES:
            return blocker
    return await _unconfirmed_number(session, tenant_id=tenant_id, campaign_id=campaign_id)


async def _unconfirmed_number(
    session: AsyncSession, *, tenant_id: UUID, campaign_id: UUID
) -> LaunchBlocker | None:
    """The dial gate's question about the number itself (D-941), which `check_dispatch` asks per
    contact and which refuses every contact alike. Asked on the engine the campaign is on."""
    facts = await _campaign_facts(session, campaign_id)
    undeclared = await a2p_dial_blocker(
        session,
        tenant_id=tenant_id,
        agent_id=facts.agent_id,
        trial_call=False,
        own_number_attested=False,
        number_id=facts.number_id,
    )
    return None if undeclared is None else LaunchBlocker(*undeclared)


_asked_where_it_calls = _where_it_calls_from(_unconfirmed_number)


async def not_calling_reasons(
    session: AsyncSession, *, tenant_id: UUID, campaign_id: UUID, agent_status: str
) -> list[LaunchBlocker]:
    """Why a RUNNING campaign would place no call right now, by the gate's own rule names.

    The dispatcher refuses a running campaign two ways: `dispatch_blockers` before it claims
    anyone, and `check_dispatch` per contact, whose agent and account halves refuse every
    contact alike. This asks exactly those (the platform halt, the account's lifecycle and
    dial blockers, the agent, `dispatch_blockers` and whether the number it rings from is
    confirmed) and nothing per person rung, so the screen
    says "Not calling: <reason>" for precisely the cases where nobody will be rung. DNC and
    the calling hour are per contact and per minute and are not reasons a whole campaign
    stops; the hour is reported separately as waiting for calling hours.
    """
    found: list[LaunchBlocker] = []
    if (await get_platform_status()).outbound_halted:
        found.append(LaunchBlocker(BIG_RED_SWITCH_RULE, BIG_RED_SWITCH_REASON))
    stopped = await account_stopped_blocker(session, tenant_id=tenant_id)
    if stopped is not None:
        found.append(LaunchBlocker(*stopped))
    found.extend(
        LaunchBlocker(*b)
        for b in await account_dial_blockers(session, tenant_id=tenant_id, trial_call=False)
    )
    refused_agent = dial_refusal_for_agent_status(agent_status)
    if refused_agent is not None:
        found.append(LaunchBlocker(*refused_agent))
    found.extend(await dispatch_blockers(session, tenant_id=tenant_id, campaign_id=campaign_id))
    if not any(blocker.rule in NEEDS_A_NUMBER_RULES for blocker in found):
        unconfirmed = await _asked_where_it_calls(
            session, tenant_id=tenant_id, campaign_id=campaign_id
        )
        found.extend([unconfirmed] if unconfirmed is not None else [])
    # The agreements are asked by both halves; one line per rule.
    unique: dict[str, LaunchBlocker] = {}
    for blocker in found:
        unique.setdefault(blocker.rule, blocker)
    return list(unique.values())


def _parse_hhmm(value: object) -> time:
    """Strict HH:MM only — seconds, offsets and prose all fail the same way."""
    return datetime.strptime(str(value), "%H:%M").time()


def validated_window(calling_hours: dict[str, Any]) -> dict[str, str]:
    """Validate a per-campaign calling window at CREATE time, so an unlawful window
    can never be stored — which is why launch_blockers needs no window check.

    The rule is NARROWING-ONLY: a client may shrink when their campaign dials
    (lunch-hour only), never widen past the platform's 09:00-21:00 IST window.
    That window is TRAI law (hard rule 5), not a default a client can override.
    """
    try:
        start = _parse_hhmm(calling_hours.get("start"))
        end = _parse_hhmm(calling_hours.get("end"))
    except (TypeError, ValueError):
        raise ProblemError(
            kind="validation",
            code="campaign_window_invalid",
            title="Check the calling window",
            detail="Enter the calling window as a start time and an end time (HH:MM), in IST.",
        ) from None
    if start >= end:
        raise ProblemError(
            kind="validation",
            code="campaign_window_invalid",
            title="Check the calling window",
            detail="The window's start must be before its end.",
        )
    platform_start, platform_end = DEFAULT_WINDOW
    if start < platform_start or end > platform_end:
        raise ProblemError(
            kind="validation",
            code="campaign_window_outside_platform_hours",
            title="Calling window outside platform hours",
            detail=(
                "A campaign window may only narrow the platform's 09:00-21:00 IST "
                "calling hours. That window is the law (TRAI), not a default — "
                "nothing dials outside it."
            ),
        )
    # Re-serialize rather than echo the input: the stored shape is exactly two
    # canonical HH:MM strings, nothing a client smuggled alongside them.
    return {"start": start.strftime("%H:%M"), "end": end.strftime("%H:%M")}


def _validated_provenance(
    consent_source: str | None, consent_collected_at: datetime | None
) -> tuple[str | None, datetime | None]:
    """Validate consent provenance at the write paths, so the column can only ever hold
    an answer the gate can CHECK (SEC-COMP §3).

    `(None, None)` is legal and means "nobody has said yet" — the honest state of every
    campaign that predates the columns, and of a draft whose owner has not been asked.
    The gate refuses it by name; what it must never do is confuse it with an answer.

    Everything else is refused HERE rather than at launch, because a provenance the gate
    would have to interpret is exactly what §3's "source + date" is written to avoid:

    - a source outside the enum — free text is a box someone types "yes" into;
    - half an answer — a source with no date cannot be aged against a consent since
      withdrawn, and a date with no source names nothing;
    - a collection date in the future, which is not a record of anything that happened.
    """
    if (consent_source is None) != (consent_collected_at is None):
        raise ProblemError(
            kind="validation",
            code="consent_provenance_incomplete",
            title="Incomplete consent provenance",
            detail="Consent provenance needs both a source and the date it was collected.",
        )
    if consent_source is None or consent_collected_at is None:
        return None, None
    if consent_source not in CONSENT_SOURCES:
        raise ProblemError(
            kind="validation",
            code="consent_source_invalid",
            title="Unrecognised consent source",
            detail=f"A consent source must be one of: {', '.join(CONSENT_SOURCES)}.",
            fields=[
                {
                    "field": "consent_source",
                    "rule": "enum",
                    "message": "pick the basis this list was collected under",
                }
            ],
        )
    collected = consent_collected_at
    if collected.tzinfo is None:
        # UTC in the DB, IST at the edge (conventions): a naive datetime here would be
        # compared against an aware `now()` and raise, so it is pinned, not guessed at.
        collected = collected.replace(tzinfo=UTC)
    if collected > datetime.now(UTC):
        raise ProblemError(
            kind="validation",
            code="consent_collected_in_future",
            title="Consent collected in the future",
            detail="A consent collection date records something that already happened.",
        )
    return consent_source, collected


def campaign_window_open(calling_hours: dict[str, Any] | None, now_ist: datetime) -> bool:
    """Is this campaign's window open right now (IST)? `calling_hours` is the window
    `business_window.effective_hours_sql` resolves: hours and days, each the campaign's own
    or the business's.

    None means "no extra restriction — the platform window applies", so True: this
    helper answers only the narrowing question. The platform's 09:00-21:00 IST
    bound is enforced separately by the per-dial compliance gate, which every
    claimed contact still passes through (defense in depth). A window with days and no
    hours limits only the days.
    """
    if calling_hours is None:
        return True
    if not day_open(calling_hours, now_ist.astimezone(IST).date()):
        return False
    if "start" not in calling_hours and "end" not in calling_hours:
        return True
    try:
        start = _parse_hhmm(calling_hours["start"])
        end = _parse_hhmm(calling_hours["end"])
    except (KeyError, TypeError, ValueError):
        # A window we cannot read is a window we cannot honour: fail closed.
        # (Unreachable via create_campaign, which validates before storing.)
        return False
    # HALF-OPEN at the end, the same convention and for the same reason as
    # `compliance.service.within_calling_hours` (D-311): a campaign narrowed to
    # 09:00-12:00 must not place a call AT 12:00, and the platform window this one may
    # only shrink is a prohibition band whose first forbidden instant is its end.
    return start <= now_ist.time() < end


def campaign_hours_open(calling_hours: dict[str, Any] | None, now_ist: datetime) -> bool:
    """May this campaign dial at `now_ist` by the clock: the platform's 09:00-21:00 IST
    window AND its own narrowing. The dispatcher plans with it and the campaign screen's
    "waiting for calling hours" reads it, so the two cannot disagree; the per-dial gate
    still enforces the platform half on every call."""
    return within_calling_hours(now_ist) and campaign_window_open(calling_hours, now_ist)


# The two rules `campaign_dialable_now` can return. Named constants because a runbook,
# a metric label and a test all cite them, and because they join the vocabulary
# `dispatch_blockers` and `check_dispatch` already share.
CAMPAIGN_STOPPED_RULE = "campaign_not_running"
CAMPAIGN_WINDOW_CLOSED_RULE = "campaign_window_closed"
#: Today (IST) is on the business's holiday list (W6.3, `lead_policy.business_holidays`).
CAMPAIGN_HOLIDAY_RULE = "campaign_holiday"
#: How many of the coming holidays a campaign's screen names.
HOLIDAYS_SHOWN = 10


async def holiday_today(session: AsyncSession, now_ist: datetime) -> bool:
    """Is today, in IST, one of the business's holidays? Campaigns dial nobody on one: the
    dispatcher plans with this and every dial asks again (`campaign_dialable_now`)."""
    return now_ist.astimezone(IST).date() in await business_holidays(session)


async def campaign_dialable_now(
    session: AsyncSession, *, campaign_id: UUID, now_ist: datetime
) -> str | None:
    """The CAMPAIGN facts that must still hold at the instant of EACH dial, or the rule
    that stops it. `None` means this campaign may place its next call.

    **Both of these were checked once per tick and then not again, and a tick is not an
    instant.** `_dispatch_for_campaign` claims a batch in one transaction and then dials
    it one contact at a time, each in its own short transaction with an engine round
    trip in the middle; `_run_tick` chooses every tenant's campaigns BEFORE any of them
    dials, so the gap between "this campaign may dial" and "this contact is dialling"
    spans every earlier tenant's dials too — bounded only by the 300s job timeout. Two
    things fall through that gap:

    - **the client's pause button.** The campaign's status IS re-read, but inside the
      claiming statement, which is exactly the wrong side of the commit: a pause landing
      while the batch is mid-flight let every remaining contact ring. The mid-campaign
      safeties in FLOWS §5 (a complaint spike, a cap breach) auto-pause for the moment
      when stopping fast is the whole point, and the big red switch already stops a batch
      mid-flight because `check_dispatch` re-reads it per contact. This is the same
      property for the per-campaign switch.
    - **the campaign's own narrowed calling window.** `calling_hours` may only SHRINK the
      platform's 09:00-21:00 IST (`validated_window`), so `check_dispatch` refusing
      outside the platform window is not enough to honour it: a campaign restricted to
      09:00-12:00 whose window check passed at 11:59 dialled at 12:05, because nothing
      asked again.

    ONE statement, and `status = 'running'` is in the WHERE clause rather than compared
    in Python: paused, cancelled, completed, deleted and another tenant's id are five
    ways of saying the same thing to a dialler — this campaign is not dialling — and
    folding them into the absence of a row means there is no branch that can answer any
    of them differently. Absent therefore fails CLOSED, like every other read on this
    path.

    Asked by the dispatcher and deliberately NOT by `check_dispatch`: that gate is also
    the D-21 single-lead button and the instant callback, neither of which has a
    campaign — the same line `dispatch_blockers` draws for the same reason.
    """
    row = (
        await session.execute(
            text(
                f"SELECT {effective_hours_sql('c')} FROM campaigns c "
                "WHERE c.id = :cid AND c.status = 'running'"
            ),
            {"cid": campaign_id},
        )
    ).first()
    if row is None:
        return CAMPAIGN_STOPPED_RULE
    if not campaign_window_open(row[0], now_ist):
        return CAMPAIGN_WINDOW_CLOSED_RULE
    if await holiday_today(session, now_ist):
        return CAMPAIGN_HOLIDAY_RULE
    return None


async def create_campaign(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    agent_id: UUID,
    name: str,
    classification: str,
    number_id: UUID | None,
    dlt_template_id: UUID | None,
    concurrency: int,
    calling_hours: dict[str, Any] | None = None,
    calling_days: list[str] | None = None,
    consent_source: str | None = None,
    consent_collected_at: datetime | None = None,
    retry_policy: dict[str, Any] | None = None,
    kind: str = "standard",
    purpose: str | None = None,
    goal: str | None = None,
) -> UUID:
    """Create a draft campaign.

    `purpose` and `goal` arrive already cleaned (`campaigns/brief.clean_purpose`,
    `clean_goal`) or as None.

    `retry_policy` arrives already validated (`validated_retry_policy`) or as None, which
    stores `DEFAULT_RETRY_POLICY`.

    Consent provenance (SEC-COMP §3) is accepted here and OPTIONAL here, which is a
    deliberate split of concerns: a draft may be assembled before the client has dug
    out when their list was collected, but it cannot LAUNCH without saying — the gate
    is the enforcement point, not this function. Making it mandatory at creation would
    also make the requirement depend on which version of the frontend the browser
    happens to be running; making it mandatory at the gate makes it depend on nothing.
    """
    # EVERY id the caller supplied, resolved under the caller's own RLS before anything
    # is stored. All three are foreign keys, and PostgreSQL checks those with row
    # security bypassed, so without this a client can file a campaign against a
    # neighbour's agent, dial from their DLT-registered header or cite their registered
    # voice template (`db/ownership.py` carries the mechanism and the harm). Every
    # consumer downstream does fail closed — the launch gate's joins run under this same
    # session, so a foreign number reads back as `number_missing` — but the reference is
    # STORED, one un-scoped join away from disclosure, and the campaign it produces is a
    # row the client owns and can never launch or explain: `_campaign_facts` INNER JOINs
    # `agents`, so its own launch-check answers "Campaign not found".
    await assert_visible(session, "agent", agent_id)
    await assert_visible(session, "phone_number", number_id)
    await assert_visible(session, "dlt_template", dlt_template_id)
    await refuse_promotional_without_registration(session, classification=classification)
    # AND THE AGENT MUST NOT BE RETIRED (D-440). `assert_visible` is the TENANCY question
    # and answers 404 for a neighbour's id; this is the LIFECYCLE question and answers 409
    # for one of the caller's own. A draft or paused agent is still assignable on purpose —
    # a campaign is assembled before its agent is published and `launch_blockers` refuses
    # the launch with `agent_not_live` until it is — but an archived one can never become
    # launchable, so binding it produces a campaign the client owns and can never explain,
    # which is the same defect `assert_visible`'s own docstring describes.
    await assert_assignable(session, agent_id)

    # Validated HERE, at the only write path, so the column can never hold a window
    # the dispatcher would have to second-guess. None = the business's hours and days
    # (`business_window`), inside the platform window.
    window = validated_window(calling_hours) if calling_hours is not None else None
    days = validated_days(calling_days) if calling_days is not None else None
    source, collected_at = _validated_provenance(consent_source, consent_collected_at)
    campaign_id = uuid7()
    # A new campaign notes what its voice's starting list holds, so it never starts noting
    # nothing; it is the campaign's own list from then on (D-1028).
    notes = await starting_fields(session, tenant_id=tenant_id)
    await session.execute(
        text(
            "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification, number_id, "
            "dlt_template_id, status, concurrency, retry_policy, calling_hours, calling_days, "
            "consent_source, consent_collected_at, kind, purpose, goal, extraction_fields, "
            "created_at, updated_at) "
            "VALUES (:id, :tid, :aid, :name, :cls, :nid, :dlt, 'draft', :conc, "
            "CAST(:retry AS jsonb), CAST(:window AS jsonb), CAST(:days AS text[]), :source, "
            ":collected, :kind, :purpose, :goal, CAST(:notes AS jsonb), now(), now())"
        ),
        {
            "notes": json.dumps(notes),
            "purpose": purpose,
            "goal": goal,
            "source": source,
            "collected": collected_at,
            "kind": kind,
            "id": campaign_id,
            "tid": tenant_id,
            "aid": agent_id,
            "name": name,
            "cls": classification,
            "nid": number_id,
            "dlt": dlt_template_id,
            "conc": concurrency,
            # A policy that does not say whether retries move to another time of day takes
            # the default's answer, so every new campaign spreads them unless told not to.
            "retry": json.dumps(
                {"spread": DEFAULT_RETRY_POLICY["spread"], **retry_policy}
                if retry_policy
                else DEFAULT_RETRY_POLICY
            ),
            "window": json.dumps(window) if window is not None else None,
            "days": days,
        },
    )
    if purpose or goal:
        # Why a campaign calls is part of what its agent does (`agents/caller_help`).
        await caller_help.queue_pass(session, tenant_id=tenant_id, agent_id=agent_id)
    from apps.api.agents.field_suggestions import queue_job

    await queue_job(session, "campaign", campaign_id)
    return campaign_id


#: A campaign that has not dialled anyone yet.
PRE_LAUNCH = ("draft", "scheduled")
#: What Start may move to `running` through the gate: not started yet, or stopped.
STARTABLE = ("draft", "scheduled", "cancelled", "completed")


async def add_contacts(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    campaign_id: UUID,
    contacts: list[dict[str, Any]],
) -> dict[str, int]:
    """CSV rows → contact rows. Dedupe inside the upload AND against the campaign
    (UNIQUE(campaign_id, phone)); malformed numbers are counted, never guessed at.

    Accepted in every state for a service campaign (founder, 16 Nov 2026: people may be added
    in the middle of a campaign, and saved to a stopped one without starting it). A stopped
    campaign does not dial them until Start carries it on (`STARTABLE`, through the same
    gate as a first start). That is lawful because launch's DNC scrub is only
    the courtesy pass; `check_dispatch` re-checks every number at dial time, so a person
    added after launch meets the same gate. A PROMOTIONAL campaign stays pre-launch only:
    its national DND scrub is a recorded run over the list as launched
    (`compliance/preference_scrub.py`), and a number added later was never in it.

    ABSENT AND NOT-PRE-LAUNCH ARE TWO DIFFERENT FACTS, and a client fixes only one of
    them. This used to answer `campaign_not_draft` to both, so an id this caller cannot
    see — another tenant's, or one that never existed — came back as "Contacts can only
    be added before a campaign is launched": an instruction to un-launch a campaign
    there is nothing to un-launch, and a claim that the id names something. RLS makes
    absent and another-tenant's indistinguishable here on purpose, which is exactly why
    the answer has to be 404 rather than a sentence about a lifecycle. Same correction
    `kb/service.approve_source` records for the same mistake, and the shape the other
    three readers of this column in this module family already have
    (`declare_consent_provenance`, `_why_not_launchable`,
    `scheduling._why_not_schedulable`) — this was the one that did not.

    The check is also the ONLY thing between the request and an INSERT carrying
    `campaign_id` as a foreign key: admitting a null status would surface as a raw
    integrity error rather than a refusal anyone can read.

    The status is read `FOR SHARE`, the other half of `launch_campaign`'s `FOR UPDATE`: an
    upload racing a launch either commits before the launch reads the list (so its rows
    are gated and DNC-scrubbed with the rest) or waits and then finds the campaign
    running. Unlocked, both read `draft`, and the upload's rows landed after the scrub,
    under a campaign whose confirmed count did not include them.
    """
    found = (
        await session.execute(
            text("SELECT status, classification FROM campaigns WHERE id = :cid FOR SHARE"),
            {"cid": campaign_id},
        )
    ).first()
    if found is None:
        raise ProblemError.not_found("Campaign")
    status, classification = str(found[0]), str(found[1])
    if status not in PRE_LAUNCH and classification == "promotional":
        raise ProblemError.business_rule(
            "campaign_promotional_started",
            "People can be added to a promotional campaign only before it starts.",
            remediation=(
                "Its national do-not-disturb check covered the list it started with. "
                "Duplicate it to call more people."
            ),
        )

    added, malformed, duplicate, foreign = 0, 0, 0, 0
    seen: set[str] = set()
    batch: list[tuple[UUID, str, str | None, str]] = []
    for row in contacts:
        phone = normalize_phone(str(row.get("phone") or ""))
        if phone is None:
            malformed += 1
            continue
        # The India-only freeze at the bulk boundary (LEGAL-OPS-PLAYBOOK §14/§18). A
        # non-+91 number is well-formed but out of scope, so it is counted and dropped
        # rather than stored as a `pending` contact that the dispatcher would claim,
        # refuse (`destination_not_india`) and never settle — the same "don't admit what
        # can never be dialled" reasoning the DNC scrub uses. `check_dispatch` is still
        # the authoritative gate; this keeps the count honest and the pool clean.
        if not phone.startswith(INDIA_E164_PREFIX):
            foreign += 1
            continue
        if phone in seen:
            duplicate += 1
            continue
        seen.add(phone)
        # `dedupe_hash` IS NOT WRITTEN, and stopping was the fix rather than finding it a
        # reader. It held `sha256(phone)[:16]`, unsalted — and Indian mobile E.164 is a
        # ~10^9 space anyone enumerates in seconds, so the column was the caller's number
        # in a form that reverses, in a table whose whole erasure story is that the number
        # goes. Nothing has ever read it: this upload dedupes on `seen` within the batch
        # and on `ON CONFLICT (campaign_id, phone_e164)` across batches, both of which use
        # the number itself, and the only other statement naming the column is retention's
        # erasure, which NULLs it. A hash of PII stored for no reader is a DPDP
        # minimisation finding, not a spare index.
        #
        # The column survived one release under hard rule 8 — never DROP in the release
        # that stops writing — and `a3f7d21c8b45` has since dropped it, which is why there
        # is no `dedupe_hash` arm left in `_CAMPAIGN_CONTACT_ERASE_SQL` either. This
        # comment stays because the INSERT below is where somebody would put the write
        # back.
        batch.append(
            (
                uuid7(),
                phone,
                str(row.get("name") or "").strip() or None,
                json.dumps({k: v for k, v in row.items() if k not in ("phone", "name")}),
            )
        )
    if batch:
        # ONE statement for the whole upload rather than one round trip per contact: an
        # upload is up to 5,000 rows (`AddContactsIn`), and the per-row INSERT made the
        # request's time grow with the list.
        #
        # A number already on the campaign is a duplicate, but a name given with it is the
        # owner's newest name for that person and replaces the stored one: the agent greets
        # people by the list's name, and keeping the first upload's greeted somebody by a
        # name the owner had since corrected. A row being dialled keeps its name, so the
        # call in flight and the row it is recorded against agree; `xmax = 0` tells the
        # rows this statement inserted from the ones it renamed.
        ids, phones, names, customs = (list(column) for column in zip(*batch, strict=True))
        written = (
            await session.execute(
                text(
                    "INSERT INTO campaign_contacts (id, tenant_id, campaign_id, phone_e164, "
                    "name, custom, status, attempts, created_at, updated_at) "
                    "SELECT u.id, :tid, :cid, u.phone, u.name, CAST(u.custom AS jsonb), "
                    "'pending', 0, now(), now() "
                    "FROM unnest(CAST(:ids AS uuid[]), CAST(:phones AS text[]), "
                    "CAST(:names AS text[]), CAST(:customs AS text[])) "
                    "AS u(id, phone, name, custom) "
                    "ON CONFLICT (campaign_id, phone_e164) DO UPDATE "
                    "SET name = EXCLUDED.name, updated_at = now() "
                    "WHERE EXCLUDED.name IS NOT NULL "
                    "AND campaign_contacts.name IS DISTINCT FROM EXCLUDED.name "
                    "AND campaign_contacts.status <> 'dialing' "
                    "RETURNING (xmax = 0) AS inserted"
                ),
                {
                    "tid": tenant_id,
                    "cid": campaign_id,
                    "ids": ids,
                    "phones": phones,
                    "names": names,
                    "customs": customs,
                },
            )
        ).all()
        added = sum(1 for row in written if row[0])
        duplicate += len(batch) - added
    return {"added": added, "malformed": malformed, "duplicate": duplicate, "foreign": foreign}


async def declare_consent_provenance(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    campaign_id: UUID,
    consent_source: str,
    consent_collected_at: datetime,
) -> None:
    """Answer §3's provenance question for a campaign that was created without it.

    This is what stops the migration that added the columns from bricking every draft
    that predates them: a client answers, and the same campaign — its contacts, its
    schedule, its template — launches. Recreating a five-thousand-row list to record a
    date would be a data-loss workaround dressed up as a compliance control.

    BEFORE THE CAMPAIGN STARTS, and that is the whole integrity of the mechanism. If
    provenance could be edited on a `running` campaign, the sequence "dial first, pick a
    lawful-sounding source afterwards" would be available, and the declaration would
    document nothing.

    `scheduled` is inside the window and `draft` is not the only word for it — a client
    who set a Monday start on Friday has dialled nobody, and the gate that reads this
    column runs when the schedule FIRES (`campaigns/scheduling.py` decision 3). The
    statement has always accepted both; the docstring, the route summary and the refusal
    said "draft", which sent a client with a scheduled campaign to cancel a start they
    did not need to cancel (D-189).
    """
    source, collected_at = _validated_provenance(consent_source, consent_collected_at)
    if source is None or collected_at is None:  # pragma: no cover - guarded above
        raise ProblemError(
            kind="validation",
            code="consent_provenance_incomplete",
            title="Incomplete consent provenance",
            detail="Consent provenance needs both a source and the date it was collected.",
        )
    result = await session.execute(
        text(
            "UPDATE campaigns SET consent_source = :source, consent_collected_at = :collected, "
            "updated_at = now() WHERE id = :cid AND tenant_id = :tid "
            "AND status IN ('draft', 'scheduled')"
        ),
        {"source": source, "collected": collected_at, "cid": campaign_id, "tid": tenant_id},
    )
    if rowcount_of(result) == 0:
        # Zero rows is two different facts; a client fixes only one of them.
        status = (
            await session.execute(
                text("SELECT status FROM campaigns WHERE id = :cid"), {"cid": campaign_id}
            )
        ).scalar()
        if status is None:
            raise ProblemError.not_found("Campaign")
        raise ProblemError.business_rule(
            "campaign_not_draft",
            "Consent provenance can only be recorded before the campaign starts dialling.",
            remediation=(
                "A draft or a scheduled campaign can still record it; one that has "
                "started cannot, because a source chosen after the calls went out "
                "documents nothing."
            ),
        )


async def record_dlt_registration(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    pe_id: str | None,
    entity_name: str | None,
    status: str,
    tm_link_status: str,
    registered_at: datetime | None = None,
) -> None:
    """Record what the DLT registrar says about this client's Principal Entity.

    An OPERATOR path, deliberately with no client-facing route — the same reason
    `set_template_status` is one. A client who could mark their own PE registration
    `active` would be marking the launch gate green on a registration that does not
    exist, which is precisely the failure the gate is there to catch. It lives beside
    `register_dlt_template` / `set_template_status` because it is the third member of
    the same family (entity, header, template) and they are read by the same gate.

    Upsert on `tenant_id`: a business is one Principal Entity, and re-recording is what
    happens every time we re-verify — hence `verified_at = now()`, which is when WE
    last looked rather than what we last hoped.
    """
    if status not in PE_REGISTRATION_STATUSES:
        raise ProblemError(
            kind="validation",
            code="pe_registration_status_invalid",
            title="Unrecognised registration status",
            detail=(
                f"A PE registration status must be one of: {', '.join(PE_REGISTRATION_STATUSES)}."
            ),
        )
    if tm_link_status not in TM_LINK_STATUSES:
        raise ProblemError(
            kind="validation",
            code="tm_link_status_invalid",
            title="Unrecognised TM link status",
            detail=f"A TM link status must be one of: {', '.join(TM_LINK_STATUSES)}.",
        )
    # An `active` row must carry a registration date (DB CHECK). If the operator did not
    # supply one, the moment we recorded it is the honest answer — decided here rather
    # than in a SQL CASE, which would have to re-read :st and leaves the driver deducing
    # two different types for one parameter.
    registered = registered_at or (datetime.now(UTC) if status == "active" else None)
    await session.execute(
        text(
            "INSERT INTO dlt_registrations (id, tenant_id, pe_id, entity_name, status, "
            "tm_link_status, registered_at, verified_at, created_at, updated_at) VALUES "
            "(:id, :tid, :pe, :ent, :st, :tm, :reg, now(), now(), now()) "
            "ON CONFLICT (tenant_id) DO UPDATE SET pe_id = EXCLUDED.pe_id, "
            "entity_name = EXCLUDED.entity_name, status = EXCLUDED.status, "
            "tm_link_status = EXCLUDED.tm_link_status, "
            "registered_at = EXCLUDED.registered_at, verified_at = now(), updated_at = now()"
        ),
        {
            "id": uuid7(),
            "tid": tenant_id,
            "pe": pe_id,
            "ent": entity_name,
            "st": status,
            "tm": tm_link_status,
            "reg": registered,
        },
    )


def launch_refusal_for_agent_status(status: str) -> LaunchBlocker | None:
    """Why an agent in `status` may not be launched against, or `None` when it may.

    THE LAUNCH GATE'S HALF OF THE PAIR (D-440), lifted out beside
    `compliance.service.dial_refusal_for_agent_status` and for the same reason: these two
    are independent enumerations of one policy — which lifecycle state may place calls —
    and the only thing that used to hold them together was that the same person wrote
    both. `scripts/check_compliance_invariants.py` runs BOTH over `AGENT_STATUSES` and
    fails if they ever disagree about a state, which is the shape of the drift
    `launch_blockers`' own docstring warns about: "a launch screen that explained one of
    them differently from the dispatcher's refusal would be two gates disagreeing in front
    of a client".

    THE TWO REFUSALS ARE DIFFERENT ON PURPOSE and that is not a disagreement. The gates
    must agree on WHETHER a state may dial; they are free to differ on what to tell
    somebody about it, and `agent_archived` exists precisely because "publish it first" is
    a dead end for an agent the platform refuses to publish.
    """
    if status == "archived":
        # ITS OWN BLOCKER, not `agent_not_live`, because the two need different next
        # actions from the client and only one of them is "publish it" (D-440). An
        # archived agent is not waiting to go live; the campaign has to be pointed at a
        # different agent, or the agent restored and activated. Telling somebody to
        # publish an agent the platform refuses to publish is a dead end with a green
        # button at the end of it.
        return LaunchBlocker(
            "agent_archived",
            "The agent this campaign uses has been archived. Restore it, or point the "
            "campaign at another agent.",
        )
    if status != "live":
        return LaunchBlocker("agent_not_live", "The agent must be published first.")
    return None


async def account_outbound_blockers(
    session: AsyncSession, *, tenant_id: UUID
) -> list[tuple[str, str]]:
    """Every ACCOUNT-level reason a campaign cannot launch, as `(rule, reason)`, in order.

    The tenant half of `launch_blockers`, separate so the admin health board
    (`admin/health._outbound_blocked`) lists exactly what the client's launch screen does.
    Since D-692 that means verified KYC and the no-cold-calls pledge, never the DLT entity
    chain, whose tables are kept but which no gate asks any more.
    """
    found: list[tuple[str, str]] = []
    # Asked with the same functions the dial-time gate uses.
    # The ACCOUNT's own lifecycle state first, because it outranks every other tenant
    # refusal: telling a suspended client to top up or to file a document is advice they
    # cannot act on. `check_dispatch` orders it first for the same reason.
    stopped = await account_stopped_blocker(session, tenant_id=tenant_id)
    if stopped is not None:
        found.append(stopped)
    # A FREE-TRIAL ACCOUNT RUNS NO CAMPAIGNS (D-697): it places test calls until it pays.
    on_trial = await trial_blocker(session, tenant_id=tenant_id, locked="campaigns")
    if on_trial is not None:
        found.append(on_trial)
    # KYC next, for the reason `check_dispatch` orders it before the money: telling an unverified
    # account to top up when topping up will not let them dial is a worse answer than
    # no answer. Not in `dispatch_blockers`: `check_dispatch` already asks it per dial,
    # and asking twice is how two gates start disagreeing. The pledge beside it for the
    # same reasons (D-692).
    blocked_on_kyc = await kyc_blocker(session, tenant_id=tenant_id)
    if blocked_on_kyc is not None:
        found.append(blocked_on_kyc)
    unpledged = await outbound_pledge_blocker(session, tenant_id=tenant_id)
    if unpledged is not None:
        found.append(unpledged)
    # THE PAPERWORK THE CLIENT SIGNS, beside the paperwork the registrar holds. A client
    # who has not accepted the Terms, the Privacy Policy, the DPA and the Acceptable Use
    # Policy is a client dialling their customers under no instrument at all — the DPA is
    # what makes us their processor for those callers' personal data, and the AUP is the
    # document the rest of this gate enforces against them. Asked here AND in
    # `dispatch_blockers` AND in `check_dispatch`, under one rule name from one
    # implementation (`legal.service.agreements_blocker`), for the reason the entity
    # blockers give: a re-acceptance can fall due while a campaign RUNS.
    unaccepted = await agreements_blocker(session, tenant_id=tenant_id)
    if unaccepted is not None:
        found.append(unaccepted)
    if await spend_capped(session, tenant_id=tenant_id):
        found.append(("spend_cap", SPEND_CAP_REASON))
    if await dispute_hold_active(session, tenant_id=tenant_id):
        found.append(("payment_dispute", DISPUTE_HOLD_REASON))
    if await platform_fee_paused(session, tenant_id=tenant_id):
        found.append((PLATFORM_FEE_RULE, PLATFORM_FEE_PAUSE_REASON))
    if await credits_exhausted(session, tenant_id=tenant_id):
        found.append(("no_credits", NO_CREDITS_REASON))
    return found


@_where_it_calls_from
async def launch_blockers(
    session: AsyncSession, *, tenant_id: UUID, campaign_id: UUID
) -> list[LaunchBlocker]:
    """Every reason the launch button is disabled, by name (SEC-COMP §3).

    Deliberately exhaustive rather than fail-fast: the client fixes them as a list,
    not one 422 at a time.

    Two of §3's conditions were unenforceable before the migrations b8e4c1d70f92 /
    c5a930e6b1d4 gave them somewhere to live: the client's DLT Principal Entity
    registration (+ its Calevate TM link), and the consent provenance of the contact
    list. Both are asked here, by name. Migration d7f2a3c9b410 added the last piece of
    that first bullet — CALEVATE's own telemarketer registration, one global row rather
    than a per-tenant copy — and it is asked here too, as `tm_registration_missing`.

    The rules that also live in the per-dial gate (`compliance.service.check_dispatch`)
    are asked HERE TOO, under the same names: an agent that may not place calls, a
    tenant at its spend cap, an empty prepaid wallet. Leaving them to dial time
    produces the worst possible outcome — a `running` campaign whose every contact is
    claimed, refused, refunded and rescheduled forever. The client watches a campaign
    that says "running" and never calls anyone, and nothing in the UI says why. The
    per-number rules (DNC, calling hours) stay at dial time only: they are per contact
    and per minute, and a campaign launched at 22:00 to dial tomorrow morning is
    correct, not blocked.

    The DLT-entity, consent-provenance, template and number rules are shared verbatim
    with `dispatch_blockers` — same helpers, same names, same wording — because those
    are the §3 conditions that can stop being true while a campaign RUNS, and a launch
    screen that explained one of them differently from the dispatcher's refusal would
    be two gates disagreeing in front of a client.
    """
    blockers: list[LaunchBlocker] = []
    facts = await _campaign_facts(session, campaign_id)

    if facts.status not in STARTABLE:
        blockers.append(LaunchBlocker("status", f"Campaign is {facts.status}, not draft."))
    # F-10: an archived campaign never starts; it is restored first (`campaigns/archive`).
    if (
        await session.execute(
            text("SELECT archived_at IS NOT NULL FROM campaigns WHERE id = :cid"),
            {"cid": campaign_id},
        )
    ).scalar():
        blockers.append(
            LaunchBlocker("campaign_archived", "This campaign is archived. Restore it first.")
        )
    # `agent_missing` / `agent_inbound_only` are the gate's own names for these two —
    # the dispatcher would refuse every single contact with them.
    if facts.agent_deleted:
        blockers.append(
            LaunchBlocker("agent_missing", "The agent this campaign uses has been deleted.")
        )
    else:
        # `_campaign_facts` joins `agents` INNER, so a campaign whose agent row is absent
        # 404s there and never reaches this line: `agent_status` is optional to the type
        # checker and never None here, which is what `str()` is for.
        refusal = launch_refusal_for_agent_status(str(facts.agent_status))
        if refusal is not None:
            blockers.append(refusal)
    if facts.agent_direction == "inbound":
        blockers.append(
            LaunchBlocker(
                "agent_inbound_only",
                "This agent only answers calls; it cannot place them.",
            )
        )
    if not facts.disclosure or not str(facts.disclosure).strip():
        blockers.append(LaunchBlocker("disclosure_missing", "The agent has no disclosure line."))
    # A line of the campaign's own script that would go wrong on every call (a `block`
    # script check, `agents/script_gate`): the same refusal Put it live makes on an edit.
    # Imported here: `agents.script_gate` reaches `campaigns.workspace` through the checks.
    from apps.api.agents import script_gate

    faulted = await script_gate.blocking_findings(session, "campaign", campaign_id)
    if faulted:
        blockers.append(
            LaunchBlocker(
                script_gate.SCRIPT_NEEDS_FIX,
                f"Some lines would go wrong on every call: {script_gate.refusal_reason(faulted)}",
            )
        )
    # AND WHETHER THE ENGINE IS STILL RUNNING THE RULE THAT MAKES IT ANSWER HONESTLY
    # (D-562, D-564). `check_dispatch` refuses every dial on this verdict, and this gate
    # did not ask it — so a campaign against a proven-non-compliant agent LAUNCHED, went
    # `running`, and had every contact claimed, refused, refunded and rescheduled for
    # ever. That is the exact outcome this function's docstring says leaving a dial-time
    # rule out of the launch gate produces, and it is the same argument that already puts
    # the spend cap and the wallet here.
    #
    # NOT a second implementation and not a second sentence: the rule name and the wording
    # come from `truthful_answer_drift_blocker`, so the launch screen and the refused dial
    # say the same thing. It is asked on the AGENT rather than the tenant, unlike its
    # neighbours below, because the verdict is a measurement of one vendor object.
    #
    # It is NOT in `dispatch_blockers`, under that function's own rule: `check_dispatch`
    # already asks it per contact, and asking twice is how two gates start disagreeing.
    # Its own engine agent's verdict and its voice's (D-1003): the campaign dials through the
    # first, and Start republishes it from the second.
    for scope in (None, campaign_id):
        drifted = await truthful_answer_drift_blocker(
            session, tenant_id=tenant_id, agent_id=facts.agent_id, campaign_id=scope
        )
        if drifted is not None:
            blockers.append(LaunchBlocker(*drifted))
            break
    # Room in the client's workspace for the campaign's own engine agent, when it has none
    # yet (D-1003): Start refuses the same way, with the same words. Asked only of a campaign
    # Start would make one for: one that dials through its agent's own takes no setup.
    if await campaign_engine_agent.needs_its_own(session, campaign_id):
        full = await engine_agent_allowance_blocker(
            session, tenant_id=tenant_id, campaign_id=campaign_id
        )
        if full is not None:
            blockers.append(LaunchBlocker(*full))

    # On what consent (SEC-COMP §3, fourth bullet). WHO may dial is KYC and the pledge,
    # below (D-692).
    blockers.extend(_consent_blockers(facts))

    # Tenant-level refusals, in one function the admin health board asks too, so an
    # operator and the client name the same conditions in the same order.
    blockers.extend(
        LaunchBlocker(*blocker)
        for blocker in await account_outbound_blockers(session, tenant_id=tenant_id)
    )

    # WHAT it may say and from WHERE (SEC-COMP §3, bullet two).
    blockers.extend(_channel_blockers(facts))
    # And whether what it says is promotional (D-943); `dispatch_blockers` asks it again
    # every tick, because the agent's live script can change while the campaign runs.
    blockers.extend(await _promotional_script_blockers(session, facts, campaign_id))

    # THE DECLARED CALLING NUMBERS (D-941), with the dial gate's own function and arguments,
    # so a campaign that every dial would refuse is not launched. Not in `dispatch_blockers`:
    # `check_dispatch` asks it per contact. Before the enforcement date it refuses nothing,
    # and the launch screen asks for the declaration instead.
    undeclared = await a2p_dial_blocker(
        session,
        tenant_id=tenant_id,
        agent_id=facts.agent_id,
        trial_call=False,
        own_number_attested=False,
        number_id=facts.number_id,
    )
    # With no number to call from there is none to confirm: the one fix is to get one.
    if undeclared is not None and not any(b.rule in NEEDS_A_NUMBER_RULES for b in blockers):
        blockers.append(LaunchBlocker(*undeclared))

    # SEC-COMP §3, third bullet, NATIONAL half. Refused rather than warned about,
    # because the bullet is a legal claim: a promotional campaign dialled without a
    # preference scrub is exactly the traffic that produces the
    # 5-complaints-in-10-days TSP enforcement §1 records, and hard rule 5 forbids
    # softening a gate condition. Since D-692 no gate asks `tm_registration_missing`, so
    # nothing else refuses a promotional campaign first: this blocker stays red until an
    # operator records a scrub run, which needs the Registered Telemarketer relationship
    # Calevate does not hold, so promotional outbound does not dial at all today. Whether
    # it should is a founder/counsel question (D-692), never a reason to relax this.
    # `transactional` and `service` campaigns are outside it, because a preference does
    # not suppress transactional or service-implicit traffic
    # (`compliance/preference_scrub.py` carries the sources).
    unscrubbed = await national_dnd_blocker(
        session, campaign_id=campaign_id, classification=facts.classification
    )
    if unscrubbed is not None:
        blockers.append(LaunchBlocker(*unscrubbed))

    # Pending AND dialable are different numbers, and the difference is the whole point
    # of this blocker: the scrub launch is about to run marks every DNC-listed contact
    # terminally. Counting raw `pending` rows told the client "you have contacts" and
    # then launched a campaign with `dialable: 0` — a green button over an empty list.
    counts = (
        await session.execute(
            text(
                "SELECT count(*) AS pending, count(*) FILTER (WHERE NOT EXISTS ("
                "  SELECT 1 FROM dnc_list d WHERE d.phone_e164 = cc.phone_e164 "
                "  AND (d.tenant_id = :tid OR d.tenant_id IS NULL)"
                ")) AS dialable "
                "FROM campaign_contacts cc WHERE cc.campaign_id = :cid "
                "AND cc.status = 'pending' AND cc.included"
            ),
            {"cid": campaign_id, "tid": tenant_id},
        )
    ).first()
    pending, dialable = (int(counts[0] or 0), int(counts[1] or 0)) if counts else (0, 0)
    if not pending:
        blockers.append(LaunchBlocker("no_contacts", "The campaign has no dialable contacts."))
    elif not dialable:
        blockers.append(
            LaunchBlocker(
                "all_contacts_dnc",
                "Every number on this list has opted out of calls, so there is nothing "
                "left to dial.",
            )
        )

    return blockers


async def _why_not_launchable(session: AsyncSession, campaign_id: UUID) -> ProblemError:
    """The launch CAS affected no rows. Which of the two facts was it?

    D-65's discriminator, borrowed rather than delegated to (see `launch_campaign`): the
    CAS has already run and written nothing, and this read exists only to name the state
    it found. It cannot reintroduce a read-then-write race because it runs after the
    write and decides nothing but the wording.

    Returns the error rather than raising it, so the caller's `raise` stays visible at
    the call site — the shape `scheduling._why_not_schedulable` already uses.
    """
    status = (
        await session.execute(
            text("SELECT status FROM campaigns WHERE id = :cid"), {"cid": campaign_id}
        )
    ).scalar()
    if status is None:
        # Absent, or another tenant's — RLS makes those the same answer on purpose.
        return ProblemError.not_found("Campaign")
    return InvalidStatusTransitionError("campaign", str(status), "running")


async def put_live_for_start(*, tenant_id: UUID, campaign_id: UUID) -> str | None:
    """Every start's first step, before `launch_campaign`: Start, a scheduled start as it
    fires (`scheduling.claim_slot_at_start`) and Pip's launch all come through here, so each
    asks the same gate and makes the same publish. When the gate passes, the campaign's own
    engine agent is made or brought up to date and read back
    (`engine_agent.put_campaign_live`), in its own committed transaction, so the first dial
    rings what the campaign says now.

    That publish is also what takes a campaign off a test holder: one held in our developer
    workspace for the shared test line is recreated in the client's, and one made in the
    client's for an own-number test (D-1020) is republished as the campaign's live engine
    agent. `launch_campaign` refuses a campaign still holding one outside the client's
    workspace (`_start_not_ready`).

    Nothing is made while the gate would refuse, so a refused start leaves no engine agent
    holding the workspace's allowance; `launch_campaign`'s own gate then names the refusal.
    Returns the engine agent's handle, or None when the gate refuses or the campaign dials
    through its agent's own engine agent."""
    async with tenant_session(tenant_id) as session:
        if await launch_blockers(session, tenant_id=tenant_id, campaign_id=campaign_id):
            return None
    return await campaign_engine_agent.put_campaign_live(
        tenant_id=tenant_id, campaign_id=campaign_id
    )


async def _start_not_ready(
    session: AsyncSession, *, tenant_id: UUID, campaign_id: UUID
) -> LaunchBlocker | None:
    """A campaign about to go `running` still holding an engine agent outside its client's
    workspace: a test holder made in ours for the shared test line, which its start did not
    replace (`put_live_for_start` was refused, or not called). `dial_for` rings whatever a
    running campaign holds, so starting it would call its contacts from our test setup."""
    if not engine_has_workspaces():
        return None
    ref = (
        await session.execute(
            text("SELECT engine_agent_ref FROM campaigns WHERE id = :cid"), {"cid": campaign_id}
        )
    ).scalar_one_or_none()
    if not ref:
        return None
    workspace = await resolve_workspace(session, tenant_id)
    if workspace is None or scope_of(str(ref)) == workspace:
        return None
    return LaunchBlocker(START_NOT_READY_RULE, START_NOT_READY_REASON)


async def launch_campaign(
    session: AsyncSession, *, tenant_id: UUID, campaign_id: UUID
) -> dict[str, Any]:
    """The gate, then the scrub, then the CAS to `running`.

    A stopped campaign (`cancelled`, or `completed`) starts again through this same door
    (founder, 16 Nov 2026: "any stopped campaign can be restarted"): the gate and the scrub
    run again, `launched_at` keeps the first start, and the dispatcher calls only the people
    whose record says so (still `pending`, or with tries left), so it picks up where it
    stopped. A campaign stopped since then is paused, never cancelled (`Stop campaign`).

    Scrub-at-launch marks known-DNC contacts terminally, so the "N contacts will be
    dialled" number the client confirms is true. The per-dial re-check still runs —
    this is UX honesty, not the enforcement.

    **The CAS is NOT `db.transition.transition_status`, and that is a decision rather
    than an oversight (D-65 left this one open).** That helper answers "already in the
    target state" with SUCCESS, which is right for pause/resume and wrong here: launching
    is not idempotent. It scrubs the DNC list, stamps `launched_at`, and both callers
    write a `campaign.launched` row into an append-only ledger and count a start on the
    strength of the return value. A loser that reported success — the tick whose gate read
    happened before the winner committed — would put a SECOND launch in the audit trail
    for one campaign and a phantom start in the dispatch tick's count, which is exactly
    what `tests/campaign_schedule_test.py`'s two-tick test measures.

    What D-65 is actually about is the ERROR NAMING THE STATE IT FOUND, and that part is
    adopted here: `_why_not_launchable` runs the same CAS-first-then-a-write-free-SELECT
    discriminator, so a lost race says `paused`, `cancelled` or `running` instead of the
    place-holder "non-draft" this used to raise, and an id no visible campaign has is a
    404 rather than a 409 asserting a row exists.
    """
    # BEFORE THE GATE READ, so the gate's answer is still true when the CAS below acts on
    # it. `launch_blockers` reads `agents.status` unlocked, and an `archive_agent` that has
    # already counted this campaign as not-yet-running commits between the two — the
    # measured interleaving is `OUTCOME agent='archived' campaign='running'`. The lock is
    # taken here rather than inside `launch_blockers` because that function is also
    # `dispatch_blockers`' neighbour and is called to RENDER a disabled button, and a
    # screen refresh must not take locks on the row an operator is trying to retire.
    await hold_agent_for_campaign_start(session, await _agent_of_campaign(session, campaign_id))
    # And the campaign row, so a contact upload cannot land between the gate and scrub
    # below and the CAS (`add_contacts` reads the status `FOR SHARE`).
    await session.execute(
        text("SELECT 1 FROM campaigns WHERE id = :cid FOR UPDATE"), {"cid": campaign_id}
    )
    blockers = await launch_blockers(session, tenant_id=tenant_id, campaign_id=campaign_id)
    if not blockers:
        # Asked under the row lock above, after the gate: a gate refusal is the owner's
        # list to fix, and this one only means the start's publish did not happen.
        unready = await _start_not_ready(session, tenant_id=tenant_id, campaign_id=campaign_id)
        if unready is not None:
            blockers.append(unready)
    if blockers:
        raise ProblemError(
            kind="business_rule",
            code="campaign_launch_blocked",
            title="Campaign cannot launch",
            detail="One or more launch requirements are not met.",
            fields=[{"field": b.rule, "rule": b.rule, "message": b.reason} for b in blockers],
        )

    scrubbed = await session.execute(
        text(
            "UPDATE campaign_contacts SET status = 'dnc_blocked', updated_at = now() "
            "WHERE campaign_id = :cid AND status = 'pending' AND phone_e164 IN ("
            "  SELECT phone_e164 FROM dnc_list WHERE tenant_id = :tid OR tenant_id IS NULL"
            ")"
        ),
        {"cid": campaign_id, "tid": tenant_id},
    )

    # `dnc_scrubbed_at` is stamped in the SAME statement as the transition, not beside
    # it: SEC-COMP §3 promises a scrub timestamp, and a timestamp written by a second
    # UPDATE would survive a CAS that lost its race and claim a scrub for a launch that
    # never happened. It is the moment the scrub above committed, and it records the
    # TENANT-list half only — the national half's timestamp is the provider's, in
    # `preference_scrub_runs.scrubbed_at`, because the two scrubs are run by different
    # parties at different times and one column could only ever be honest about one.
    result = await session.execute(
        text(
            "UPDATE campaigns SET status = 'running', launched_at = COALESCE(launched_at, now()), "
            "dnc_scrubbed_at = now(), updated_at = now() "
            "WHERE id = :cid AND status = ANY(:startable) AND archived_at IS NULL"
        ),
        {"cid": campaign_id, "startable": list(STARTABLE)},
    )
    if rowcount_of(result) == 0:
        raise await _why_not_launchable(session, campaign_id)
    await integration_events.emit_campaign_status_changed(
        session, campaign_ids=[campaign_id], change="started"
    )

    dialable = (
        await session.execute(
            text(
                "SELECT count(*) FROM campaign_contacts WHERE campaign_id = :cid "
                "AND status = 'pending' AND included"
            ),
            {"cid": campaign_id},
        )
    ).scalar()
    log.info(
        "campaign_launched",
        extra={
            "campaign_id": str(campaign_id),
            "dialable": int(dialable or 0),
            "dnc_scrubbed": rowcount_of(scrubbed),
        },
    )
    return {
        "status": "running",
        "dialable": int(dialable or 0),
        "dnc_scrubbed": rowcount_of(scrubbed),
    }


async def _agent_of_campaign(session: AsyncSession, campaign_id: UUID) -> UUID:
    """This campaign's agent, or a 404 — one read, so the two start paths share a spelling.

    Under RLS a neighbour's campaign reads as absent, which is deliberately the same
    answer `set_campaign_status` and `_campaign_facts` would have given a moment later.
    """
    agent_id = (
        await session.execute(
            text("SELECT agent_id FROM campaigns WHERE id = :cid"), {"cid": campaign_id}
        )
    ).scalar()
    if agent_id is None:
        raise ProblemError.not_found("Campaign")
    return UUID(str(agent_id))


async def assert_agent_still_assignable(session: AsyncSession, *, campaign_id: UUID) -> None:
    """Refuse to put a campaign back on the road behind an ARCHIVED agent (D-440).

    **RESUME STILL HAS NO COMPLIANCE GATE AND THIS IS NOT ONE.** `dispatch_blockers`
    argues at length why a check at the moment of resuming proves nothing about the moment
    it dials: a registrar can withdraw a template, a TSP can pull a header registration,
    and a campaign can sit paused for a week while any of it happens — so the dial-time
    check is the enforcement and a resume-time photograph of the paperwork would be
    theatre. Every one of those facts can become true again by itself.

    AN ARCHIVED AGENT IS THE ONE REFUSAL THAT ARGUMENT DOES NOT COVER, because it cannot.
    `check_dispatch` refuses it CONTACT BY CONTACT: the campaign goes `running`, claims its
    next batch every tick, is refused, refunded and rescheduled — for ever, showing the
    client a campaign that says "running" and calls nobody, with nothing on the screen to
    say why. `agents/lifecycle.archive_agent` refuses to manufacture that state (it will
    not archive an agent a running or scheduled campaign is dialling through) and this is
    the OTHER DOOR into the same room: pause the campaign, archive the agent, press Resume.
    Nothing rings either way — the gate holds, and that is a compliance question this is
    not the answer to — but the client is left holding a campaign nobody can explain.

    Through `assert_assignable` rather than a second read of `agents.status`, so "an
    archived agent is never assignable" keeps one definition: `create_campaign` asks the
    same function the same way, and the client gets the same sentence and the same two
    remedies (restore the agent, or point the campaign at another one).
    """
    agent_id = await _agent_of_campaign(session, campaign_id)
    # The LOCK before the RULE, so the answer is still true when it is given — see
    # `hold_agent_for_campaign_start`. Resume writes `running` exactly as launch does and
    # races an archive exactly as launch does.
    await hold_agent_for_campaign_start(session, agent_id)
    await assert_assignable(session, agent_id)


async def set_campaign_status(
    session: AsyncSession,
    *,
    campaign_id: UUID,
    to_status: str,
    from_statuses: tuple[str, ...],
    auto_pause_reason: str | None = None,
) -> bool:
    """pause/resume/cancel — all the same CAS shape. True when THIS call moved the row.

    The three answers are `db.transition.transition_status`'s, not this function's:
    already-in-`to_status` is a success (False), a different state is a 409 naming the
    state actually found, and an id no visible campaign has is a 404. This used to
    raise `INVALID_STATUS_TRANSITION` for all three at once, so pausing a campaign that
    was already paused — the second click, or the retry of a request whose response was
    lost — was reported as a conflict, and a campaign id from another tenant was
    reported as one too.

    **No compliance gate here, on the resume path or any other, and that is deliberate**
    (see `dispatch_blockers`): a campaign can sit paused for a week, so a gate at THIS
    moment would prove nothing about the moment it dials. The dial-time check is the
    enforcement — `tests/campaign_dispatch_audit_test.py` pins it. This change moves
    only which of the three answers each caller gets; it adds and removes no gate.

    **Every call releases a maintenance window's claim on the campaign**
    (`paused_by_maintenance_id`), including the no-op "already paused" answer. Whoever
    calls this — the client, the copilot, `complaint_spike` — has stated the status they
    want, and the window's end must not overrule it: otherwise a client's Pause, or a
    complaint-spike safety pause taken after a Resume inside the window, is reversed by
    `resume_campaigns_after_maintenance`.

    **A real move also writes `auto_pause_reason`** (D-773): the automatic pauser passes
    its reason, every other caller passes nothing and so clears it. The no-op answer
    leaves it alone, because a second Pause click must not erase why a complaint spike
    stopped the campaign. A complaint-spike pause also clears the previous review, so the
    client has to review the new opt-outs before Resume works again.
    """
    reset_review = (
        ", complaint_reviewed_at = NULL" if auto_pause_reason == "complaint_spike" else ""
    )
    moved = await transition_status(
        session,
        table="campaigns",
        entity="Campaign",
        row_id=campaign_id,
        to_status=to_status,
        from_statuses=from_statuses,
        extra_set=(
            "paused_by_maintenance_id = NULL, paused_by_heal_id = NULL, "
            f"auto_pause_reason = :auto_reason{reset_review}"
        ),
        params={"auto_reason": auto_pause_reason},
    )
    if not moved:
        await session.execute(
            text(
                "UPDATE campaigns SET paused_by_maintenance_id = NULL, paused_by_heal_id = NULL, "
                "updated_at = now() "
                "WHERE id = :id AND (paused_by_maintenance_id IS NOT NULL "
                "OR paused_by_heal_id IS NOT NULL)"
            ),
            {"id": campaign_id},
        )
        return moved
    # The client's CRM hears of the move in the same transaction (D-1049).
    change = integration_events.change_for(to_status, from_statuses)
    if change is not None:
        await integration_events.emit_campaign_status_changed(
            session, campaign_ids=[campaign_id], change=change
        )
    return moved


async def pause_campaigns_for_maintenance(session: AsyncSession, *, window_id: UUID) -> list[UUID]:
    """Stop this tenant's running campaigns for the duration of a maintenance window.

    Returns the campaigns THIS call stopped, so the caller can audit one row each.

    ═══ WHY A SET-BASED CAS RATHER THAN N CALLS TO `set_campaign_status` ═══

    That function is the right instrument for ONE campaign a person pressed a button on:
    it discriminates the three zero-row answers (already there, moved, absent) because a
    person is owed a sentence about the row they named. Here nobody named a row. The
    predicate IS the selection — every campaign of this tenant that is running — and the
    three answers collapse into one uninteresting fact (a campaign that was not running is
    not one we stopped). `WHERE status = 'running'` is the same compare-and-swap guard
    `transition_status` writes; it is applied to a set, in one statement, and `RETURNING`
    names exactly what moved. N round trips per tenant per window edge, on a fleet walk
    that already has a wall-clock budget, would buy nothing.

    ═══ WHY THE MARKER COLUMN, AND WHY IT IS NOT THE STATUS ═══

    The pause itself is ordinary: `campaign_contacts`, attempt counts and the retry ladder
    are untouched, so the resume continues rather than restarting — the founder's "must
    come back where it was". `paused_by_maintenance_id` records WHOSE pause it was, which
    is the one thing the status cannot say: without it the window's end would either
    resume everything paused (restarting campaigns a client paused deliberately, and ones
    `complaint_spike` stopped for a TCCCPR reason) or resume nothing (silently killing
    every campaign it stopped).

    Runs inside the caller's `tenant_session`, so RLS is the scoping and this query
    carries no `tenant_id` predicate of its own (hard rule 1).
    """
    rows = (
        await session.execute(
            text(
                "UPDATE campaigns SET status = 'paused', "
                "paused_by_maintenance_id = :wid, updated_at = now() "
                "WHERE status = 'running' RETURNING id"
            ),
            {"wid": window_id},
        )
    ).all()
    paused = [row[0] for row in rows]
    await integration_events.emit_campaign_status_changed(
        session, campaign_ids=paused, change="paused"
    )
    return paused


async def resume_campaigns_after_maintenance(
    session: AsyncSession, *, window_id: UUID
) -> list[UUID]:
    """Put back exactly the campaigns `pause_campaigns_for_maintenance` stopped.

    Returns the campaigns THIS call restarted — which is not always all of them, and the
    difference is the point of the `CASE`. Between the two edges of a window a client can
    cancel a paused campaign, or complete it, or an operator can; those rows must not be
    dragged back into `running` by our bookkeeping. So the status moves only for a row
    still sitting in `paused`, while the MARKER is cleared unconditionally for every row
    this window owns.

    Clearing it unconditionally is what stops the column becoming history. It answers one
    question — "is this campaign waiting on a maintenance window right now" — and a marker
    left on a cancelled campaign would make the next window's resume sweep look at a row
    it has no business touching. The permanent record of what happened is `audit_log`.
    """
    rows = (
        await session.execute(
            text(
                "UPDATE campaigns SET "
                # An archived campaign stays put (F-10): only Restore, then Resume, wakes it.
                "status = CASE WHEN status = 'paused' AND archived_at IS NULL "
                "  THEN 'running' ELSE status END, "
                "paused_by_maintenance_id = NULL, updated_at = now() "
                "WHERE paused_by_maintenance_id = :wid "
                "RETURNING id, status = 'running' AS resumed"
            ),
            {"wid": window_id},
        )
    ).all()
    resumed = [row[0] for row in rows if row[1]]
    await integration_events.emit_campaign_status_changed(
        session, campaign_ids=resumed, change="resumed", reason="maintenance_ended"
    )
    return resumed


async def register_dlt_template(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    classification: str,
    body: str,
    dlt_ref: str | None,
) -> UUID:
    """Record the voice template the client registered with their DLT registrar.

    Created `submitted`, never `approved`: approval happens at the registrar, and a
    template we mark approved because we typed it in is how a campaign launches under a
    template the operator never actually registered. `set_template_status` is the
    separate, audited step that records what the registrar decided.
    """
    template_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO dlt_templates (id, tenant_id, kind, classification, body, dlt_ref, "
            "status, created_at, updated_at) VALUES (:id, :tid, 'voice', :cls, :body, :ref, "
            "'submitted', now(), now())"
        ),
        {
            "id": template_id,
            "tid": tenant_id,
            "cls": classification,
            "body": body,
            "ref": dlt_ref,
        },
    )
    return template_id


async def set_template_status(
    session: AsyncSession, *, template_id: UUID, status: str, dlt_ref: str | None = None
) -> None:
    """What the registrar decided. `approved` is what unlocks the launch gate, so this
    is an audited admin action, not a field the client can edit."""
    # The same guard `record_dlt_registration` keeps for the PE statuses, for the same
    # reason: the admin route's `Literal` already refuses these, but the DB CHECK is the
    # only other line of defence, and a future caller that skipped the route would turn
    # a typo into an IntegrityError 500 instead of a refusal naming the enum.
    if status not in TEMPLATE_STATUSES:
        raise ProblemError(
            kind="validation",
            code="template_status_invalid",
            title="Unrecognised template status",
            detail=f"A DLT template status must be one of: {', '.join(TEMPLATE_STATUSES)}.",
        )
    result = await session.execute(
        text(
            "UPDATE dlt_templates SET status = :st, "
            "dlt_ref = COALESCE(:ref, dlt_ref), updated_at = now() WHERE id = :id"
        ),
        {"st": status, "ref": dlt_ref, "id": template_id},
    )
    if rowcount_of(result) == 0:
        raise ProblemError.not_found("DLT template")


async def list_campaigns(
    session: AsyncSession,
    *,
    limit: int = 100,
    offset: int = 0,
    status: str | None = None,
    search: str | None = None,
    archived: bool = False,
) -> list[dict[str, Any]]:
    """Newest first, with the two counts the list actually needs — and the one blocker
    the list cannot otherwise see.

    Counting in the query rather than per row: a client with thirty campaigns should
    cost one round trip, and `connected` is the only per-status number worth showing
    before you open one.

    `consent_provenance_blocker` is that round trip's other job. Without it the campaign
    screen knew a row was a `draft` and nothing about its consent, so it had two bad
    options: warn about EVERY draft ("some of these may be blocked"), or run the full
    launch gate once per row to find out. It is DERIVED, and it is named rather than
    boolean, for three reasons:

    - the raw `consent_source` invites `if (consent_source) ok` — which renders a
      purchased list, the one answer the gate refuses outright, as answered and fine;
    - a boolean collapses two states with DIFFERENT remedies into one. "Nobody has said
      yet" is answerable by the client in the provenance form; "this list was bought" is
      a policy refusal no form can clear. A list that shows the same badge for both
      sends half its clicks to a form that cannot help;
    - the values are the launch gate's OWN rule names, so the list links to the same
      wording `/launch-check` renders. A third vocabulary for the same fact is how two
      screens start disagreeing in front of a client.

    NULL for anything past `draft`/`scheduled`, and that is not a shortcut: provenance
    is answerable only while a campaign is a draft (`declare_consent_provenance`), so
    flagging a running campaign that predates the columns would put a to-do on the list
    with no way to do it.
    """
    params: dict[str, Any] = {
        "refused": list(REFUSED_CONSENT_SOURCES),
        "limit": limit,
        "offset": offset,
    }
    where = _list_where(params, status=status, search=search, archived=archived)
    rows = (
        await session.execute(
            text(
                "SELECT c.id, c.name, c.classification, c.status, c.launched_at, c.created_at, "
                "  count(cc.id) AS contacts, "
                "  count(cc.id) FILTER (WHERE cc.status = 'connected') AS connected, "
                "  CASE WHEN c.status IN ('draft', 'scheduled') THEN CASE "
                "    WHEN c.consent_source IS NULL THEN 'consent_provenance_missing' "
                "    WHEN c.consent_source = ANY(:refused) THEN 'consent_source_refused' "
                "  END END AS consent_provenance_blocker, "
                f"  {PAUSE_REASON_SQL} AS pause_reason, c.archived_at "
                "FROM campaigns c LEFT JOIN campaign_contacts cc ON cc.campaign_id = c.id "
                f"{where} "
                # `id` breaks ties so OFFSET pages are a total order.
                "GROUP BY c.id ORDER BY c.created_at DESC, c.id DESC LIMIT :limit OFFSET :offset"
            ),
            params,
        )
    ).all()
    return [
        {
            "id": r[0],
            "name": r[1],
            "classification": r[2],
            "status": r[3],
            "launched_at": r[4],
            "created_at": r[5],
            "contacts": int(r[6] or 0),
            "connected": int(r[7] or 0),
            "consent_provenance_blocker": r[8],
            "pause_reason": r[9],
            "archived_at": r[10],
        }
        for r in rows
    ]


async def with_launch_blockers(
    session: AsyncSession, rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Each not-yet-launched row with `launch_blockers`: how many things the launch gate
    names for it (L3-07), from `launch_blockers` itself so the list and the campaign's own
    page cannot disagree. None for a campaign past launch, which has no gate to pass.

    The gate runs once per draft on the page, which `list_campaigns` declines to do for
    its own callers (the dashboard and Pip read every campaign). The Campaigns screen
    pages at most 100, drafts are a small share of them, and a list that shows a draft as
    fine while its page lists five blockers is the defect this exists to close.
    """
    tenant_id = await session_tenant(session)
    out: list[dict[str, Any]] = []
    for row in rows:
        count: int | None = None
        if row["status"] in ("draft", "scheduled") and row.get("archived_at") is None:
            try:
                found = await launch_blockers(session, tenant_id=tenant_id, campaign_id=row["id"])
            except ProblemError:
                # Its agent row is gone (`_campaign_facts` 404s): the row shows no count and
                # its own page says why. The list must still load.
                log.warning("campaign_list_gate_unreadable", extra={"campaign_id": str(row["id"])})
            else:
                count = len(found)
        out.append({**row, "launch_blockers": count})
    return out


def _list_where(
    params: dict[str, Any], *, status: str | None, search: str | None, archived: bool = False
) -> str:
    """The campaign list's filter, shared by the page and its counts. Archived campaigns
    (F-10) are their own list: the default list never shows them."""
    clauses: list[str] = ["c.archived_at IS NOT NULL" if archived else "c.archived_at IS NULL"]
    if status is not None:
        clauses.append("c.status = :status")
        params["status"] = status
    if search:
        clauses.append("c.name ILIKE :search")
        params["search"] = contains_pattern(search)
    return f"WHERE {' AND '.join(clauses)}" if clauses else ""


async def archived_count(session: AsyncSession, *, search: str | None) -> int:
    """How many campaigns are archived, under the same search: the "Archived" filter's count."""
    params: dict[str, Any] = {}
    where = _list_where(params, status=None, search=search, archived=True)
    return int(
        (await session.execute(text(f"SELECT count(*) FROM campaigns c {where}"), params)).scalar()
        or 0
    )


async def campaign_status_counts(
    session: AsyncSession, *, search: str | None, archived: bool = False
) -> dict[str, int]:
    """How many campaigns are in each status, under the same search as the list.

    Never narrowed by the status filter, so every status tab can show its number.
    """
    params: dict[str, Any] = {}
    where = _list_where(params, status=None, search=search, archived=archived)
    rows = (
        await session.execute(
            text(f"SELECT c.status, count(*) FROM campaigns c {where} GROUP BY c.status"), params
        )
    ).all()
    counts = dict.fromkeys(CAMPAIGN_STATUSES, 0)
    for name, count in rows:
        counts[str(name)] = int(count)
    return counts


async def campaign_progress(session: AsyncSession, campaign_id: UUID) -> dict[str, Any]:
    """Live progress, plus the pending start if there is one.

    The schedule fields are read from `campaigns.schedule` here rather than through a
    second endpoint, because a screen that shows "scheduled" without saying WHEN — or
    without saying that the last attempt to start was refused — is a state, which §52
    says a screen may not stop at. The two one-time fields are extracted in SQL by key
    rather than handing the whole JSONB to the response model, because a response model
    is an output WHITELIST (BACKEND-PATTERNS §1).

    A REPEAT is read whatever the status, and that asymmetry is deliberate: a one-time
    start is spent the moment it fires (hence the `status = 'scheduled'` guard, so a
    running campaign does not advertise a start that already happened), while a repeat
    outlives every occurrence — a campaign dialling right now still has a next Tuesday,
    and the screen has to be able to say so and offer the stop button.
    `scheduling.describe_recurrence` does the reading, so the JSON shape keeps one owner.
    """
    # Imported here, not at module scope: `scheduling` imports `launch_campaign` from
    # this module (the gate lives on one side of that seam and the column's meaning on
    # the other), so a top-level import would close the cycle.
    from apps.api.campaigns.scheduling import describe_recurrence

    # A `pending` row with attempts is a person already tried and waiting for another go;
    # `pending` alone cannot tell that apart from someone never called, and the campaign
    # screen's progress steps ("calling everyone once", then "trying again") need both.
    # A waiting person the owner switched off or left out is never dialled, so they are not
    # "still to be called" nor "waiting for another try": one never tried is not on the list
    # the campaign calls at all, and one tried already is counted as `switched_off`.
    rows = (
        await session.execute(
            text(
                "SELECT CASE WHEN status = 'pending' AND NOT included THEN 'switched_off' "
                "  ELSE status END AS bucket, count(*), count(*) FILTER (WHERE attempts > 0), "
                "  min(next_attempt_at) FILTER (WHERE attempts > 0) "
                "FROM campaign_contacts WHERE campaign_id = :cid "
                "  AND (included OR status <> 'pending' OR attempts > 0) GROUP BY bucket"
            ),
            {"cid": campaign_id},
        )
    ).all()
    counts = {str(r[0]): int(r[1]) for r in rows}
    waiting = next((r for r in rows if r[0] == "pending"), None)
    about = (
        await session.execute(
            text(
                "SELECT c.id, c.name, c.classification, c.agent_id, a.name, c.number_id, "
                "  c.consent_source, c.consent_collected_at, c.created_at, c.retry_policy, "
                f"  {PAUSE_REASON_SQL}, c.complaint_reviewed_at, c.tenant_id, a.status, "
                "  c.purpose, c.goal, c.archived_at, c.archived_by_realm, c.archive_reason "
                "FROM campaigns c JOIN agents a ON a.id = c.agent_id WHERE c.id = :cid"
            ),
            {"cid": campaign_id},
        )
    ).first()
    if about is None:
        raise ProblemError.not_found("Campaign")
    tenant_id = UUID(str(about[12]))
    campaign = (
        await session.execute(
            text(
                # EVERY column is `c.`-qualified since the join arrived, and that is not
                # tidiness: `phone_numbers` has a `status` of its own, so a bare `status`
                # here would be ambiguous — and had it not been, an unqualified name would
                # be one schema change away from silently answering about the number.
                "SELECT c.status, c.launched_at, c.concurrency, "
                # Only while the campaign is still WAITING. `launch_campaign` leaves the
                # column populated on the row it starts (it is the record of why that
                # launch happened, and `_expire` is the only thing that clears it), so an
                # unconditional read would have a running campaign still advertising a
                # start time that has already been honoured.
                "  CASE WHEN c.status = 'scheduled' THEN c.schedule->>'start_at' END, "
                "  CASE WHEN c.status = 'scheduled' THEN c.schedule->'last_blocked'->'rules' END, "
                "  c.schedule, c.dnc_scrubbed_at, "
                # The two facts a launch confirmation has to state and could not read
                # back (P7.4). Both were WRITE-ONLY until now: `calling_hours` and the
                # number were set in the create form, held as local state, and never
                # returned by any endpoint — so the panel that asks a client to authorise
                # ringing N strangers could not tell them WHEN it would ring or WHICH
                # number would appear on the handset. Both are properties of the
                # irreversible act being confirmed.
                "  c.calling_hours, p.e164, c.skip_recent_days, c.calling_days, "
                f"  {effective_hours_sql('c')} "
                # LEFT: `number_id` is nullable and `ON DELETE SET NULL`, so a campaign
                # whose number was released still has to render. NULL means "the platform
                # picks at dial time", which is what the screen must say rather than
                # showing a blank where a number belongs.
                "FROM campaigns c LEFT JOIN phone_numbers p "
                "  ON p.id = c.number_id AND p.tenant_id = c.tenant_id "
                "WHERE c.id = :cid"
            ),
            {"cid": campaign_id},
        )
    ).one()
    blocked_rules = campaign[4]
    # BOTH scrubs, side by side, and that pairing is the point. SEC-COMP §3 certifies a
    # list as scrubbed against the national DND AND the tenant list; until this pair
    # existed, "scrubbed against both" and "scrubbed against one" rendered identically
    # on every screen an operator or a client could reach. `national_dnd` is None when
    # no run has ever been recorded, which is the honest reading of an absent artefact.
    scrub = await read_current_scrub(session, campaign_id=campaign_id)
    status = str(campaign[0])
    not_calling: list[LaunchBlocker] = []
    waiting_for_hours = False
    if status == "running":
        not_calling = await not_calling_reasons(
            session, tenant_id=tenant_id, campaign_id=campaign_id, agent_status=str(about[13])
        )
        now_ist = compliance_clock.ist_now()
        waiting_for_hours = not campaign_hours_open(campaign[11], now_ist)
    pause_reason = about[10]
    return {
        "id": about[0],
        "name": about[1],
        "classification": about[2],
        "agent_id": about[3],
        "agent_name": about[4],
        "purpose": about[14],
        "goal": about[15],
        "archived_at": about[16],
        "archived_by_realm": about[17],
        "archive_reason": about[18],
        "number_id": about[5],
        "consent_source": about[6],
        "consent_collected_at": about[7],
        "created_at": about[8],
        "retry_policy": retry_policy_view(about[9]),
        "pause_reason": pause_reason,
        "complaint_review_required": pause_reason == "complaint_spike" and about[11] is None,
        "complaint_reviewed_at": about[11],
        "not_calling": [{"rule": b.rule, "reason": b.reason} for b in not_calling],
        "waiting_for_calling_hours": waiting_for_hours,
        "effective_concurrency": await effective_concurrency(
            session, tenant_id=tenant_id, slider=int(campaign[2])
        ),
        "status": campaign[0],
        "launched_at": campaign[1],
        "concurrency": campaign[2],
        "contacts": counts,
        "total": sum(counts.values()),
        # The same rule `results.contacts_page` gives `will_retry`: only a campaign that
        # can still dial will try anyone again.
        "retries_waiting": int(waiting[2]) if waiting and status in ("running", "paused") else 0,
        "next_retry_at": waiting[3] if waiting and status in ("running", "paused") else None,
        "scheduled_start_at": campaign[3],
        "schedule_blocked_rules": [str(rule) for rule in blocked_rules] if blocked_rules else [],
        "recurrence": describe_recurrence(campaign[5]),
        "dnc_scrubbed_at": campaign[6],
        "national_dnd_scrub": (
            {
                "provider": scrub.provider,
                "scrub_ref": scrub.scrub_ref,
                "scrubbed_at": scrub.scrubbed_at,
                "expires_at": scrub.expires_at,
                "suppressed_count": scrub.suppressed_count,
                "is_current": scrub.is_current,
            }
            if scrub.recorded
            else None
        ),
        # THE WINDOW, and it is the campaign's own NARROWING or nothing — the platform's
        # 09:00-21:00 IST bound is not restated here. `campaign_window_open` treats a NULL
        # `calling_hours` as "the platform window applies", and a reader that saw the
        # platform hours echoed into this field could not tell a campaign that chose them
        # from one that chose nothing. The screen states the platform bound itself,
        # because it is true of every campaign.
        #
        # Normalised to the two keys `validated_window` writes rather than handed over
        # whole: a response model is an output WHITELIST (BACKEND-PATTERNS §1), and this
        # column is JSONB that a future field would ride out of on its own.
        "calling_hours": (
            {"start": str(campaign[7]["start"]), "end": str(campaign[7]["end"])}
            if isinstance(campaign[7], dict) and {"start", "end"} <= campaign[7].keys()
            else None
        ),
        # The number that will appear on the handset. None when the campaign has none —
        # which the screen must SAY rather than leave blank, because "the platform picks
        # one at dial time" and "we could not read it" are different facts to a client
        # deciding whether to authorise the calls.
        "number_e164": await _calls_from(session, campaign_id=campaign_id, chosen=campaign[8]),
        # The campaign's own days, None when it follows the business's; the business's
        # hours and days beside them, so the screen can say what "the business's" is.
        "calling_days": list(campaign[10]) if campaign[10] is not None else None,
        "business_hours": await business_hours_view(session),
        "skip_recent_days": campaign[9],
        # Only where someone is still to be called: a finished campaign holds nobody.
        "recently_called_waiting": (
            await recently_called_waiting(session, campaign_id=campaign_id, days=int(campaign[9]))
            if campaign[9] is not None and status in ("draft", "scheduled", "running", "paused")
            else 0
        ),
        **(await _people_and_holidays(session, campaign_id)),
    }


async def business_hours_view(session: AsyncSession) -> dict[str, Any]:
    """The business's calling hours and days (Leads & hours), the window a campaign that set
    none of its own calls in."""
    plan = await load_plan(session)
    return {
        "start": plan.hours_start.strftime("%H:%M"),
        "end": plan.hours_end.strftime("%H:%M"),
        "days": list(plan.days),
    }


async def _people_and_holidays(session: AsyncSession, campaign_id: UUID) -> dict[str, Any]:
    """What the "Before it dials" receipt and the When section read beside the counts: who
    is still to be called, who the owner switched off or left out, and the business's
    coming holidays (W6.1, W6.3)."""
    to_call, switched_off, left_out = (
        await session.execute(
            text(
                "SELECT count(*) FILTER (WHERE status = 'pending' AND included), "
                "  count(*) FILTER (WHERE NOT included AND left_out IS NULL), "
                "  count(*) FILTER (WHERE left_out IS NOT NULL) "
                "FROM campaign_contacts WHERE campaign_id = :cid"
            ),
            {"cid": campaign_id},
        )
    ).one()
    today = compliance_clock.ist_now().date()
    holidays = await business_holidays(session)
    return {
        "to_call": int(to_call),
        "switched_off": int(switched_off),
        "left_out": int(left_out),
        "holiday_today": today in holidays,
        "holidays_ahead": [day for day in holidays if day >= today][:HOLIDAYS_SHOWN],
    }


__all__ = [
    "CAMPAIGN_HOLIDAY_RULE",
    "CAMPAIGN_STOPPED_RULE",
    "CAMPAIGN_WINDOW_CLOSED_RULE",
    "CLASSIFICATION_REFUSALS",
    "DEFAULT_RETRY_POLICY",
    "DIALABLE_CAMPAIGN_CLASSIFICATIONS",
    "NO_PROVENANCE_REASON",
    "PAUSE_REASON_SQL",
    "PURCHASED_LIST_REASON",
    "RETRY_GAP_MENU",
    "START_NOT_READY_REASON",
    "START_NOT_READY_RULE",
    "TRANSACTIONAL_CAMPAIGN_REASON",
    "LaunchBlocker",
    "account_outbound_blockers",
    "add_contacts",
    "archived_count",
    "assert_agent_still_assignable",
    "campaign_dialable_now",
    "campaign_hours_open",
    "campaign_progress",
    "campaign_status_counts",
    "campaign_window_open",
    "campaigns_stopped_by_their_number",
    "create_campaign",
    "declare_consent_provenance",
    "dispatch_blockers",
    "effective_concurrency",
    "holiday_today",
    "launch_blockers",
    "launch_campaign",
    "launch_refusal_for_agent_status",
    "list_campaigns",
    "max_concurrency",
    "max_retry_attempts",
    "not_calling_reasons",
    "number_dial_refusal",
    "pause_campaigns_for_maintenance",
    "put_live_for_start",
    "record_dlt_registration",
    "register_dlt_template",
    "resume_campaigns_after_maintenance",
    "retry_gap_choices",
    "retry_policy_view",
    "set_campaign_status",
    "set_template_status",
    "tenant_line_ceiling",
    "validated_concurrency",
    "validated_retry_policy",
    "validated_window",
    "with_launch_blockers",
]
