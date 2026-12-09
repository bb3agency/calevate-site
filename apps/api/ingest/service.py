"""Instant lead callback: webhook-in → lead → compliance gate → outbound (FLOWS §4).

Speed-to-lead is the product claim (form_ts → dial_ts under 60 seconds), but the order
of operations is compliance-first on purpose: a fast call to a number on the DNC list
is not a feature, it is a violation with a timestamp. So the lead row ALWAYS lands —
data first — and the dial happens only if the gate says yes. A blocked dispatch leaves
the lead in `new` with a timeline entry saying exactly which rule blocked it, which is
what the "needs attention" queue (SURFACES §2b) will read in M2. A refusal that only
means "not yet" (busy lines, outside calling hours, a maintenance drain, the platform halt)
books the call as a call-back for the next allowed time instead (D-666).

Mapping: the `mapping` JSONB on `inbound_webhooks` translates the sender's field names
into ours ({"phone": "phone_number", "name": "full_name", …}). Vendors rename fields
without notice; a config row is redeployable per client without a release.

The consent provenance flag (FLOWS §4 step 2) is honored literally: if the config says
`consent_field` and the payload does not affirm it, we take the lead and refuse the
call. The form owner claiming "the form says we may call" is the client's PE
obligation; recording WHAT the payload asserted is ours.

The second half of this file (`# --- provisioning ---`) is where those config rows come
FROM. Until it existed every `inbound_webhooks` row was hand-written SQL by an operator,
which is why the Meta card on the client's own screen had to say "ask us"; the flow
above and the provisioning below share this module because they share the row, and a
create path that drifted from what `load_config` reads is exactly how a lead source
that configures cleanly starts rejecting every delivery.
"""

from __future__ import annotations

import hmac
import json
import re
import secrets
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal
from uuid import UUID

from calevate_shared.calling_window import (
    DEFAULT_WINDOW,
    ist_wall_clock,
    next_window_opening,
    within_window,
)
from calevate_shared.indian_mobile import INDIA_E164_PREFIX, MOBILE_LEADING_DIGITS
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.dial_through import dial_through, hold_for_dial, holder_resolves_sql
from apps.api.agents.service import (
    CLIENT_NUMBER_UNAVAILABLE_RULE,
    DialUnconfirmedError,
    dispatch_call,
)
from apps.api.callbacks.service import RETRY_AFTER, cancel_for_phones
from apps.api.callbacks.service import book as book_callback
from apps.api.compliance import service as compliance_service
from apps.api.compliance.dnc_recall import RECALL_CAUSE_CONSENT, enqueue_dnc_recall
from apps.api.compliance.models import (
    CALLBACK_CONSENT_WITHDRAWN_REASON,
    INQUIRY_CONSENT_WINDOW_DAYS,
)
from apps.api.compliance.platform_dnc import ENGINE_PERSON_REFUSALS
from apps.api.compliance.service import (
    BIG_RED_SWITCH_RULE,
    CALLING_HOURS_RULE,
    MAINTENANCE_DRAIN_RULE,
    PERSON_CONTACT_PACING_RULE,
    PERSON_ON_A_CALL_RULE,
    check_dispatch,
)
from apps.api.core.alerting import alert, record_speed_to_lead
from apps.api.core.errors import ProblemError
from apps.api.core.loadshed import get_platform_status
from apps.api.core.logging import get_logger
from apps.api.db.base import uuid7
from apps.api.db.result import rowcount_of
from apps.api.engine.dial_lines import LINES_BUSY_RULE
from apps.api.engine.outage import ENGINE_DOWN_CODES
from apps.api.engine.vendor_http import NUMBER_DAILY_LIMIT_CODE
from apps.api.follow_ups import runner as follow_up_runner
from apps.api.follow_ups.definition import CallStep, first_step
from apps.api.follow_ups.runner import CallbackRef, LiveFollowUp
from apps.api.ingest import portals
from apps.api.ingest.lead_policy import align, hold_lead, load_plan, when_to_call
from apps.api.ingest.sealed_secret import open_source_secret, seal_source_secret
from apps.api.integrations import events as integration_events
from apps.api.integrations import service as integrations
from apps.api.tenancy.call_lines import CALL_LINES_BUSY_RULE

log = get_logger(__name__)

#: The dial refusals that say the calling account or number had no line, slot or daily
#: allowance free, not that this lead may not be called: the call is booked as a call-back
#: instead of being lost. A number that could not be lent to the agent about to dial is the
#: same kind of moment: the vendor's re-point failed, nothing was sent, and it clears. So is a
#: phone system that could not be reached, or is held for not answering (`engine/outage.py`).
LINE_REFUSALS: frozenset[str] = frozenset(
    {
        LINES_BUSY_RULE,
        CALL_LINES_BUSY_RULE,
        PERSON_ON_A_CALL_RULE,
        NUMBER_DAILY_LIMIT_CODE,
        CLIENT_NUMBER_UNAVAILABLE_RULE,
        *ENGINE_DOWN_CODES,
    }
)

#: Gate refusals about the CLOCK or the whole PLATFORM, never about this person: outside
#: 09:00-21:00 IST, a maintenance drain, the platform halt; and a call with them that is on
#: right now. The call is booked as a call-back for the next moment it may be placed (D-666),
#: and `check_dispatch` runs again when it fires, so DNC, consent and the halt are all
#: re-asked then (hard rule 5).
WINDOW_REFUSALS: frozenset[str] = frozenset(
    {CALLING_HOURS_RULE, MAINTENANCE_DRAIN_RULE, BIG_RED_SWITCH_RULE, PERSON_ON_A_CALL_RULE}
)

#: No live new-lead Follow-up takes this lead's source ("Call new leads" was turned off):
#: the lead is kept and not called (D-940).
NO_FOLLOW_UP_RULE = "follow_up_off"
#: The new-lead Follow-up's `starts_per_hour` is used up: the lead's run starts at its turn.
FOLLOW_UP_TURN_RULE = "follow_up_turn"

#: The lead arrived after hours on a "hold for me" plan and waits for the client (D-716).
HELD_FOR_RELEASE_RULE = "held_for_release"

# E.164-ish: our market is India, but a webhook may carry 10 digits with no prefix.
_INDIA_PREFIX = INDIA_E164_PREFIX
# E.164 proper: a leading +, a non-zero country digit, 8-15 digits in total.
_E164 = re.compile(r"^\+[1-9][0-9]{7,14}$")
# The field names we read a number and a name out of when a source has no mapping
# (docs/WEBHOOKS.md §2.2). They are consumed into their own columns, so they must not
# also be copied into the free-form `data` blob.
_CONSUMED_KEYS = frozenset(
    {"phone", "phone_number", "name", "full_name", "first_name", "last_name", "submitted_at"}
)

# The blocked-rule name for a source that requires form consent and names no consent
# field. Distinct from `no_form_consent` (the question WAS asked and was not affirmed)
# because they are different support tickets: this one is fixed in the lead form, that
# one is the person's own answer and must never be "fixed" at all.
NO_CONSENT_FIELD_RULE = "no_consent_field_configured"

#: How long after a customer's own action a call placed in response to it is still
#: transactional. Amended TCCCPR Regulation 2(bt) defines the class as a non-promotional
#: call made "in response to Customer initiated transaction within thirty minutes of the
#: transaction". (REPORTED — a research agent's reading of the Second Amendment
#: Regulations 2025, founder-relayed;
#: `docs/evidence/number-series-inbound-vs-outbound-2026-09-13.md` §3.1. `trai.gov.in` is
#: egress-blocked from this container, so nobody here has opened the gazette text.)
TRANSACTIONAL_WINDOW = timedelta(minutes=30)

#: Our name for the instant the customer acted. A source spells it however it likes and
#: maps it here, which is why no vendor's own field name appears in this module.
SUBMITTED_AT_KEY = "submitted_at"

# WHY THIS PATH NEEDS THE WINDOW AND A CAMPAIGN CANNOT HAVE ONE.
#
# This is the only dial path whose legal ground is the clock: there is no campaign behind
# it, no DLT template of its own and no series check — what makes ringing this person
# lawful is that they themselves asked for it moments ago. A delivery that arrives late
# still looks identical on the wire, so without this check a webhook RETRY or a source's
# BACKFILL dials a cold list hours after the fact under a ground that expired, and every
# metric we keep would report it as a lead answered in two seconds.
#
# We keep the lead and refuse the call, as every other refusal in this flow does: the
# person's enquiry is real and belongs in the CRM; what lapsed is the permission to
# telephone them about it without the paperwork an ordinary outbound call needs.
STALE_SUBMISSION_RULE = "outside_transactional_window"


def _indian_length(national: str) -> bool:
    """Ten digits, mobile or landline; toll-free and shared-cost numbers (1800, 1860) have
    eleven, and no other Indian number opens with 1 past ten."""
    return len(national) == 10 or (len(national) == 11 and national.startswith("1"))


