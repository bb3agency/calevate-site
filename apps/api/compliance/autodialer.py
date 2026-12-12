"""The client's confirmation of the numbers its automated calls come from (D-941).

WHAT THE OBLIGATION IS, AND HOW SURE WE ARE OF IT
-------------------------------------------------
The TCCCPR amendment of 18 Sep 2026 replaces Regulation 4 with "Intimation regarding use of
A2P calls": a Sender declares its A2P calls (calls placed by software, "including ...
pre-recorded/artificial voice technologies", cl.2(ea)) to its Originating Access Provider in
advance, with the CLI ranges it will use, and "Any such call made by a Sender without prior
declaration to the OAP, shall be treated as Unsolicited commercial communication". It is a
60-day item, so it bites about 17 Nov 2026. Source: `docs/research/research_notes/Calevate
market and technology edge/india_regulation.md` lines 37-38 and 62 (read 30 Oct 2026,
rememory 8a05aded); the Gazette date is NOT verified, which is why the date the gate starts
refusing is the live setting `a2p_declaration_enforced_from`, not a constant.

WHO FILES, AND WHY IT IS NOT THE CLIENT
---------------------------------------
A client calls from numbers it rents through us; we get them from the voice platform, which
gets them from a carrier. The client cannot identify that carrier or file with it, so the
version-1 attestation ("we declared them in advance to the telephone company") asked it to
swear to something it could not have done, which is why D-762 removed the first one. Since
30 Oct 2026 (founder, D-941 amended) the client CONFIRMS which numbers its agents call from
and AUTHORISES WHYB Voice to declare them on its behalf (version 2), and we file
(`compliance/a2p_filing.py`; the route is pending the voice platform's answer, OPERATIONS
§2 gate 59). The gate asks only for the client's part. Our filing is tracked for operations
and never holds a client's calls: the client has done what it can.

Only a row carrying the CURRENT attestation covers a number. A version-1 row is the old
statement, not an authorisation, so the screen asks the client to confirm again.

WHY A DATE GATES THE GATE
-------------------------
Before the rule bites nothing is refused: refusing early would stop clients' calling over a
duty that does not exist yet. The screens ask for the confirmation from now on, and from the
enforcement date (IST) every outbound dial from an unconfirmed number is refused.

INBOUND IS UNTOUCHED
--------------------
An A2P call is one the platform PLACES. A receptionist answering a call the customer placed
places nothing, and no inbound path reaches `check_dispatch`.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.extraction import ascii_digits

from apps.api.billing.plans import IST
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7

if TYPE_CHECKING:
    # Type only: `agents.service` imports this module at import time.
    from apps.api.agents.service import LineDial

DeclarationState = Literal["notified", "withdrawn"]

#: Ours, not the regulator's: a small business presents a handful of numbers, and a list of
#: dozens is one somebody pasted by mistake.
MAX_DECLARED_CLIS: Final = 20

#: The attestation the person confirming the numbers accepts, versioned like the pledge
#: (`outbound_pledge.py`): the row keeps the version and the SHA-256 of the exact text, and
#: a screen showing an older text is refused rather than recorded against the new one.
#: Version 1 had the client swear it had declared the numbers itself; see the module note.
#: Version 3 is version 2 under the product's new name (D-1127).
DECLARATION_VERSION: Final = 3
DECLARATION_TEXT: Final = (
    "On behalf of this business I confirm that our agents place automated calls only from "
    "the numbers listed, and I authorise WHYB Voice to declare these numbers to the telephone "
    "company on our behalf. We will add any new number here before it places an automated "
    "call."
)
DECLARATION_TEXT_SHA256: Final = hashlib.sha256(DECLARATION_TEXT.encode("utf-8")).hexdigest()

A2P_DECLARATION_MISSING_RULE: Final = "a2p_declaration_missing"
A2P_DECLARATION_NOT_YET_EFFECTIVE_RULE: Final = "a2p_declaration_not_yet_effective"
A2P_NUMBER_UNDECLARED_RULE: Final = "a2p_number_undeclared"
A2P_TEST_CALL_OWN_NUMBER_RULE: Final = "a2p_test_call_own_number_only"

# Client-facing: short, the next action first, no provider named (D-679), and inbound said
# because "calls are paused" read alone sounds like the line is down.
A2P_DECLARATION_MISSING_REASON: Final = (
    "Confirm your calling numbers to place calls. Incoming calls still work."
)
A2P_NUMBER_UNDECLARED_REASON: Final = (
    "This agent calls from a number you have not confirmed. Add it to your calling numbers. "
    "Incoming calls still work."
)
#: The next step on a refused dial the owner clears by confirming the numbers; neutral about
#: where, because the console offers the confirmation in place of the refused action.
A2P_CONFIRM_REMEDIATION: Final = (
    "The account owner confirms the calling numbers, then the call can go ahead."
)
A2P_CONFIRMABLE_RULES: Final = frozenset({A2P_DECLARATION_MISSING_RULE, A2P_NUMBER_UNDECLARED_RULE})
A2P_TEST_CALL_OWN_NUMBER_REASON: Final = (
    "Test calls can ring only your own phone. Tick that the number is your own to place it."
)


def a2p_declaration_not_yet_effective_reason(effective_on: date) -> str:
    """The wording when the confirmation on file is dated in the future."""
    return (
        f"Your calling numbers count as confirmed from {effective_on.isoformat()}. Calls can "
        "start then. Incoming calls still work."
    )


def ist_today() -> date:
    return datetime.now(IST).date()


def enforced_from() -> date:
    """The first IST day the gate refuses (`a2p_declaration_enforced_from`, live)."""
    return get_settings().a2p_declaration_enforced_from


def enforcement_active(today: date | None = None) -> bool:
    return (today or ist_today()) >= enforced_from()


@dataclass(frozen=True, slots=True)
class Declaration:
    """The latest declaration a tenant recorded, read as an answer rather than a history.

    `recorded` is False for a tenant with no row, a different fact from a withdrawn one.
    `attested` is True only when the row carries the CURRENT attestation
    (`DECLARATION_VERSION`). A D-637 notice (no attestation) and a version-1 row (the
    client's own "we declared them" statement, not an authorisation for us to file) cover
    no dial, and the client confirms once more.
    """

    recorded: bool
    state: DeclarationState | None
    notified_on: date | None
    created_at: datetime | None
    declared_clis: tuple[str, ...] = ()
    attested: bool = False
    #: Which attestation text was accepted (`DECLARATION_VERSION` at the time).
    attested_version: int | None = None

    def is_effective(self, *, today: date | None = None) -> bool:
        if not self.recorded or self.state != "notified" or not self.attested:
            return False
        assert self.notified_on is not None  # NOT NULL in the table
        return self.notified_on <= (today or ist_today())


NOT_RECORDED: Final = Declaration(recorded=False, state=None, notified_on=None, created_at=None)

# `id` after `created_at` because two rows in one transaction share `now()`; uuid7 is
# time-ordered, so the tiebreak is still chronological.
_LATEST_SQL = text(
    "SELECT state, notified_on, created_at, declared_clis, attestation_version "
    "FROM autodialer_notices WHERE tenant_id = :tid "
    "ORDER BY created_at DESC, id DESC LIMIT 1"
)


def _covers(attestation_version: int | None) -> bool:
    """Does a row with this attestation version authorise the numbers it lists?"""
    return attestation_version == DECLARATION_VERSION


async def read_declaration(session: AsyncSession, *, tenant_id: UUID) -> Declaration:
    """This tenant's latest declaration, on the caller's RLS-scoped session."""
    row = (await session.execute(_LATEST_SQL, {"tid": tenant_id})).first()
    if row is None:
        return NOT_RECORDED
    return Declaration(
        recorded=True,
        state="withdrawn" if str(row[0]) == "withdrawn" else "notified",
        notified_on=row[1],
        created_at=row[2],
        declared_clis=tuple(row[3] or ()),
        attested=_covers(row[4]),
        attested_version=row[4],
    )


async def agent_calling_numbers(session: AsyncSession, *, agent_id: UUID) -> list[str]:
    """Every unreleased number bound to this agent: what a dial that names no number can
    present (`agents.service.presented_caller_ids`).

    Every direction, not only the outbound-tagged ones `resolve_caller_id` picks from:
    when no number is chosen the voice platform rings from the agent's own line, which may
    be the number it answers on, so the only set that covers whichever one carries the call
    is all of them.
    """
    rows = await session.execute(
        text(
            "SELECT e164 FROM phone_numbers WHERE agent_id = :aid AND released_at IS NULL "
            "ORDER BY created_at, id"
        ),
        {"aid": agent_id},
    )
    return [str(row[0]) for row in rows]


async def tenant_rented_numbers(session: AsyncSession) -> list[str]:
    """Every unreleased number of the session's tenant: what the declaration is prefilled with."""
    rows = await session.execute(
        text("SELECT e164 FROM phone_numbers WHERE released_at IS NULL ORDER BY created_at, id")
    )
    return [str(row[0]) for row in rows]


#: Every outbound dial the tenant can place, as `a2p_dial_blocker` would be asked it: each
#: calling agent with no number chosen, and each campaign that has not ended with its chosen
#: number and its own engine agent. An answering-only agent is refused every dial but a
#: test call to the owner, which the gate exempts, so it presents nothing to declare.
_OUTBOUND_DIALS_SQL = text(
    "SELECT a.id, NULL::uuid, NULL::text, a.created_at FROM agents a "
    "WHERE a.deleted_at IS NULL AND a.direction <> 'inbound' "
    "UNION ALL "
    "SELECT c.agent_id, c.number_id, c.engine_agent_ref, c.created_at FROM campaigns c "
    "JOIN agents a ON a.id = c.agent_id "
    "WHERE a.deleted_at IS NULL AND a.direction <> 'inbound' AND c.archived_at IS NULL "
    "AND c.status IN ('draft', 'scheduled', 'running', 'paused') "
    "ORDER BY 4"
)


async def outbound_presented_numbers(session: AsyncSession) -> list[str]:
    """The numbers the tenant's outbound dials present: what readiness and the confirmation
    screen ask about, oldest dial first, each number once.

    The dial gate's own set (`agents.service.presented_caller_ids`) rather than the numbers
    bound to calling agents, which is wrong both ways: an agent with none borrows a client
    number, and a campaign may call from a number its agent does not hold."""
    # Imported here: `agents.service` imports this module at import time.
    from apps.api.agents.service import presented_caller_ids

    seen: dict[str, None] = {}
    for agent_id, number_id, campaign_ref, _ in (await session.execute(_OUTBOUND_DIALS_SQL)).all():
        for cli in await presented_caller_ids(
            session,
            agent_id=agent_id,
            number_id=number_id,
            campaign_ref=str(campaign_ref) if campaign_ref else None,
        ):
            seen.setdefault(cli)
    return list(seen)


async def outbound_in_use(session: AsyncSession) -> bool:
    """Does the session's tenant have an agent that places calls?"""
    row = await session.execute(
        text("SELECT 1 FROM agents WHERE deleted_at IS NULL AND direction <> 'inbound' LIMIT 1")
    )
    return row.first() is not None


#: How far back `_still_declared` reads. A tenant re-declares a handful of times a year.
_HISTORY_LIMIT: Final = 50


async def _still_declared(
    session: AsyncSession, *, tenant_id: UUID, latest: Declaration, today: date | None
) -> frozenset[str]:
    """The numbers of a future-dated latest declaration that an earlier one already covers.

    A confirmation is dated the day it is made, but the gate does not rely on it: a row
    dated later must not stop the numbers an earlier row already covers. Only
    numbers BOTH rows list carry over (the newer list is the client's current statement),
    and nothing carries past a withdrawal.
    """
    rows = await session.execute(
        text(
            "SELECT state, notified_on, declared_clis, attestation_version "
            "FROM autodialer_notices WHERE tenant_id = :tid "
            "ORDER BY created_at DESC, id DESC LIMIT :limit"
        ),
        {"tid": tenant_id, "limit": _HISTORY_LIMIT},
    )
    for state, notified_on, clis, version in list(rows)[1:]:
        if str(state) == "withdrawn":
            return frozenset()
        if _covers(version) and notified_on <= (today or ist_today()):
            return frozenset(clis or ()) & frozenset(latest.declared_clis)
    return frozenset()


async def a2p_declaration_blocker(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    caller_ids: Sequence[str],
    today: date | None = None,
) -> tuple[str, str] | None:
    """`(rule, reason)` if the declaration does not cover `caller_ids`, else None.

    Asks only whether the declaration covers the numbers; whether the rule is in force yet
    is `a2p_dial_blocker`'s question. An empty `caller_ids` with a live declaration is
    refused as undeclared: a call whose number we cannot name is not one we can show was
    declared.
    """
    declaration = await read_declaration(session, tenant_id=tenant_id)
    if not declaration.recorded or declaration.state != "notified" or not declaration.attested:
        return (A2P_DECLARATION_MISSING_RULE, A2P_DECLARATION_MISSING_REASON)
    if not declaration.is_effective(today=today):
        assert declaration.notified_on is not None
        carried = await _still_declared(
            session, tenant_id=tenant_id, latest=declaration, today=today
        )
        if caller_ids and all(cli in carried for cli in caller_ids):
            return None
        return (
            A2P_DECLARATION_NOT_YET_EFFECTIVE_RULE,
            a2p_declaration_not_yet_effective_reason(declaration.notified_on),
        )
    if not caller_ids or any(cli not in declaration.declared_clis for cli in caller_ids):
        return (A2P_NUMBER_UNDECLARED_RULE, A2P_NUMBER_UNDECLARED_REASON)
    return None


async def a2p_dial_blocker(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    agent_id: UUID,
    trial_call: bool,
    own_number_attested: bool,
    number_id: UUID | None = None,
    campaign_ref: str | None = None,
    line: LineDial | None = None,
) -> tuple[str, str] | None:
    """The dial gate's question: may this outbound call ring, under the declaration rule?

    * Before `a2p_declaration_enforced_from` (IST): always None.
    * A test call to a number the owner attested as their own is exempt. It rings the
      business itself at its own request, which is not a commercial communication to a
      subscriber, the same reasoning that lets it ring outside 09:00-21:00
      (`check_dispatch`). It may ring from our shared trial number, which no client can
      declare, so gating it would end test calling for every trial.
    * Any other test call rings someone else, often from that shared number, so it is
      refused rather than checked against the agent's numbers it may not use.
    * Every other call is checked against the number the dial would present, chosen as
      `dispatch_call` chooses it: `number_id` is a campaign's chosen number, `campaign_ref`
      the campaign's engine agent it rings through (D-1003), `line` the live inbound line's
      (D-1019). An agent with no number of its own presents the client number lent to it.
      `dispatch_call` asks again of the number it actually presents, which a caller here
      may not know.
    """
    if not enforcement_active():
        return None
    if trial_call:
        if own_number_attested:
            return None
        return (A2P_TEST_CALL_OWN_NUMBER_RULE, A2P_TEST_CALL_OWN_NUMBER_REASON)
    # Imported here: `agents.service` imports this module at import time.
    from apps.api.agents.service import presented_caller_ids

    return await a2p_declaration_blocker(
        session,
        tenant_id=tenant_id,
        caller_ids=await presented_caller_ids(
            session,
            agent_id=agent_id,
            number_id=number_id,
            campaign_ref=campaign_ref,
            through_line=line,
        ),
    )


def declared_cli(raw: str) -> str | None:
    """A number a client typed, in the form `phone_numbers.e164` stores it, or None.

    Everything `normalize_phone` accepts, plus a bare ten-digit 140- or 160-series header,
    which `normalize_phone` refuses because it only guesses the country for a mobile.
    """
    # Imported here: both reach modules that import the compliance package.
    from apps.api.agents.models import series_for_e164
    from apps.api.ingest.service import normalize_phone

    digits = ascii_digits(raw)
    if len(digits) == 10 and not raw.strip().startswith("+"):
        header = "+91" + digits
        if series_for_e164(header) in {"140", "160"}:
            return header
    return normalize_phone(raw)


def _declared_clis(raw: Sequence[str], *, required: bool) -> list[str]:
    """Normalised, de-duplicated in the order given, and refused whole on any bad entry."""
    numbers: list[str] = []
    for entry in raw:
        if not entry.strip():
            continue
        number = declared_cli(entry)
        if number is None:
            raise ProblemError.business_rule(
                "a2p_declaration_number_invalid",
                f"'{entry.strip()[:32]}' is not a number your calls can come from.",
                remediation="Enter each number with its country code, like +91 98480 22338.",
            )
        if number not in numbers:
            numbers.append(number)
    if required and not numbers:
        raise ProblemError.business_rule(
            "a2p_declaration_numbers_missing",
            "Pick at least one calling number.",
            remediation="Tick the numbers your calls come from.",
        )
    if len(numbers) > MAX_DECLARED_CLIS:
        raise ProblemError.business_rule(
            "a2p_declaration_numbers_too_many",
            "That is more numbers than one confirmation can hold.",
            remediation=f"Confirm at most {MAX_DECLARED_CLIS} numbers.",
        )
    return numbers


def assert_current_attestation(attestation_version: int, attestation_sha256: str) -> None:
    """Refuse a screen that showed an older attestation than the one in force."""
    if attestation_version != DECLARATION_VERSION or attestation_sha256 != DECLARATION_TEXT_SHA256:
        raise ProblemError.business_rule(
            "a2p_declaration_version_stale",
            "The confirmation on your screen has changed.",
            remediation="Reload the page, read the confirmation again and confirm.",
        )


def covered_clis(declaration: Declaration) -> tuple[str, ...]:
    """The numbers a declaration authorises: the list of a current, notified one, else none."""
    if declaration.recorded and declaration.state == "notified" and declaration.attested:
        return declaration.declared_clis
    return ()


A2P_DECLARATION_NUMBERS_CHANGED_RULE: Final = "a2p_declaration_numbers_changed"


async def acquisition_declaration(
    session: AsyncSession, *, tenant_id: UUID, acquired: str, shown: Sequence[str]
) -> list[str] | None:
    """The list to record when the client confirms a number as it acquires it (D-1116), or
    None when the confirmation on file already covers it.

    A declaration row is the whole set, not a delta, so the new row is the numbers already
    confirmed plus the acquired one. The attestation covers "the numbers listed", so the
    list the screen showed must be that set: a list that differs (another confirmation or a
    withdrawal landed since the screen loaded) is refused rather than recorded over what the
    person did not see.
    """
    covered = list(covered_clis(await read_declaration(session, tenant_id=tenant_id)))
    if acquired in covered:
        return None
    wanted = [*covered, acquired]
    if set(_declared_clis(shown, required=True)) != set(wanted):
        raise ProblemError.conflict(
            A2P_DECLARATION_NUMBERS_CHANGED_RULE,
            "Your calling numbers changed since this page loaded.",
            remediation="Reload the page and confirm again.",
        )
    return wanted


async def record_declaration(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    recorded_by: UUID,
    attestation_version: int,
    attestation_sha256: str,
    declared_clis: Sequence[str] = (),
    withdraw: bool = False,
    notified_on: date | None = None,
) -> UUID:
    """Append one confirmation or withdrawal. INSERT-only (hard rule 4).

    `notified_on` is the day the client authorised us, today in IST: the client no longer
    states a date of its own (it filed nothing), and `notice_reference` stays NULL on these
    rows for the same reason. The parameter exists for the gate's tests of a dated row.
    A withdrawal need not list numbers, since it retracts the confirmation whole.
    """
    assert_current_attestation(attestation_version, attestation_sha256)
    numbers = _declared_clis(declared_clis, required=not withdraw)
    row_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO autodialer_notices "
            "(id, tenant_id, state, notified_on, declared_clis, "
            "recorded_by, attestation_version, attestation_sha256) "
            "VALUES (:id, :tid, :state, :on, :clis, :by, :version, :sha)"
        ),
        {
            "id": row_id,
            "tid": tenant_id,
            "state": "withdrawn" if withdraw else "notified",
            "on": notified_on or ist_today(),
            "clis": numbers,
            "by": recorded_by,
            "version": attestation_version,
            "sha": attestation_sha256,
        },
    )
    return row_id


