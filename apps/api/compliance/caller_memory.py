"""Whether an agent may remember its callers: the switch's gates, not the memory.

`agents.caller_memory_enabled` is followed in one of two ways. ThinnestAI keeps the memory
itself (D-973): its `voice.pastConversations` is published as `recap` or `fresh`
(`engine/thinnest.py`). On our own keys the engine keeps none, so each call brings what our own
calls with that person said, read at that moment (`crm/caller_lookup.earlier_calls`, D-1098),
and switching memory off or erasing the caller stops it at the next call. This module holds
what decides whether the switch may be on and whether it counts: the SPDI refusal (D-507(b)),
the owner's versioned statement (D-513, D-900, D-971), and `MEMORY_ON_SQL`, the one predicate
every reader of the switch uses. It also lists the callers those agents may remember
(`remembered_callers`, W7.3), from our own calls: ThinnestAI offers no per-contact list yet
(Q6), and elsewhere our calls are the memory.

Our own store of notes is retired (D-973): nothing writes or reads `caller_memories` or
`calls.caller_memory_state` any more. Rows written before then are still erased by DPDP
requests and expired on the `caller_memory` clock (`retrieval/caller_erasure.py`,
`workers/retention.py`) and exported with the subject's data (`compliance/export.py`), until
the follow-up migration drops both.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final
from uuid import UUID

from calevate_shared import verticals
from calevate_shared.extraction import OutcomeTag
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.crm.outcomes import normalise

#: Verticals where a note about a caller is SENSITIVE PERSONAL DATA by construction, and
#: where cross-call memory is therefore refused however the agent's switch is set (D-507(b)).
#: They are the types marked `health` in `calevate_shared/verticals.json` (today `clinic`),
#: so a health type added there is refused without a code change.
#:
#: THE QUESTION WAS "IS 'ASKED ABOUT IVF PRICING' HEALTH DATA?" and the honest answer is
#: that it depends on who the business is, which no classifier over free text can be
#: trusted to decide — and being wrong is not recoverable. The SPDI Rules 2011 list is
#: EXHAUSTIVE and includes "physical, physiological and mental health condition" and
#: "medical records and history" (Rule 3), so a memory that a caller enquired about a
#: treatment is, on a clinic, an inference about exactly that.
#:
#: SPDI Rule 5(1) wants consent IN WRITING for collecting sensitive personal data. A phone
#: call cannot give one. So the refusal is not "until we word the notice better" — it is
#: until an instrument exists that a phone call can produce, which is not a code change.
#:
#: ⚠ REPORTED, NOT VERIFIED HERE: the SPDI Rules stand repealed by DPDP §44(2) on a date
#: reported as 13 May 2027 (18 months from the 13 Nov 2025 commencement gazette), which
#: would ALSO be when DPDP §§5-6 (notice and consent) first bind. `meity.gov.in` is
#: egress-blocked from this container, so that schedule comes from the search index of the
#: gazette PDF and from law-firm summaries, not from reading the notification. Whichever
#: regime governs on the day, this list is the conservative side of both, and re-reading
#: the gazette is what would let it shrink.
#:
#: A PROXY AND KNOWN TO BE ONE. `vertical_template` is the extraction schema a tenant
#: STARTED from, so a fertility clinic onboarded as `real_estate` is not caught by it. The
#: copy run's judged `health_business` (`tenancy/business_copy.Capabilities`) is the second
#: signal: it can only ADD a refusal, never lift one, so a clinic judged otherwise is still
#: refused. The per-tenant attestation below is the instrument on the enable path.
SPDI_REFUSED_VERTICALS: Final[frozenset[str]] = verticals.health_keys()


def spdi_refuses_memory(vertical_template: str | None, *, judged_health: bool | None) -> bool:
    """Does D-507(b) refuse cross-call memory for this tenant? Refused on a refused vertical
    template, or when the business is judged to give health care (`judged_health is True`);
    an unjudged business (None) is refused on its template alone.

    ONE PREDICATE, because there are two readers and they must not drift:
    `agents/publishing.set_caller_memory` refuses to switch memory on, and
    `compliance/caller_notice.py` decides whether the client's generated notice may tell
    their callers that the agents remember them. A notice describing processing the switch
    refuses is a false notice, which is the exact defect that module exists to avoid.

    The notice passes `judged_health=None`: the switch's own column, not this predicate,
    decides what the engine recalls (`MEMORY_ON_SQL`), so an agent switched on before its
    business was judged health still remembers callers, and a notice silenced by the
    judgement would hide processing that happens. The judgement refuses switching ON.

    `organizations.vertical_template` is NULLABLE (`tenancy/models.Organization`), and a
    tenant with none on file is NOT refused. The refusal is driven by a POSITIVE signal —
    "this business said it is a clinic" — and an absent column says nothing at all; a NULL
    read as a refusal would disable the feature for accounts created by a path that never
    asked, which is a different decision from the one D-507 took.
    """
    return vertical_template in SPDI_REFUSED_VERTICALS or judged_health is True


#: The sentence a client accepts to switch cross-call memory on, stored nowhere and
#: rendered by the API so the screen and the refusal cannot describe different promises.
#:
#: IT IS AN ATTESTATION AND NOT A CHECKBOX ON A FORM, which is why it is phrased as a
#: statement in the first person about facts only the client knows. It is the per-tenant
#: instrument `SPDI_REFUSED_VERTICALS` above says belongs on the enable path, and the proxy
#: stays above it as the belt: a clinic is refused whatever it attests, because the
#: vertical is a RECORD and an attestation is a CLAIM.
#:
#: VERSIONED like the outbound pledge: the account's row keeps the version it accepted
#: (`organizations.caller_memory_attestation_version`), and a published version is never
#: edited. Version 2 (founder, 27 Oct 2026): the memory sentence moved to the goodbye (D-865).
#: Version 3 (founder, 5 Nov 2026, D-971: "Drop it entirely"): nothing about memory is said on
#: calls, so the client's own written notice is how callers learn it, and the statement says
#: that is what the owner accepts.
CALLER_MEMORY_ATTESTATION_VERSION: Final = 3
CALLER_MEMORY_ATTESTATIONS: Final[dict[int, str]] = {
    1: (
        "I confirm that these calls do not collect health, medical, financial, biometric or "
        "other sensitive personal data about callers, that my business is the Data Fiduciary "
        "for these callers, and that my own privacy notice tells them we keep a short note of "
        "what they ask about. I understand that my agents will say so at the start of every "
        "call, that notes are kept for 180 days, and that a caller may ask for theirs to be "
        "erased."
    ),
    2: (
        "I confirm that these calls do not collect health, medical, financial, biometric or "
        "other sensitive personal data about callers, that my business is the Data Fiduciary "
        "for these callers, and that my own privacy notice tells them we keep a short note of "
        "what they ask about. I understand that my agents will say so before ending each "
        "call, that notes are kept for 180 days, and that a caller may ask for theirs to be "
        "erased."
    ),
    CALLER_MEMORY_ATTESTATION_VERSION: (
        "I confirm that these calls do not collect health, medical, financial, biometric or "
        "other sensitive personal data about callers, that my business is the Data Fiduciary "
        "for these callers, and that my own privacy notice tells them we keep a short note of "
        "what they ask about. I understand that my agents do not tell callers this on the "
        "call, so my own notice is how they learn it, that notes are kept for 180 days, and "
        "that a caller may ask for theirs to be erased."
    ),
}
CALLER_MEMORY_ATTESTATION: Final = CALLER_MEMORY_ATTESTATIONS[CALLER_MEMORY_ATTESTATION_VERSION]

#: AN ACCEPTANCE OF AN OLDER STATEMENT DOES NOT COVER WHAT AGENTS DO NOW (D-900, founder,
#: 27 Oct 2026). Until the owner accepts the current one, the account is treated exactly as
#: one that never accepted: no agent of it remembers callers (the engine is told to start
#: every call fresh), and switching memory on asks for the statement. The agents' own
#: switches are left as the owner set them, so accepting resumes memory on exactly those
#: agents with nothing to remember about which were on.
#:
#: Every reader that decides whether an agent remembers callers uses this fragment over
#: `agents a JOIN organizations o`, never `a.caller_memory_enabled` alone.
MEMORY_ON_SQL: Final = (
    "(a.caller_memory_enabled AND COALESCE(o.caller_memory_attestation_version, 0) >= "
    f"{CALLER_MEMORY_ATTESTATION_VERSION})"
)


def statement_is_current(version: int | None) -> bool:
    """Does an account that accepted statement `version` (None = never) cover memory now?"""
    return version is not None and version >= CALLER_MEMORY_ATTESTATION_VERSION


# --- Remembered callers (W7.3) ---------------------------------------------------------

#: The most callers one read returns (`scripts/check_list_bounds.py`).
REMEMBERED_CALLERS_LIMIT: Final = 200

#: The other party of a call `c`: the caller's number, except on a forward that showed the
#: business's own published number (`calls.caller_id_hidden`, D-746), where it is the call-back
#: number filed as the call's live lead, and NULL when there is none. Reading `from_e164` there
#: names the business itself: every forwarded caller would list as one "caller", and Forget
#: would file an erasure for the business's own number, which matches every forwarded call.
_PARTY: Final = (
    "CASE WHEN c.direction <> 'inbound' THEN c.to_e164"
    " WHEN c.caller_id_hidden THEN pl.phone_e164 ELSE c.from_e164 END"
)
_PARTY_LEAD: Final = "LEFT JOIN leads pl ON pl.id = c.lead_id AND pl.deleted_at IS NULL"

#: WHO THE AGENTS MAY REMEMBER, FROM OUR OWN CALLS. The engine keeps the memory (D-973) and
#: has no documented way to list or delete it per contact (ThinnestAI Q6, unanswered), so
#: this lists the callers an agent whose memory is on now (`MEMORY_ON_SQL`) has spoken to,
#: one row per caller and agent: what it may remember, not what it holds. Whether the
#: switch was on for each earlier call is not recorded anywhere, so it is not asked.
#: The number leaves as its last four digits only (the Find rule, `crm/find.py`).
_REMEMBERED_CALLERS_SQL: Final = (
    "WITH party AS ("
    " SELECT c.id, c.agent_id, COALESCE(c.started_at, c.created_at) AS at,"
    f" {_PARTY} AS phone"
    " FROM calls c JOIN agents a ON a.id = c.agent_id"
    " JOIN organizations o ON o.id = a.tenant_id"
    f" {_PARTY_LEAD}"
    f" WHERE {MEMORY_ON_SQL}"
    "), grouped AS ("
    " SELECT phone, agent_id, count(*) AS calls, max(at) AS last_at,"
    " (array_agg(id ORDER BY at DESC, id DESC))[1] AS last_call_id"
    " FROM party WHERE phone IS NOT NULL GROUP BY phone, agent_id"
    ") "
    "SELECT g.last_call_id, right(g.phone, 4) AS last4, g.calls, g.last_at, a.name,"
    " lc.outcome_tag, l.name AS lead_name "
    "FROM grouped g JOIN agents a ON a.id = g.agent_id"
    " JOIN calls lc ON lc.id = g.last_call_id"
    " LEFT JOIN leads l ON l.id = lc.lead_id "
    "ORDER BY g.last_at DESC, g.last_call_id DESC LIMIT :limit"
)

#: Is any agent of this account remembering callers now?
_ANY_MEMORY_ON_SQL: Final = (
    "SELECT EXISTS (SELECT 1 FROM agents a JOIN organizations o ON o.id = a.tenant_id"
    f" WHERE a.status <> 'archived' AND {MEMORY_ON_SQL})"
)

#: The other party of one of this account's calls: the number an erasure is filed for.
_CALL_PARTY_SQL: Final = f"SELECT {_PARTY} FROM calls c {_PARTY_LEAD} WHERE c.id = :cid"


@dataclass(frozen=True, slots=True)
class RememberedCaller:
    """One caller one agent may remember. No number: `last4` only."""

    #: The caller's latest call with this agent: the handle "Forget this caller" is sent by,
    #: so no number travels in a URL or a request body (hard rule 6).
    call_id: UUID
    last4: str
    lead_name: str | None
    agent_name: str
    calls: int
    last_call_at: datetime
    last_outcome: OutcomeTag | None


@dataclass(frozen=True, slots=True)
class RememberedCallers:
    memory_on: bool
    callers: tuple[RememberedCaller, ...]
    #: More callers than `REMEMBERED_CALLERS_LIMIT`: the newest are listed.
    more: bool


async def remembered_callers(
    session: AsyncSession, *, limit: int = REMEMBERED_CALLERS_LIMIT
) -> RememberedCallers:
    """The callers this account's agents may remember, newest first. Tenant-scoped by the
    session (RLS); one row per caller and agent."""
    rows = (await session.execute(text(_REMEMBERED_CALLERS_SQL), {"limit": limit + 1})).all()
    memory_on = bool((await session.execute(text(_ANY_MEMORY_ON_SQL))).scalar())
    return RememberedCallers(
        memory_on=memory_on,
        callers=tuple(
            RememberedCaller(
                call_id=row[0],
                last4=str(row[1]),
                lead_name=row[6],
                agent_name=str(row[4]),
                calls=int(row[2]),
                last_call_at=row[3],
                last_outcome=normalise(row[5]),
            )
            for row in rows[:limit]
        ),
        more=len(rows) > limit,
    )


async def caller_of_call(session: AsyncSession, *, call_id: UUID) -> str | None:
    """The other party's number on one of this account's calls, or None when there is no
    such call, its number is gone (erased already), or it is a forward that showed the
    business's own number and filed no call-back number (`_PARTY`). Never returned to a
    client."""
    value = (await session.execute(text(_CALL_PARTY_SQL), {"cid": call_id})).scalar()
    return str(value) if value else None


__all__ = [
    "CALLER_MEMORY_ATTESTATION",
    "CALLER_MEMORY_ATTESTATIONS",
    "CALLER_MEMORY_ATTESTATION_VERSION",
    "MEMORY_ON_SQL",
    "REMEMBERED_CALLERS_LIMIT",
    "SPDI_REFUSED_VERTICALS",
    "RememberedCaller",
    "RememberedCallers",
    "caller_of_call",
    "remembered_callers",
    "spdi_refuses_memory",
    "statement_is_current",
]