def normalize_phone(raw: str) -> str | None:
    """Best-effort E.164. Returns None rather than guessing a country: dialling a
    wrong-country number because we assumed a prefix is worse than dropping the lead
    into the needs-attention queue.

    WHAT IT ACCEPTS: an explicit `+` (the sender named a country, we take their word for
    it but not their typos, so an Indian number must have an Indian number's length); a bare
    ten-digit Indian mobile; the same ten digits behind India's `0` trunk prefix; `91` + ten,
    and the same behind the `00` a phone dials for `+`. Everything else is None.

    The other half of that promise is that what we DO return is dialable. Keeping every
    `+` in the string and then length-checking the result accepted `++91…` and
    `+91+98…` as phone numbers and wrote them to `phone_e164`, so the final `_E164`
    check is not belt-and-braces — it is the thing that makes the return type honest.
    """
    text = raw.strip()
    # A `+` is a country-code marker, and E.164 has exactly one, at the front. Anything
    # else is a malformed number, not a number we should clean up and dial.
    if text.count("+") > 1 or ("+" in text and not text.startswith("+")):
        return None
    # Any script's decimal digits, written as ASCII. A Telugu or Devanagari keyboard can
    # emit its own digits, and `isdigit()` alone kept them as they were: `\d` matches them
    # too, so `+91` + Telugu digits was stored as a valid number that never equals the
    # same number typed in ASCII, and a DNC entry in one form did not suppress a lead in
    # the other.
    digits = "".join(str(unicodedata.decimal(c)) for c in text if c.isdecimal())

    if len(digits) == 13 and digits.startswith("910") and digits[3] in MOBILE_LEADING_DIGITS:
        # `+91 (0) 98765 43210`: the country code AND the trunk prefix, a common way an
        # Indian business card prints a mobile. Kept whole it is `+9109876543210`, which
        # passes the E.164 shape, rings nobody, and as a do-not-call entry never matches
        # the person's real number. The `0` is dropped for the national form's reason.
        candidate: str | None = _INDIA_PREFIX + digits[3:]
    elif text.startswith("+"):
        # The sender named a country; we take their word for it but not their typos.
        candidate = "+" + digits if 10 <= len(digits) <= 15 else None
        if digits.startswith("91") and not _indian_length(digits[2:]):
            # One digit short or long rings nobody, and as a do-not-call entry it protects
            # nobody: counted with the numbers that could not be read, so it gets corrected.
            candidate = None
    elif len(digits) == 10 and digits[0] in MOBILE_LEADING_DIGITS:
        candidate = _INDIA_PREFIX + digits
    elif len(digits) == 11 and digits[0] == "0" and digits[1] in MOBILE_LEADING_DIGITS:
        # `0` + a ten-digit mobile is the STANDARD INDIAN NATIONAL-DIALLING form and one
        # of the two ways an Indian actually writes their number down — the trunk prefix
        # you dial from a landline, printed on business cards and typed into web forms.
        # It matched nothing here and returned None, which is not a harmless drop: the
        # DNC path counts an unreadable number as `malformed` and does NOT suppress it
        # (`compliance/dnc.py`), so a client who pasted `09876543210` to stop us calling
        # a customer got a "1 malformed" count and a number that stayed dialable.
        #
        # THE TRUNK PREFIX IS NOT PART OF THE NUMBER, which is why it is dropped rather
        # than kept: E.164 is the international form and `0` has no place in it.
        #
        # AND THIS (WITH `+91 (0)` ABOVE) IS THE ONLY COUNTRY-SPECIFIC WIDENING. It rests on the
        # same premise the ten-digit arm above already rests on — that a number with no
        # country code, in an Indian domestic shape, is Indian — and that premise is
        # explicit product scope rather than an assumption: `compliance/service.py`'s
        # `INDIA_E164_PREFIX` freeze refuses every non-`+91` destination at the dial gate
        # (LEGAL-OPS-PLAYBOOK §14/§18: no foreign clients, no US/EU/UK outbound). Nothing
        # else loosens: a shape this function does not recognise still returns None,
        # because refusing beats guessing a country.
        candidate = _INDIA_PREFIX + digits[1:]
    elif len(digits) == 12 and digits.startswith("91"):
        candidate = "+" + digits
    elif len(digits) == 14 and digits.startswith("0091"):
        candidate = "+" + digits[2:]
    else:
        candidate = None
    return candidate if candidate and _E164.match(candidate) else None


@dataclass(frozen=True, slots=True)
class IngestConfig:
    id: UUID
    tenant_id: UUID
    agent_id: UUID | None
    source: str
    mapping: dict[str, Any]
    secret_ref: str
    # The secret this one replaced, and the instant it stops counting. Both NULL outside
    # a rotation window; the DB constraint keeps them in step (migration a1c7d4e93b02).
    previous_secret_ref: str | None = None
    previous_secret_expires_at: datetime | None = None
    #: What a submission is (D-943, `compliance.models.LEAD_CONSENT_BASES`).
    consent_basis: str = "inquiry"

    def accepted_secrets(self, *, now: datetime | None = None) -> tuple[str, ...]:
        """Every credential this endpoint honours right now, current one first.

        Rotation is a cutover, not an instant: the secret lives in a form vendor's
        settings screen, a Zapier action or a Meta app, and the window between our
        UPDATE and the client finishing the paste is a window in which submissions
        arrive signed with the old value. Answering 401 there loses enquiries, which is
        the one thing the ingest path exists not to do — so the retiring secret keeps
        verifying until `previous_secret_expires_at`, the way every webhook platform
        that has thought about it does (Stripe's rolled endpoint secrets carry an
        explicit expiry: https://docs.stripe.com/webhooks#roll-endpoint-secrets).

        Bounded on purpose, and bounded by DATA rather than by an operator's memory:
        nothing renews the window, so a rotation always ends with one live secret. A
        rotation with zero grace returns exactly one entry from the first request on,
        which is what a leaked secret needs.
        """
        live: list[str] = [self.secret_ref] if self.secret_ref else []
        expires = self.previous_secret_expires_at
        retiring = self.previous_secret_ref
        if retiring and expires is not None and (now or datetime.now(UTC)) < expires:
            live.append(retiring)
        return tuple(live)


async def load_config(session: AsyncSession, webhook_id: UUID) -> IngestConfig | None:
    row = (
        await session.execute(
            text(
                "SELECT id, tenant_id, agent_id, source, mapping, secret_ref, "
                "previous_secret_ref, previous_secret_expires_at, consent_basis "
                "FROM inbound_webhooks WHERE id = :wid AND active"
            ),
            {"wid": webhook_id},
        )
    ).first()
    if row is None:
        return None
    # Opened here, once, so every verifier below compares the secret itself (D-735).
    secret = open_source_secret(row[5], tenant_id=row[1], webhook_id=row[0])
    return IngestConfig(
        id=row[0],
        tenant_id=row[1],
        agent_id=row[2],
        source=row[3],
        mapping=row[4] or {},
        secret_ref=secret or "",
        previous_secret_ref=open_source_secret(row[6], tenant_id=row[1], webhook_id=row[0]),
        previous_secret_expires_at=row[7],
        consent_basis=str(row[8]),
    )


def verify_ingest_secret(config: IngestConfig, presented: str | None) -> bool:
    """v1: `secret_ref` holds a per-endpoint shared secret compared in constant time.

    Honestly named as the interim it is: SEC-COMP §5 wants secrets in the manager and
    `secret_ref` as a REFERENCE, and Meta signs payloads properly (X-Hub-Signature-256)
    — both land when the secrets manager is wired at deploy time (DEPLOYMENT §6). The
    shape (per-endpoint secret, constant-time compare, 401 on mismatch) is already the
    final shape; only where the secret LIVES changes.

    Since rotation shipped there can be TWO live credentials during the grace window
    (`accepted_secrets`). Every candidate is compared — no early `return True` on the
    first match — so the work this function does depends on the endpoint's rotation
    state and not on which secret the caller happened to present.
    """
    if not presented:
        return False
    # Encoded first: `compare_digest` RAISES TypeError on a `str` with any non-ASCII
    # character, and header values arrive latin-1-decoded — so one accented byte in the
    # header turned a 401 into an unhandled 500 on the never-shed surface.
    offered = presented.encode("utf-8")
    matched = False
    for candidate in config.accepted_secrets():
        matched |= hmac.compare_digest(candidate.encode("utf-8"), offered)
    return matched


def lead_data(mapped: dict[str, Any], *, phone_e164: str) -> dict[str, Any]:
    """The free-form half of a lead row: everything the sender told us that is not
    already a column of its own.

    The number has its own COLUMN (`leads.phone_e164`), which is what every reader —
    the list, the detail, the export, the column chooser, the dial gate — is keyed on.
    A second copy inside `data` is a second answer to "what is this lead's number": the
    extraction schema never declared it, so it arrives as an undeclared facet value and
    an unlabelled export cell, and it does not move when the column beside it is
    corrected. That is the live shape for a source with no mapping, where the payload is
    taken as-is and the number arrives under `phone_number` rather than `phone`.

    So: drop the keys we consumed, and drop any other value that IS this lead's number
    however the sender spelled it. One column holds it, and only that column.
    """
    kept: dict[str, Any] = {}
    for key, value in mapped.items():
        if key in _CONSUMED_KEYS:
            continue
        if isinstance(value, str) and normalize_phone(value) == phone_e164:
            continue
        kept[key] = value
    return kept


def lead_name(mapped: dict[str, Any]) -> str | None:
    """The person's name from a form's fields: `name`, else `full_name` (Meta's own field
    and many web forms'), else a first name; a separate last name is joined on. Forms split
    the name differently, so no single key is the name for every source."""

    def text_of(key: str) -> str:
        return " ".join(str(mapped.get(key) or "").split())

    name = text_of("name") or text_of("full_name") or text_of("first_name")
    last = text_of("last_name")
    if last and last.casefold() not in name.casefold():
        name = f"{name} {last}".strip()
    return name or None