__all__ = [
    "A2P_CONFIRMABLE_RULES",
    "A2P_CONFIRM_REMEDIATION",
    "A2P_DECLARATION_MISSING_REASON",
    "A2P_DECLARATION_MISSING_RULE",
    "A2P_DECLARATION_NOT_YET_EFFECTIVE_RULE",
    "A2P_DECLARATION_NUMBERS_CHANGED_RULE",
    "A2P_NUMBER_UNDECLARED_REASON",
    "A2P_NUMBER_UNDECLARED_RULE",
    "A2P_TEST_CALL_OWN_NUMBER_REASON",
    "A2P_TEST_CALL_OWN_NUMBER_RULE",
    "DECLARATION_TEXT",
    "DECLARATION_TEXT_SHA256",
    "DECLARATION_VERSION",
    "MAX_DECLARED_CLIS",
    "NOT_RECORDED",
    "Declaration",
    "DeclarationState",
    "a2p_declaration_blocker",
    "a2p_declaration_not_yet_effective_reason",
    "a2p_dial_blocker",
    "acquisition_declaration",
    "agent_calling_numbers",
    "assert_current_attestation",
    "covered_clis",
    "declared_cli",
    "enforced_from",
    "enforcement_active",
    "ist_today",
    "outbound_in_use",
    "outbound_presented_numbers",
    "read_declaration",
    "record_declaration",
    "tenant_rented_numbers",
]