def apply_mapping(mapping: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """Sender's field names → ours. Only mapped fields survive: an unmapped field is
    unknown data from an external party, and it does not belong in a lead row."""
    fields: dict[str, Any] = {}
    for ours, theirs in mapping.items():
        if isinstance(theirs, str) and theirs in payload:
            fields[ours] = payload[theirs]
    return fields


def submission_instant(mapped: dict[str, Any], payload: dict[str, Any]) -> datetime | None:
    """When the customer acted, if the source told us in a form we can trust.

    Returns None for "not stated, or stated in a way we refuse to interpret" — which
    leaves the window unenforced for that delivery rather than guessing at it.

    A timestamp with NO UTC OFFSET is the case worth naming, because the tempting fix is
    wrong in both directions. Assume UTC and an Indian form sending local wall-clock time
    reads 5h30m stale, so every legitimate lead is refused; assume IST and a source that
    really does send UTC gets a window five and a half hours wide. There is no third
    reading available from the string itself, so an un-offset timestamp is treated as
    absent and the delivery proceeds on the behaviour it had before this check existed.
    """
    raw = mapped.get(SUBMITTED_AT_KEY, payload.get(SUBMITTED_AT_KEY))
    if raw is None:
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        # Epoch seconds are unambiguous: the value names an instant, not a wall clock.
        try:
            return datetime.fromtimestamp(float(raw), UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = datetime.fromisoformat(raw.strip())
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def submission_is_stale(submitted: datetime | None, *, received_at: float) -> bool:
    """Has the transactional window closed on this delivery?

    Measured against the instant WE received it rather than `now()`, so a lead does not
    become stale because our own queue was slow — the delay we are detecting is the
    sender's, and holding them to our latency would refuse leads that arrived in time.

    A timestamp in the FUTURE is the sender's clock running fast, and is treated as not
    stale. The alternative — refusing it — turns a skewed clock on the client's own web
    form into a silent outage on the path that matters most to them, to close a gap that
    only a client forging timestamps against their own interest could use.
    """
    if submitted is None:
        return False
    return datetime.fromtimestamp(received_at, UTC) - submitted > TRANSACTIONAL_WINDOW


# --- who calls a new lead ---------------------------------------------------------------

#: Why an agent calls a new lead, in the order `new_lead_caller` tries them.
CallerChoice = Literal["follow_up", "source", "account"]

#: An agent a new lead's call can be placed through (D-1019): not deleted, and either holding
#: its own engine agent or ready with a live inbound line in its voice
#: (`dial_through.holder_resolves_sql`). A new lead has no campaign yet, so those are the two.
_PUBLISHED_AGENT: Final = (
    f"deleted_at IS NULL AND archived_at IS NULL AND {holder_resolves_sql('agents')}"
)


@dataclass(frozen=True, slots=True)
class NewLeadCaller:
    #: The published agent that calls; None when none can.
    agent_id: UUID | None
    chosen_by: CallerChoice | None
    #: The Follow-up or the source named an agent, published or not: what tells
    #: `agent_not_published` from `ingest_no_agent` when nobody can call.
    named: bool


def first_call_step(follow_up: LiveFollowUp | None) -> CallStep | None:
    """The Follow-up's first step when it is a call: the call a new lead gets at once."""
    first = first_step(follow_up.steps) if follow_up is not None else None
    return first if isinstance(first, CallStep) else None


async def account_calling_agent(session: AsyncSession) -> UUID | None:
    """The account's oldest published agent that places calls."""
    value = (
        await session.execute(
            text(
                f"SELECT id FROM agents WHERE {_PUBLISHED_AGENT} AND direction <> 'inbound' "
                "ORDER BY created_at, id LIMIT 1"
            )
        )
    ).scalar()
    return None if value is None else UUID(str(value))


async def new_lead_caller(
    session: AsyncSession,
    *,
    step_agent_id: UUID | None,
    source_agent_id: UUID | None,
    account_agent_id: UUID | None,
) -> NewLeadCaller:
    """Who calls a new lead: the first PUBLISHED agent of

    1. the one the new-lead Follow-up's call step names. "Call new leads" is where a client
       chooses who calls new leads (D-940), and nothing else sets it;
    2. the one the lead source was set up with, for sources made before that choice moved to
       the Follow-up. No screen, route or Pip action sets a source's agent any more;
    3. the account's oldest calling agent (`account_calling_agent`), so a step left on "the
       lead's own agent" still has someone to call with.

    A named agent that is not published (a draft, or archived since it was chosen) is passed
    over rather than losing the lead, so an agent made for "Call new leads instantly" takes
    over the moment it is published."""
    named: list[tuple[UUID, CallerChoice]] = []
    if step_agent_id is not None:
        named.append((step_agent_id, "follow_up"))
    if source_agent_id is not None:
        named.append((source_agent_id, "source"))
    if named:
        rows = await session.execute(
            text(f"SELECT id FROM agents WHERE id = ANY(:ids) AND {_PUBLISHED_AGENT}"),
            {"ids": [agent for agent, _ in named]},
        )
        published = {UUID(str(row[0])) for row in rows.all()}
        for agent, chosen_by in named:
            if agent in published:
                return NewLeadCaller(agent_id=agent, chosen_by=chosen_by, named=True)
    if account_agent_id is not None:
        return NewLeadCaller(agent_id=account_agent_id, chosen_by="account", named=bool(named))
    return NewLeadCaller(agent_id=None, chosen_by=None, named=bool(named))


@dataclass(frozen=True, slots=True)
class SourceCaller:
    """Who calls one lead source's new leads, as its row on the Lead sources screen says."""

    caller: NewLeadCaller
    agent_name: str | None
    #: A new lead from this source starts a Follow-up. False: it is kept and not called.
    called: bool
    #: Where the client changes it: the Follow-up its leads start, else "Call new leads".
    follow_up_id: UUID | None
    follow_up_name: str | None


async def source_callers(
    session: AsyncSession, sources: list[LeadSourceSummary]
) -> dict[UUID, SourceCaller]:
    """`ingest_lead`'s answer for a lead from each source arriving now, read without writing:
    an account that never had "Call new leads" is given it on its first lead
    (`runner.new_lead_follow_up`), so here it counts as on with the default step."""
    if not sources:
        return {}
    live = await follow_up_runner.live_follow_ups(session, "new_lead")
    standing = (
        await session.execute(
            text("SELECT id, name FROM follow_ups WHERE starter = 'call_new_leads' LIMIT 1")
        )
    ).first()
    names: dict[UUID, str] = {}
    if live:
        rows = await session.execute(
            text("SELECT id, name FROM follow_ups WHERE id = ANY(:ids)"),
            {"ids": [f.id for f in live]},
        )
        names = {UUID(str(row[0])): str(row[1]) for row in rows.all()}
    account_agent = await account_calling_agent(session)
    found: dict[UUID, tuple[NewLeadCaller, bool, UUID | None, str | None]] = {}
    for source in sources:
        follow_up = follow_up_runner.matching_new_lead_follow_up(live, source.id)
        step = first_call_step(follow_up)
        caller = await new_lead_caller(
            session,
            step_agent_id=step.agent_id if step is not None else None,
            source_agent_id=source.agent_id,
            account_agent_id=account_agent,
        )
        if follow_up is not None:
            found[source.id] = (caller, True, follow_up.id, names.get(follow_up.id))
        elif standing is not None:
            found[source.id] = (caller, False, UUID(str(standing[0])), str(standing[1]))
        else:
            found[source.id] = (caller, not live, None, None)
    agent_ids = {c.agent_id for c, *_ in found.values() if c.agent_id is not None}
    agent_names: dict[UUID, str] = {}
    if agent_ids:
        rows = await session.execute(
            text("SELECT id, name FROM agents WHERE id = ANY(:ids)"), {"ids": list(agent_ids)}
        )
        agent_names = {UUID(str(row[0])): str(row[1]) for row in rows.all()}
    return {
        source_id: SourceCaller(
            caller=caller,
            agent_name=agent_names.get(caller.agent_id) if caller.agent_id else None,
            called=called,
            follow_up_id=follow_up_id,
            follow_up_name=follow_up_name,
        )
        for source_id, (caller, called, follow_up_id, follow_up_name) in found.items()
    }


async def ingest_lead(
    session: AsyncSession,
    *,
    config: IngestConfig,
    payload: dict[str, Any],
    received_at: float,
    require_form_consent: bool = False,
    provenance: dict[str, Any] | None = None,
    agent_allowed: Callable[[UUID], None] | None = None,
) -> dict[str, Any]:
    """The whole flow, one transaction: lead row always, dial only if lawful.

    `agent_allowed` is asked of the agent that will call, once `new_lead_caller` has chosen
    it and before the lead row, and raises to refuse it. A public API key bound to agents
    passes its binding here: the source's own agent is only the second choice, so checking
    it at the door would let a bound key's lead be called by any agent.

    `require_form_consent` flips the default for sources where **the arrival of a
    record is not itself an assertion that the person may be telephoned**. On the
    shared-secret path the client's own system POSTs us a lead it decided to send, so
    a missing `consent_field` means "this client has not configured that question" and
    the dial proceeds. A Meta Lead Ads fill is not that: the person handed their number
    to Meta inside an ad unit, and reading it as permission for a voice agent to ring
    them is exactly the assumed consent hard rule 5 and DPDP §6 forbid. With this set,
    a source that names no consent field keeps the lead and refuses the call.

    `provenance` is OUR record of where the lead came from, merged into `leads.data`
    alongside the mapped fields. It bypasses the mapping on purpose — `apply_mapping`
    drops unmapped keys because an unmapped key is unknown data from an external party,
    and this is not that: it is what we know, and no client should have to map it to
    keep it. Ids only; nothing here may carry an answer.
    """
    mapped = apply_mapping(config.mapping, payload) if config.mapping else dict(payload)

    raw_phone = str(mapped.get("phone") or mapped.get("phone_number") or "")
    phone = normalize_phone(raw_phone) if raw_phone else None
    if phone is None:
        # No number, no lead — there is nothing to call and nothing to key on.
        raise ProblemError(
            kind="validation",
            code="ingest_no_phone",
            title="No usable phone number",
            detail="This lead did not include a phone number we could dial.",
            fields=[{"field": "phone", "rule": "required", "message": "missing or malformed"}],
        )
    name = lead_name(mapped)

    # Which agent calls is `new_lead_caller`'s order; the wait and retries are the Follow-up's
    # call step (D-940); the calling hours, days, holidays and after-hours choice stay the
    # account's.
    follow_up = await follow_up_runner.new_lead_follow_up(session, source_id=config.id)
    call_step = first_call_step(follow_up)
    hours = await load_plan(session)
    plan = (
        follow_up_runner.call_plan(hours, call_step, call_step.agent_id)
        if call_step is not None
        else hours
    )
    caller = await new_lead_caller(
        session,
        step_agent_id=call_step.agent_id if call_step is not None else None,
        source_agent_id=config.agent_id,
        account_agent_id=await account_calling_agent(session),
    )
    if caller.agent_id is None and not caller.named:
        raise ProblemError.business_rule(
            "ingest_no_agent",
            "No agent calls new leads yet.",
            remediation="Choose an agent in Call new leads, under Follow-ups.",
        )

    # THE SAME REFUSAL `dispatch_call` ALREADY MAKES, MOVED IN FRONT OF THE INSERT.
    #
    # It is not a new rule and not a new error code: an unpublished agent could never
    # be dialled, and step 4 below has always raised `agent_not_published` for it. What
    # was new was WHERE it landed. Raising it after the lead row meant the outcome
    # depended on which exit the request took: on the dial path the ProblemError rolled
    # the whole transaction back and the lead vanished, while on the two early returns
    # (consent provenance, compliance gate) the request succeeded and the lead was KEPT.
    # One misconfiguration, two opposite answers, and the surviving half was the half
    # nothing could ever delete.
    #
    # Why "nothing could ever delete": `apps/workers/retention.py::_due_tenants` resolves
    # its worklist from `engine_agent_routes`, the global bridge, because a cross-tenant
    # resolution must not need the admin role (hard rule 1). `publish_agent` writes that
    # route in the same transaction as `agents.engine_agent_ref`, and `publish_line` writes
    # a live line's route in the same transaction as `inbound_lines.engine_agent_ref`, so
    # the two arms checked here (`_PUBLISHED_AGENT`) and the rows the sweep reads are one
    # fact. A tenant with neither is therefore in no worklist, and a lead it kept ages
    # forever — personal data outliving its `lead` TTL, which is a DPDP obligation and not
    # a preference.
    #
    # Refusing costs the enquiry, and that cost is paid knowingly: the sender gets a 422
    # naming the fix, the client cannot call anybody in this state anyway, and the moment
    # they publish, every later lead both lands and expires on schedule. Keeping the lead
    # instead would mean the platform can hold personal data with no route to it, which
    # is the invariant the sweep is built on.
    agent_id = caller.agent_id
    if agent_id is None:
        raise ProblemError.business_rule(
            "agent_not_published",
            "This agent has not been published to the voice platform yet.",
            remediation="Publish the agent from the admin console, then resend the lead.",
        )

    if agent_allowed is not None:
        agent_allowed(agent_id)

    # 1. THE LEAD ALWAYS LANDS. A compliance block or an engine failure below must
    # not lose the enquiry — the data is the client's either way.
    lead_id = uuid7()
    row = (
        await session.execute(
            text(
                "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, name, source, status, "
                "data, created_at, updated_at) VALUES (:id, :tid, :aid, :phone, :name, "
                "'webhook', 'new', CAST(:data AS jsonb), now(), now()) "
                "ON CONFLICT (tenant_id, phone_e164, agent_id) DO UPDATE SET "
                "  name = COALESCE(EXCLUDED.name, leads.name), "
                "  data = leads.data || EXCLUDED.data, "
                "  updated_at = now() "
                "RETURNING id"
            ),
            {
                "id": lead_id,
                "tid": config.tenant_id,
                "aid": agent_id,
                "phone": phone,
                "name": name,
                "data": _json(
                    {**lead_data(mapped, phone_e164=phone), **(provenance or {})},
                ),
            },
        )
    ).first()
    resolved_lead = UUID(str(row[0])) if row else lead_id

    # D-23: the client's CRM hears about it in the SAME transaction as the lead row —
    # before the gate, before the dial, because the lead landing is the fact being
    # reported. Whether we then called them is a separate event.
    #
    # The domain row goes in as-is: `enqueue_event` masks the phone per endpoint at the
    # fan-out, which is the only place that knows whether THIS endpoint opted in
    # (docs/WEBHOOKS.md §1.2). Masking here instead would apply one answer to every
    # subscriber.
    if resolved_lead == lead_id:
        await integrations.enqueue_event(
            session,
            tenant_id=config.tenant_id,
            event="lead.created",
            data={
                "lead_id": str(resolved_lead),
                "phone": phone,
                "name": name,
                "source": "webhook",
                "status": "new",
            },
        )
    else:
        # Somebody already on file filled the form again: a second `lead.created`, saying
        # "new" of a lead that may be far past it, would start them over in the client's CRM.
        from apps.api.crm.service import emit_lead_updated

        await emit_lead_updated(session, [resolved_lead])

    # 2. Consent provenance (FLOWS §4): if the config names a consent field, the
    # payload must affirm it. We keep the lead and refuse the CALL.
    consent_field = config.mapping.get("consent_field")
    if not (isinstance(consent_field, str) and consent_field) and require_form_consent:
        # The source asserts nothing about permission and the caller has told us that
        # arriving is not consenting. Keep the lead, refuse the dial, and name the fix
        # (add the question to the lead form) rather than the symptom.
        await _record_dial_consent_declined(session, tenant_id=config.tenant_id, phone_e164=phone)
        await _timeline(
            session, config.tenant_id, resolved_lead, "blocked", {"rule": NO_CONSENT_FIELD_RULE}
        )
        record_speed_to_lead(time.time() - received_at, outcome="blocked_consent")
        return {"lead_id": resolved_lead, "dispatched": False, "blocked": NO_CONSENT_FIELD_RULE}
    if isinstance(consent_field, str) and consent_field:
        consent_value = str(payload.get(consent_field, "")).strip().lower()
        if consent_value not in ("true", "yes", "1", "on"):
            await _record_dial_consent_declined(
                session, tenant_id=config.tenant_id, phone_e164=phone
            )
            await _timeline(
                session, config.tenant_id, resolved_lead, "blocked", {"rule": "no_form_consent"}
            )
            record_speed_to_lead(time.time() - received_at, outcome="blocked_consent")
            return {"lead_id": resolved_lead, "dispatched": False, "blocked": "no_form_consent"}
        # AND THE YES IS RECORDED TOO, which it was not.
        #
        # This branch has always been able to prove a person said NO to being phoned and
        # never that they said YES: `_record_dial_consent_declined` was the ONLY writer of
        # `purpose='callback'` anywhere in the tree, so `check_dispatch`'s grant arm — and
        # the `expires_at` column it reads — could never fire. The ledger was a
        # one-directional record of refusals about a question this very form asks both ways.
        #
        # The affirmative act is real and is the person's own: they answered the opt-in
        # question on a named form with a value in the affirmative set immediately above.
        # That is what `web_form_optin` means, and it is the same event the decline
        # branch treats as dispositive in the other direction.
        await _record_dial_consent_granted(
            session,
            tenant_id=config.tenant_id,
            phone_e164=phone,
            consent_field=consent_field,
            source=config.source,
            consent_basis=config.consent_basis,
        )

    # 2a. The pushed senders' own grounds (D-942, `ingest/portals.py`): a CRM's do-not-call
    # flag refuses, and a portal record is dialled only when it is the person's own enquiry,
    # inside the seven days that enquiry supports.
    portal_block = await _portal_ground(
        session, config=config, mapped=mapped, phone_e164=phone, received_at=received_at
    )
    if portal_block is not None:
        await _timeline(session, config.tenant_id, resolved_lead, "blocked", {"rule": portal_block})
        record_speed_to_lead(time.time() - received_at, outcome=f"blocked_{portal_block}")
        return {"lead_id": resolved_lead, "dispatched": False, "blocked": portal_block}

    # 2b. The transactional window (see STALE_SUBMISSION_RULE). Placed AFTER consent so
    # that a person who declined is recorded as having declined rather than as a late
    # delivery, and BEFORE the compliance gate because a call we will not place should
    # not consume a DNC lookup.
    submitted = submission_instant(mapped, payload)
    if submission_is_stale(submitted, received_at=received_at):
        await _timeline(
            session, config.tenant_id, resolved_lead, "blocked", {"rule": STALE_SUBMISSION_RULE}
        )
        record_speed_to_lead(time.time() - received_at, outcome=f"blocked_{STALE_SUBMISSION_RULE}")
        return {
            "lead_id": resolved_lead,
            "dispatched": False,
            "blocked": STALE_SUBMISSION_RULE,
        }

    # 2c. The lead's Follow-up (D-940). None live for this source: the lead is kept and not
    # called, which is what turning "Call new leads" off means. A lead already in it (an
    # enquiry sent twice) is not started, or called, a second time.
    if follow_up is None:
        await _timeline(
            session, config.tenant_id, resolved_lead, "blocked", {"rule": NO_FOLLOW_UP_RULE}
        )
        record_speed_to_lead(time.time() - received_at, outcome="not_called")
        return {"lead_id": resolved_lead, "dispatched": False, "blocked": NO_FOLLOW_UP_RULE}
    started = await follow_up_runner.start_run(
        session,
        tenant_id=config.tenant_id,
        follow_up=follow_up,
        lead_id=resolved_lead,
        phone_e164=phone,
        trigger_ref=f"delivery:{config.id}:{int(received_at * 1000)}",
        source_id=config.id,
        queue=call_step is None,
    )
    if started.run is None:
        rule = f"follow_up_{started.outcome}"
        await _timeline(session, config.tenant_id, resolved_lead, "blocked", {"rule": rule})
        record_speed_to_lead(time.time() - received_at, outcome="not_called")
        return {"lead_id": resolved_lead, "dispatched": False, "blocked": rule}
    run = started.run
    if call_step is None:
        # The Follow-up starts with something other than a call; a worker takes it.
        return {"lead_id": resolved_lead, "dispatched": False, "blocked": None}
    if started.queued:
        # Past the Follow-up's `starts_per_hour`: the run waits its turn and a worker books
        # the call then, as for every other start.
        await _timeline(
            session, config.tenant_id, resolved_lead, "call_deferred", {"rule": FOLLOW_UP_TURN_RULE}
        )
        record_speed_to_lead(time.time() - received_at, outcome=f"deferred_{FOLLOW_UP_TURN_RULE}")
        return {"lead_id": resolved_lead, "dispatched": False, "blocked": FOLLOW_UP_TURN_RULE}
    call_ref = CallbackRef(run.id, call_step.id, 0)
    run_key = follow_up_runner.callback_key(run.id, call_step.id, 0)

    # 3. The compliance gate — the same one every dispatch path calls (hard rule 5), asked of
    # the assignment the call is placed through (D-1019).
    through = await dial_through(session, agent_id=agent_id, lead_id=resolved_lead)
    decision = await check_dispatch(
        session,
        tenant_id=config.tenant_id,
        agent_id=agent_id,
        phone_e164=phone,
        campaign_id=through.campaign_id,
        number_id=through.number_id,
        line=through.line,
        unassigned=through.unassigned,
    )
    # 3b. The client's own plan (D-716): wait, calling hours and days, after-hours handling.
    # It only ever narrows when a lawful call is placed; the gate above already decided
    # whether one may be, and runs again when a later call falls due. The gate's own clock,
    # so the plan and the gate cannot disagree about what time it is.
    timing = when_to_call(plan, compliance_service.ist_now().astimezone(UTC))
    person_refusal = not decision.allowed and decision.rule not in WINDOW_REFUSALS
    if not person_refusal and timing.kind == "hold":
        await hold_lead(
            session,
            tenant_id=config.tenant_id,
            lead_id=resolved_lead,
            agent_id=agent_id,
            source=config.source,
        )
        await follow_up_runner.record(
            session, run, step_id=call_step.id, kind="held", result="held_for_release"
        )
        await _timeline(
            session, config.tenant_id, resolved_lead, "held", {"rule": HELD_FOR_RELEASE_RULE}
        )
        record_speed_to_lead(time.time() - received_at, outcome="held_for_release")
        return {"lead_id": resolved_lead, "dispatched": False, "blocked": HELD_FOR_RELEASE_RULE}
    if decision.allowed and timing.kind == "later" and timing.at is not None:
        return await _defer_to_callback(
            session,
            config=config,
            agent_id=agent_id,
            lead_id=resolved_lead,
            phone=phone,
            rule=f"plan_{timing.reason}",
            due=timing.at,
            source_execution_id=run_key,
            received_at=received_at,
        )
    if not decision.allowed:
        window_rule = decision.rule if decision.rule in WINDOW_REFUSALS else None
        # The per-person cap (D-1046) lifts at a stated instant: the call waits until then,
        # as a campaign contact does, rather than ending the lead's Follow-up for good.
        paced_until = decision.opens_at if decision.rule == PERSON_CONTACT_PACING_RULE else None
        if window_rule is not None or paced_until is not None:
            if window_rule is not None:
                # The gate's own clock, so the slot is computed from the instant it refused
                # on, then moved to the client's own next opening (never earlier).
                due = await next_allowed_dial(
                    window_rule, now=compliance_service.ist_now().astimezone(UTC)
                )
            else:
                assert paced_until is not None
                due = next_window_opening(ist_wall_clock(paced_until)).astimezone(UTC)
            if timing.at is not None and timing.at > due:
                due = timing.at
            due = align(plan, due) or due
            return await _defer_to_callback(
                session,
                config=config,
                agent_id=agent_id,
                lead_id=resolved_lead,
                phone=phone,
                rule=window_rule or PERSON_CONTACT_PACING_RULE,
                due=due,
                source_execution_id=run_key,
                received_at=received_at,
            )
        await follow_up_runner.call_refused(session, call_ref, rule=decision.rule or "unknown")
        await _timeline(
            session, config.tenant_id, resolved_lead, "blocked", {"rule": decision.rule}
        )
        record_speed_to_lead(time.time() - received_at, outcome=f"blocked_{decision.rule}")
        return {"lead_id": resolved_lead, "dispatched": False, "blocked": decision.rule}

    # 4. Dial, with the form fields as context so the agent opens with
    # "you enquired about…" rather than a cold open. A lead an ended campaign produced
    # rings through that campaign, held for this call (D-1019 step e); a full workspace's
    # refusal is a `ProblemError` recorded below like the dial's own.
    try:
        through = await hold_for_dial(through, tenant_id=config.tenant_id)
        handle = await dispatch_call(
            session,
            tenant_id=config.tenant_id,
            agent_id=agent_id,
            lead_id=resolved_lead,
            phone_e164=phone,
            lead_name=name,
            context_note=f"Enquiry via {config.source}",
            campaign=through.campaign,
            number_id=through.number_id,
            line=through.line,
        )
    except DialUnconfirmedError as unconfirmed:
        # The run waits on the call row either way. Linked here, in this transaction, and
        # not through `on_reserved`: that hook runs on the intent's own connection, which
        # cannot see a run this uncommitted transaction just inserted.
        await follow_up_runner.wait_on_call(session, run.id, call_id=unconfirmed.call_id)
        # The phone may already be ringing, so this delivery must COMMIT: raising would
        # roll back the lead and the caller's inbox claim with it, and the sender's retry
        # (form vendors and Zapier retry a 5xx; Meta re-claims once the lease lapses)
        # would then dial the same person again. The intent row `dispatch_call` committed
        # is the record of the possible call; the lead link and the timeline point at it.
        await session.execute(
            text("UPDATE calls SET lead_id = :lid, updated_at = now() WHERE id = :id"),
            {"lid": resolved_lead, "id": unconfirmed.call_id},
        )
        await _timeline(
            session,
            config.tenant_id,
            resolved_lead,
            "call_unconfirmed",
            {"call_id": str(unconfirmed.call_id), "code": unconfirmed.code},
        )
        record_speed_to_lead(time.time() - received_at, outcome="dial_unconfirmed")
        log.warning(
            "lead_callback_unconfirmed",
            extra={"lead_id": str(resolved_lead), "call_id": str(unconfirmed.call_id)},
        )
        return {"lead_id": resolved_lead, "dispatched": None, "call_id": unconfirmed.call_id}
    except ProblemError as refused:
        retry_soon = refused.code in LINE_REFUSALS or refused.kind == "transient"
        if refused.code in ENGINE_PERSON_REFUSALS or (
            refused.code != CALLING_HOURS_RULE and not retry_soon
        ):
            # Nothing rang (`dispatch_call` raises `DialUnconfirmedError` whenever the phone
            # may be ringing): the voice platform will not call this person, or refused the
            # dial for a reason a resend would meet again (its balance, the agent's setup).
            # Recorded like a gate refusal and committed: raising would roll back the lead
            # this delivery already wrote, and the push and Meta receivers ack a refusal,
            # so the enquiry would be lost for good.
            await follow_up_runner.call_refused(session, call_ref, rule=refused.code)
            await _timeline(
                session, config.tenant_id, resolved_lead, "blocked", {"rule": refused.code}
            )
            record_speed_to_lead(time.time() - received_at, outcome=f"blocked_{refused.code}")
            return {"lead_id": resolved_lead, "dispatched": False, "blocked": refused.code}
        if refused.code == CALLING_HOURS_RULE:
            # The phone system refused the calling hours we sent (D-872): the dial reached
            # it after 21:00. Booked for the next opening as the gate's refusal is above.
            due = retry_after_engine_hours_refusal(compliance_service.ist_now().astimezone(UTC))
            due = align(plan, due) or due
            return await _defer_to_callback(
                session,
                config=config,
                agent_id=agent_id,
                lead_id=resolved_lead,
                phone=phone,
                rule=CALLING_HOURS_RULE,
                due=due,
                source_execution_id=run_key,
                received_at=received_at,
            )
        # Every line or dial slot was taken, or the platform throttled us: nothing rang, and
        # the person is no less owed a call than a moment ago. Raising would roll the lead back
        # with it, so the call is booked as a call-back due now, which the dispatch tick
        # dials as soon as a line frees (inside `callbacks.service.GRACE`).
        return await _defer_to_callback(
            session,
            config=config,
            agent_id=agent_id,
            lead_id=resolved_lead,
            phone=phone,
            rule=refused.code,
            due=datetime.now(UTC),
            source_execution_id=run_key,
            received_at=received_at,
        )
    # The phone is ringing, so from here nothing may roll back the lead and the caller's
    # inbox claim: the sender's retry would find no claim and ring the person again. The
    # bookkeeping runs in a SAVEPOINT; a failure loses the timeline entry or the next try
    # (alarmed), never the claim (`agents.service._link_dial_to_lead`'s rule, D-841).
    try:
        async with session.begin_nested():
            await _timeline(
                session, config.tenant_id, resolved_lead, "call", {"engine_call_id": handle}
            )
            placed = (
                await session.execute(
                    text("SELECT id FROM calls WHERE engine_call_id = :h"), {"h": handle}
                )
            ).scalar()
            await follow_up_runner.wait_on_call(
                session, run.id, call_id=UUID(str(placed)) if placed is not None else None
            )
            # The next try, in case nobody answers (D-716); checked again when it falls due.
            await follow_up_runner.book_retry(
                session,
                tenant_id=config.tenant_id,
                run_id=run.id,
                step=call_step,
                lead_id=resolved_lead,
                agent_id=agent_id,
                phone_e164=phone,
                attempt=0,
            )
    except Exception as exc:
        log.error(
            "dial_bookkeeping_failed",
            extra={"lead_id": str(resolved_lead), "step": "ingest", "error": type(exc).__name__},
        )
        alert(
            "CORE_LOGIC",
            "dial_bookkeeping_failed",
            detail=(
                f"a new lead's call the voice platform accepted could not be recorded "
                f"(ingest, {type(exc).__name__}); it was not dialled again"
            ),
            lead_id=str(resolved_lead),
        )
    elapsed = time.time() - received_at
    record_speed_to_lead(elapsed, outcome="dispatched")
    log.info(
        "lead_callback_dispatched",
        extra={"lead_id": str(resolved_lead), "speed_to_lead_s": round(elapsed, 2)},
    )
    return {"lead_id": resolved_lead, "dispatched": True, "call_handle": handle}


async def next_allowed_dial(rule: str, *, now: datetime) -> datetime:
    """The first instant (UTC) a call refused under `rule`, one of `WINDOW_REFUSALS`, may
    be tried again.

    * outside calling hours: the window's next opening in IST;
    * a maintenance drain: the window's announced end, or one `callbacks.service.RETRY_AFTER`
      re-check when no future end is known;
    * a call with them now, and the halt: one `RETRY_AFTER` re-check, because neither
      announces an end. The call-back
      tick then re-defers by `RETRY_AFTER` while the halt holds, and settles it `missed`
      after `callbacks.service.GRACE`, so a long halt cannot ring somebody the next day.

    Every answer is then moved into the calling window, because a drain that ends at 23:00
    does not make 23:00 a lawful time to ring anybody.
    """
    earliest = now
    if rule == MAINTENANCE_DRAIN_RULE:
        ends_at = (await get_platform_status()).maintenance_ends_at
        earliest = ends_at if ends_at is not None and ends_at > now else now + RETRY_AFTER
    elif rule in (BIG_RED_SWITCH_RULE, PERSON_ON_A_CALL_RULE):
        earliest = now + RETRY_AFTER
    return next_window_opening(ist_wall_clock(earliest)).astimezone(UTC)


def retry_after_engine_hours_refusal(now: datetime) -> datetime:
    """The first instant (UTC) to retry a dial the engine refused against the calling hours
    we sent it (D-872).

    Those hours are `DEFAULT_WINDOW`, so this is the window's next opening by our clock, and
    the refusal's own `nextOpening` would name the same instant. The one exception is our
    clock still reading inside the window, which means the two clocks disagree by the
    moment between our gate and the vendor: in the window's second half the vendor has
    passed the close, so the next morning; in its first half it has not reached the
    opening, so now.
    """
    wall = ist_wall_clock(now)
    if not within_window(wall):
        return next_window_opening(wall).astimezone(UTC)
    start, end = DEFAULT_WINDOW
    midpoint = (start.hour * 60 + start.minute + end.hour * 60 + end.minute) / 2
    if wall.hour * 60 + wall.minute < midpoint:
        return now
    closed = wall.replace(hour=end.hour, minute=end.minute, second=0, microsecond=0)
    return next_window_opening(closed).astimezone(UTC)


async def _defer_to_callback(
    session: AsyncSession,
    *,
    config: IngestConfig,
    agent_id: UUID,
    lead_id: UUID,
    phone: str,
    rule: str,
    due: datetime,
    source_execution_id: str,
    received_at: float,
) -> dict[str, Any]:
    """Book the lead's call as a call-back due at `due`, and say so on its timeline.

    The lead is kept and nothing rang. The call-back tick dials it through `check_dispatch`
    and `dispatch_call` like every other call-back, so this books a time and bypasses
    nothing.
    """
    booked = await book_callback(
        session,
        callback_id=uuid7(),
        tenant_id=config.tenant_id,
        agent_id=agent_id,
        source_call_id=None,
        source_execution_id=source_execution_id,
        lead_id=lead_id,
        phone_e164=phone,
        requested_at=due,
        booked_at=datetime.now(UTC),
        note=f"Enquiry via {config.source}",
        language=None,
    )
    await _timeline(
        session,
        config.tenant_id,
        lead_id,
        "call_deferred",
        {
            "rule": rule,
            "callback_id": str(booked[0]) if booked else None,
            "callback_at": booked[1].isoformat() if booked else None,
        },
    )
    record_speed_to_lead(time.time() - received_at, outcome=f"deferred_{rule}")
    log.info("lead_callback_deferred", extra={"lead_id": str(lead_id), "rule": rule})
    return {
        "lead_id": lead_id,
        "dispatched": False,
        "blocked": rule,
        "callback_at": booked[1] if booked else None,
    }


async def _record_dial_consent_granted(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    phone_e164: str,
    consent_field: str,
    source: str,
    consent_basis: str = "inquiry",
) -> None:
    """The affirmative twin of the refusal below, and the ledger's only `callback` grant.

    SAME SHAPE, SAME REASONING, OPPOSITE SIGN. Keyed on the phone rather than the lead
    because the ledger's unit is a person; unguarded because two submissions that both
    tick the box are two true statements and `check_dispatch` reads only the latest; and
    written HERE so every dial path inherits one answer instead of each growing its own.

    **BUT IT CARRIES EVIDENCE, WHERE THE DECLINE DOES NOT**, and the asymmetry is the
    rule rather than an accident: `ck_consent_ledger_granted_consent_carries_evidence`
    requires a grant to say what it rests on and rightly requires nothing of a refusal —
    consent must be evidenced, a refusal must never be obstructed. What it rests on is
    the ENDPOINT and the FIELD NAME, which together identify the form and the question
    the person answered; a client asked to produce the opt-in has the two facts they need
    to go and find it.

    IT EXPIRES `INQUIRY_CONSENT_WINDOW_DAYS` AFTER CAPTURE, because a form submission is a
    written, digital inquiry and the amended TCCCPR permits calls on one for that long.
    The expiry is set on the ROW rather than imposed by the gate, so `check_dispatch`'s
    `consent_expired` refuses every later dial path (callback, campaign, recall, "call
    now") with one answer, and a fresh submission writes a fresh row that restarts it. A
    call-back a caller books in a call writes its own grant, scoped to that call
    (`consent.record_callback_request_consent`); a consent a client records from elsewhere
    sets none, having an inquiry date we never saw (OPERATIONS §2 gate 60).

    A source the client declared an APPLICATION form gets three calendar months instead
    (D-943, `consent.relationship_window`): the window is the regulation's, the declaration
    that the form is an application is the client's, and the evidence names both.

    HARD RULE 6: the field NAME is configuration, not personal data. The submitted value
    is not stored — only that it was in the affirmative set.
    """
    # Imported here: `compliance.consent` imports this module's `normalize_phone`.
    from apps.api.compliance.consent import relationship_window

    months, days = relationship_window(consent_basis)
    await session.execute(
        text(
            "INSERT INTO consent_ledger (id, tenant_id, phone_e164, purpose, status, "
            "consent_source, captured_at, expires_at, evidence, created_at) VALUES (:id, "
            ":tid, :phone, 'callback', 'granted', 'web_form_optin', now(), "
            "now() + make_interval(months => :window_months, days => :window_days), "
            "CAST(:evidence AS jsonb), now())"
        ),
        {
            "id": uuid7(),
            "tid": tenant_id,
            "phone": phone_e164,
            "window_months": months,
            "window_days": days,
            "evidence": json.dumps(
                {"consent_field": consent_field, "lead_source": source, "basis": consent_basis}
            ),
        },
    )
    await integration_events.emit_consent_changed(
        session,
        tenant_id=tenant_id,
        phone=phone_e164,
        purpose="callback",
        status="granted",
        source="web_form_optin",
    )


def portal_verdict(
    source: str, mapped: dict[str, Any], *, received_at: float
) -> tuple[str | None, portals.EnquiryGround | None, datetime | None]:
    """`(refusing rule, enquiry, window end)` for a pushed lead, deciding nothing durable:
    the receiver writes the grant from it and the dry run reports it."""
    if not portals.is_push_source(source):
        return None, None, None
    if portals.marked_do_not_call(mapped):
        return portals.CRM_DO_NOT_CALL_RULE, None, None
    ground = portals.enquiry_ground(source, mapped)
    if ground is None:
        return None, None, None
    if not ground.is_enquiry():
        return portals.NOT_AN_ENQUIRY_RULE, ground, None
    received = datetime.fromtimestamp(received_at, UTC)
    expires = ground.expires_at(
        received_at=received, window=timedelta(days=INQUIRY_CONSENT_WINDOW_DAYS)
    )
    if expires <= received:
        return portals.ENQUIRY_WINDOW_RULE, ground, None
    return None, ground, expires


async def _portal_ground(
    session: AsyncSession,
    *,
    config: IngestConfig,
    mapped: dict[str, Any],
    phone_e164: str,
    received_at: float,
) -> str | None:
    """The rule that refuses this pushed lead's dial, or None to go on to the gate.

    For a portal enquiry the grant is written here, before the gate reads the ledger, so
    `check_dispatch` and every later dial path (call-back, retry, "call now") see the same
    seven-day expiry rather than this function's own reading of it.
    """
    rule, ground, expires = portal_verdict(config.source, mapped, received_at=received_at)
    if rule is not None or ground is None or expires is None:
        return rule
    received = datetime.fromtimestamp(received_at, UTC)
    await session.execute(
        text(
            "INSERT INTO consent_ledger (id, tenant_id, phone_e164, purpose, status, "
            "consent_source, captured_at, expires_at, evidence, created_at) VALUES (:id, "
            ":tid, :phone, 'callback', 'granted', 'portal_enquiry', :captured, :expires, "
            "CAST(:evidence AS jsonb), now())"
        ),
        {
            "id": uuid7(),
            "tid": config.tenant_id,
            "phone": phone_e164,
            "captured": received,
            "expires": expires,
            "evidence": json.dumps(ground.evidence(lead_source_id=str(config.id))),
        },
    )
    await integration_events.emit_consent_changed(
        session,
        tenant_id=config.tenant_id,
        phone=phone_e164,
        purpose="callback",
        status="granted",
        source="portal_enquiry",
        expires_at=expires,
    )
    return None


async def _record_dial_consent_declined(
    session: AsyncSession, *, tenant_id: UUID, phone_e164: str
) -> None:
    """Make the refusal a FACT about the person, not prose on one lead's timeline (D-117).

    THE DEFECT THIS CLOSES. The front door already got this right — a lead-ad fill on a
    form with no opt-in question is saved and not dialled — but the refusal lived only in
    a `lead_events` row of type `note`, which the timeline renders for a human and which
    no dial path reads. So `POST /v1/leads/{id}/call` dialled that person with the whole
    compliance gate passing, because the gate had nothing per-person to ask. Proven by
    `tests/lead_consent_carryover_test.py` before it was closed.

    `consent_ledger` is where it belongs and was built for it: append-only, RLS'd,
    DPDP-shaped, and its CHECK constraints already admit `purpose='callback'`,
    `status='declined'` and `consent_source='web_form_optin'`. Writing it HERE and reading
    it in `check_dispatch` means every dial path inherits one answer at once, rather than
    the leads screen growing its own and the campaign dispatcher keeping the old one.

    KEYED ON THE PHONE, NOT THE LEAD. The ledger's unit is a person, and the same person
    can arrive twice as two lead rows from two forms; a refusal attached to one row would
    be silently undone by the next import. It also means a later genuine opt-in supersedes
    this row by being NEWER, which is the ledger's existing doctrine rather than a new
    rule — a withdrawal is a new row, never an edit.

    No `evidence`: `ck_consent_ledger_granted_consent_carries_evidence` requires it of a
    GRANT, and rightly does not of a decline — the evidence for "they were never asked"
    is the absence the timeline row already records.

    Not idempotency-guarded: two identical declines are two true statements about two
    submissions, the table is append-only, and `check_dispatch` reads only the latest.

    **IT CALLS OFF A PROMISED CALL-BACK TOO, AND FOR A WHILE IT DID NOT (19 Sep 2026).**
    This is the third door onto one honesty rule (D-514): the ENFORCEMENT was never in
    doubt — `check_dispatch` refuses a `callback`-purpose decline as `no_consent`, a
    person-level refusal read uncached per number — but a client's Call-backs screen went
    on naming an hour we were going to ring somebody who had just declined to be phoned.
    `compliance.service.add_to_dnc` and `dnc.add_numbers` were given that half first, then
    `consent.record_call_consent`; this writer was missed because it does NOT go through
    `record_call_consent` — it writes the ledger row with its own INSERT, and a sweep that
    looked for callers of that function could not see it.

    The same sentence as the consent door, imported and never re-typed: a client reading
    their screen must not be able to tell WHICH writer called the promise off, and a
    number that declined a form is not on anybody's do-not-call list, so the DNC wording
    would send them looking at a list it is not on.

    Same transaction as the ledger row, for the reason every other door has it: a decline
    that rolls back must not leave a call-back cancelled for something nobody said. A
    `dialing` row is deliberately left alone by `cancel_for_phones` — that dial may be
    ringing as we write.
    """
    await session.execute(
        text(
            "INSERT INTO consent_ledger (id, tenant_id, phone_e164, purpose, status, "
            "consent_source, captured_at, created_at) VALUES (:id, :tid, :phone, "
            "'callback', 'declined', 'web_form_optin', now(), now())"
        ),
        {"id": uuid7(), "tid": tenant_id, "phone": phone_e164},
    )
    await integration_events.emit_consent_changed(
        session,
        tenant_id=tenant_id,
        phone=phone_e164,
        purpose="callback",
        status="declined",
        source="web_form_optin",
    )
    # And a dial already handed to the voice platform (a campaign contact claimed this
    # tick) is called off, as `consent_routes.record_call` does for the same refusal:
    # `check_dispatch` only stops the NEXT dial, so without this a queued one still rings.
    await enqueue_dnc_recall(
        session, tenant_id=tenant_id, phones=[phone_e164], cause=RECALL_CAUSE_CONSENT
    )
    cancelled = await cancel_for_phones(
        session, phones=[phone_e164], reason=CALLBACK_CONSENT_WITHDRAWN_REASON
    )
    if cancelled:
        # Ids and counts (hard rule 6) — never the number this function is about.
        log.info(
            "form_decline_cancelled_callbacks",
            extra={"tenant_id": str(tenant_id), "cancelled": cancelled},
        )


async def _timeline(
    session: AsyncSession, tenant_id: UUID, lead_id: UUID, kind: str, payload: dict[str, Any]
) -> None:
    await session.execute(
        text(
            "INSERT INTO lead_events (id, tenant_id, lead_id, type, payload, actor, "
            "created_at, updated_at) VALUES (:id, :tid, :lid, :type, CAST(:payload AS jsonb), "
            "'system', now(), now())"
        ),
        {
            "id": uuid7(),
            "tid": tenant_id,
            "lid": lead_id,
            # lead_events.type is a fixed enum; "blocked" maps onto "note".
            "type": "call" if kind == "call" else "note",
            "payload": _json({"kind": kind, **payload}),
        },
    )


def _json(value: Any) -> str:
    import json

    return json.dumps(value, default=str)


# --- provisioning -------------------------------------------------------------
#
# WHERE THE SECRET LIVES, SAID ONCE AND PLAINLY.
#
# `secret_ref` holds the credential VALUE, not a secrets-manager pointer, and this
# module does not change that — `verify_ingest_secret` above already names it as the
# interim SEC-COMP §5 replaces, and `outbound_webhooks` stores its signing secret the
# same way (integrations/routes.py `create_endpoint`). One scheme for both directions
# is the point: the day the manager is wired, ONE resolver turns both columns into
# references, and a create path that had invented a second scheme in the meantime would
# be the thing blocking it.
#
# A hash instead of the value was considered and rejected, and the reason is structural
# rather than a preference: a `meta_lead_ads` source's `secret_ref` is the Meta App
# Secret, and both things done with it — HMAC-verifying `X-Hub-Signature-256` over the
# raw body, and deriving the `hub.verify_token` — need the secret itself. Hashing only
# the sources where it happens to work would put two storage schemes in one column, and
# the next reader would have to know which is which before they could verify anything.

# The upper bound on a rotation grace window. A day is long enough to cover a client
# who rotates on Friday evening and updates their form vendor on Monday; anything
# longer stops being a cutover and becomes a second permanent credential.
MAX_GRACE_MINUTES = 24 * 60

# The mapping is config a human typed, not a payload: these bounds exist so a bad paste
# is refused at the config screen rather than stored and re-read on every delivery.
MAX_MAPPING_ENTRIES = 50
MAX_MAPPING_FIELD_LEN = 128

# The mapping keys `ingest_lead` reads a dialable number out of. A non-empty mapping
# that names neither is a lead source that would answer `ingest_no_phone` to every
# delivery it ever receives.
PHONE_MAPPING_KEYS = ("phone", "phone_number")

# The one source whose secret we cannot mint, because it is not ours: Meta signs with
# the App Secret from the client's own Meta app (ingest/meta.py). Spelled here as a
# property of PROVISIONING — "the client brings this credential" — which is why it is
# not imported from `routes.META_SOURCE`, whose meaning is "the source this receiver is
# written for".
CLIENT_SUPPLIED_SECRET_SOURCES = frozenset({"meta_lead_ads"})


@dataclass(frozen=True, slots=True)
class LeadSourceSummary:
    """One lead source as a config screen may see it. NEVER carries a secret value —
    the fingerprint is the whole of what leaves the database after creation."""

    id: UUID
    source: str
    agent_id: UUID | None
    active: bool
    mapping: dict[str, str]
    secret_fingerprint: str
    previous_secret_expires_at: datetime | None
    created_at: datetime
    updated_at: datetime
    consent_basis: str = "inquiry"


def mint_secret() -> str:
    """A shared secret for a source whose sender we hand it to.

    `token_urlsafe(32)` — 256 bits, the same generator and the same width as the
    outbound signing secret, and URL-safe because a client will paste it into a form
    vendor's header field where a `+` or a `/` gets mangled by somebody's encoder.
    """
    return secrets.token_urlsafe(32)


def readable_mapping(raw: object) -> dict[str, str]:
    """The mapping entries that DO something, as strings.

    `apply_mapping` ignores any entry whose value is not a string, so a config screen
    that rendered the raw JSONB would show rules the ingest path does not follow. This
    returns exactly the effective set — which is also what keeps the response model off
    `dict[str, Any]`, the shape `scripts/check_redaction_exposure.py` refuses because a
    free-form dict serializes whatever the query happened to select.
    """
    if not isinstance(raw, dict):
        return {}
    return {str(k): v for k, v in raw.items() if isinstance(v, str)}


def validate_mapping(mapping: dict[str, str]) -> dict[str, str]:
    """Refuse a mapping that could only ever produce rejected deliveries.

    An empty mapping is legal and means "take the payload as it comes" — `ingest_lead`
    reads `phone`/`phone_number`/`name` straight off the body, which is what a bare
    custom POST wants. A NON-empty mapping that names no phone field is different: every
    delivery through it answers 422 `ingest_no_phone`, forever. Refusing once here
    rather than once per lead is the same trade `create_sheets_endpoint` makes about a
    column order it cannot infer.
    """
    cleaned = {key.strip(): value.strip() for key, value in mapping.items()}
    if len(cleaned) > MAX_MAPPING_ENTRIES:
        raise ProblemError(
            kind="validation",
            code="mapping_too_large",
            title="Too many field mappings",
            detail=f"A lead source maps at most {MAX_MAPPING_ENTRIES} fields.",
            fields=[{"field": "mapping", "rule": "max_entries", "message": "too many"}],
        )
    for key, value in cleaned.items():
        if not key or not value:
            raise ProblemError(
                kind="validation",
                code="mapping_blank_field",
                title="A field mapping is blank",
                detail="Every mapping needs both our field name and the name your form sends.",
                fields=[{"field": "mapping", "rule": "non_empty", "message": key or "(blank)"}],
            )
        if len(key) > MAX_MAPPING_FIELD_LEN or len(value) > MAX_MAPPING_FIELD_LEN:
            raise ProblemError(
                kind="validation",
                code="mapping_field_too_long",
                title="A field name is too long",
                detail=f"Field names are limited to {MAX_MAPPING_FIELD_LEN} characters.",
                fields=[{"field": "mapping", "rule": "max_length", "message": key}],
            )
    if cleaned and not any(key in cleaned for key in PHONE_MAPPING_KEYS):
        raise ProblemError(
            kind="validation",
            code="mapping_has_no_phone",
            title="The mapping never finds a phone number",
            detail=(
                "This mapping would reject every lead: none of its rules says which "
                "field of your form carries the phone number."
            ),
            remediation=(
                "Add a mapping from `phone` to the field name your form sends, or "
                "remove the mapping entirely to have us read the payload as it comes."
            ),
            fields=[{"field": "mapping", "rule": "phone_required", "message": "no phone rule"}],
        )
    return cleaned


def _secret_to_mint(source: str, supplied_secret: str | None) -> str | None:
    """The secret we generate for `source`, or None when the client supplies it (Meta).

    Asked on create AND on rotation: a Meta source rotated without the App Secret would
    store a random value Meta never signs with, and every delivery would fail its
    signature once the grace ran out.
    """
    needs_supplied = source in CLIENT_SUPPLIED_SECRET_SOURCES
    if needs_supplied and not supplied_secret:
        raise ProblemError(
            kind="validation",
            code="app_secret_required",
            title="This source needs your app secret",
            detail=(
                "Meta signs every notification with your Meta app's App Secret, so we "
                "cannot generate one for you — paste yours here."
            ),
            remediation=(
                "Find it under App settings → Basic → App secret in the Meta App Dashboard."
            ),
            fields=[{"field": "app_secret", "rule": "required", "message": "missing"}],
        )
    if supplied_secret and not needs_supplied:
        raise ProblemError(
            kind="validation",
            code="app_secret_not_accepted",
            title="This source does not take a secret you supply",
            detail="We generate the secret for this kind of lead source and show it once.",
            remediation="Leave the secret out and copy the one we return.",
            fields=[{"field": "app_secret", "rule": "not_accepted", "message": source}],
        )
    return None if needs_supplied else mint_secret()


async def create_lead_source(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    source: str,
    mapping: dict[str, str],
    supplied_secret: str | None,
) -> tuple[UUID, str | None]:
    """Returns `(id, minted_secret)`; `minted_secret` is None when the client brought
    their own (Meta), because there is nothing of ours to show them once.

    Created ACTIVE, for the reason `create_sheets_endpoint` gives: there is a route to
    disable and a route to re-enable, so an inactive-on-create row would be a source
    that silently 404s every delivery while its screen says it exists.

    Created with no agent: who calls its leads is the "Call new leads" Follow-up's choice
    (`new_lead_caller`).
    """
    # A pushed sender's body is not ours to shape, so an empty mapping on one of them means
    # "the sender's documented fields", never "take the body as it comes".
    cleaned = validate_mapping(mapping or portals.preset_mapping(source))
    minted = _secret_to_mint(source, supplied_secret)
    webhook_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO inbound_webhooks (id, tenant_id, source, secret_ref, "
            "mapping, active, created_at, updated_at) VALUES (:id, :tid, :source, :secret, "
            "CAST(:mapping AS jsonb), true, now(), now())"
        ),
        {
            "id": webhook_id,
            # Written from the principal, but the INSERT runs under the session's RLS
            # context, whose policy carries a WITH CHECK on `tenant_id` (migration
            # d41f88a2c6e9) — so a mismatched tenant is refused by the policy rather
            # than by this line (hard rule 1).
            "tid": tenant_id,
            "source": source,
            # Sealed at rest (D-735); `minted` is still returned once, in the clear.
            "secret": seal_source_secret(
                supplied_secret or minted or "", tenant_id=tenant_id, webhook_id=webhook_id
            ),
            "mapping": _json(cleaned),
        },
    )
    return webhook_id, minted


async def list_lead_sources(session: AsyncSession, *, limit: int = 200) -> list[LeadSourceSummary]:
    """Every lead source this tenant has. Scoped by RLS, never by a WHERE clause —
    the session's GUC is the tenancy boundary and a hand-written predicate beside it
    would be a second, weaker one."""
    rows = (
        await session.execute(
            text(
                "SELECT id, source, agent_id, active, mapping, secret_ref, "
                "previous_secret_ref, previous_secret_expires_at, created_at, updated_at, "
                "tenant_id, consent_basis FROM inbound_webhooks "
                "ORDER BY created_at DESC LIMIT :limit"
            ),
            {"limit": limit},
        )
    ).all()
    now = datetime.now(UTC)
    return [
        LeadSourceSummary(
            id=row[0],
            source=str(row[1]),
            agent_id=row[2],
            active=bool(row[3]),
            mapping=readable_mapping(row[4]),
            # The VALUE never leaves the database after creation; this says only which
            # secret we hold, which is what answers "is the one in my form the current
            # one" without disclosing either.
            secret_fingerprint=integrations.secret_fingerprint(
                open_source_secret(str(row[5]), tenant_id=row[10], webhook_id=row[0]) or ""
            ),
            # Reported only while it is still true. A window that closed an hour ago is
            # not a rotation in progress, and rendering it as one would have a client
            # waiting for something that already happened.
            previous_secret_expires_at=(row[7] if row[6] and row[7] and now < row[7] else None),
            created_at=row[8],
            updated_at=row[9],
            consent_basis=str(row[11]),
        )
        for row in rows
    ]


@dataclass(frozen=True, slots=True)
class Rotation:
    secret: str | None
    previous_secret_expires_at: datetime | None
    #: The source's kind: a pushed sender's new secret is a new ADDRESS to re-paste.
    source: str = ""


async def rotate_secret(
    session: AsyncSession,
    *,
    webhook_id: UUID,
    grace_minutes: int,
    supplied_secret: str | None,
) -> Rotation:
    """Install a new secret and put the old one on a clock.

    ONE statement, so there is no window in which the row holds a new secret and no
    record of the old one — a crash between two statements would be a rotation that
    revoked instantly while the client was told they had an hour. The old value is read
    from the row inside the same UPDATE (`secret_ref` on the right-hand side is the
    pre-update value in Postgres), which also means two concurrent rotations serialize
    on the row lock rather than racing to overwrite each other's grace window.

    `grace_minutes = 0` writes NULL into both columns, which is a revocation: the moment
    this commits, the old secret is refused. That is the correct answer for a leak and
    the wrong default for a planned rotation, so the route defaults it high and the
    caller has to ask for zero.
    """
    if not 0 <= grace_minutes <= MAX_GRACE_MINUTES:
        raise ProblemError(
            kind="validation",
            code="grace_out_of_range",
            title="Grace period out of range",
            detail=f"The old secret may stay valid for at most {MAX_GRACE_MINUTES} minutes.",
            fields=[{"field": "grace_minutes", "rule": "range", "message": str(grace_minutes)}],
        )
    # The tenant is the sealing context's (D-735), so it is read before the rotation. The
    # read locks the row: the UPDATE below then always finds it, and under RLS another
    # tenant's source and no source are the same 404 here (ProblemError.not_found says so).
    locked = (
        await session.execute(
            text("SELECT tenant_id, source FROM inbound_webhooks WHERE id = :id FOR UPDATE"),
            {"id": webhook_id},
        )
    ).first()
    if locked is None:
        raise ProblemError.not_found("Lead source")
    tenant_id, source = locked[0], str(locked[1])
    minted = _secret_to_mint(source, supplied_secret)
    sealed = seal_source_secret(
        supplied_secret or minted or "", tenant_id=tenant_id, webhook_id=webhook_id
    )
    row = (
        await session.execute(
            text(
                "UPDATE inbound_webhooks SET "
                "  secret_ref = :new, "
                "  previous_secret_ref = CASE WHEN :grace > 0 THEN secret_ref END, "
                "  previous_secret_expires_at = CASE WHEN :grace > 0 "
                "    THEN now() + make_interval(mins => :grace) END, "
                "  updated_at = now() "
                "WHERE id = :id RETURNING previous_secret_expires_at"
            ),
            {"id": webhook_id, "new": sealed, "grace": grace_minutes},
        )
    ).one()
    return Rotation(secret=minted, previous_secret_expires_at=row[0], source=source)


async def set_source_consent_basis(
    session: AsyncSession, *, webhook_id: UUID, consent_basis: str
) -> str:
    """Declare what a submission to this source is (D-943). Returns the previous basis.

    Leads already received keep the window their consent row was written with; the ledger
    is append-only and a basis is the form's description at the moment of submission.
    """
    row = (
        await session.execute(
            text("SELECT consent_basis FROM inbound_webhooks WHERE id = :id FOR UPDATE"),
            {"id": webhook_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Lead source")
    await session.execute(
        text(
            "UPDATE inbound_webhooks SET consent_basis = :basis, updated_at = now() WHERE id = :id"
        ),
        {"id": webhook_id, "basis": consent_basis},
    )
    return str(row[0])


async def set_source_mapping(
    session: AsyncSession, *, webhook_id: UUID, mapping: dict[str, str]
) -> tuple[dict[str, str], dict[str, str]]:
    """Replace which form fields a lead source reads: `PUT /v1/lead-sources/{id}/mapping`
    and Pip's `lead_source_mapping`. Returns `(before, after)`, for the audit row and Undo.

    Checked exactly as at creation (`validate_mapping`); the secret and the address are
    unchanged. Leads already received keep what they were saved with. The row is
    locked so two edits serialise. An empty mapping on a pushed sender restores its preset,
    as at creation."""
    row = (
        await session.execute(
            text("SELECT mapping, source FROM inbound_webhooks WHERE id = :id FOR UPDATE"),
            {"id": webhook_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Lead source")
    cleaned = validate_mapping(mapping or portals.preset_mapping(str(row[1])))
    await session.execute(
        text(
            "UPDATE inbound_webhooks SET mapping = CAST(:mapping AS jsonb), updated_at = now() "
            "WHERE id = :id"
        ),
        {"id": webhook_id, "mapping": _json(cleaned)},
    )
    return readable_mapping(row[0]), cleaned


async def set_active(session: AsyncSession, *, webhook_id: UUID, active: bool) -> bool:
    """CAS on the flag (BACKEND-PATTERNS §5); True when this call is what changed it.

    Idempotent rather than 404-on-repeat: the second click of "Disable" is the same
    request as the first and the source really is disabled, so answering "not found"
    would be a lie about a row we just read. The return value is what keeps the audit
    honest — only a real transition is written, so the ledger records changes rather
    than button presses.

    A rotation window is closed by DISABLING as well, and that is not tidiness: a
    source is disabled because something is wrong with it, and leaving a superseded
    secret armed to wake up with it is the opposite of what the operator asked for.
    """
    result = await session.execute(
        text(
            "UPDATE inbound_webhooks SET active = :active, updated_at = now(), "
            "  previous_secret_ref = CASE WHEN :active THEN previous_secret_ref END, "
            "  previous_secret_expires_at = CASE WHEN :active "
            "    THEN previous_secret_expires_at END "
            "WHERE id = :id AND active = :was"
        ),
        {"id": webhook_id, "active": active, "was": not active},
    )
    if rowcount_of(result) == 1:
        return True
    exists = (
        await session.execute(
            text("SELECT 1 FROM inbound_webhooks WHERE id = :id"), {"id": webhook_id}
        )
    ).first()
    if exists is None:
        raise ProblemError.not_found("Lead source")
    return False


__all__ = [
    "CLIENT_SUPPLIED_SECRET_SOURCES",
    "MAX_GRACE_MINUTES",
    "NO_CONSENT_FIELD_RULE",
    "PHONE_MAPPING_KEYS",
    "CallerChoice",
    "IngestConfig",
    "LeadSourceSummary",
    "NewLeadCaller",
    "Rotation",
    "SourceCaller",
    "account_calling_agent",
    "apply_mapping",
    "create_lead_source",
    "first_call_step",
    "ingest_lead",
    "lead_data",
    "list_lead_sources",
    "load_config",
    "mint_secret",
    "new_lead_caller",
    "normalize_phone",
    "readable_mapping",
    "rotate_secret",
    "set_active",
    "set_source_consent_basis",
    "set_source_mapping",
    "source_callers",
    "validate_mapping",
    "verify_ingest_secret",
]
