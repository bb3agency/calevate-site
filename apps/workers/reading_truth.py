"""What a call's summary, headline and next step say was booked, kept true to what the
platform holds about that call.

The extraction prompt asks for "only what was said and done", and the in-call model is free to
tell a caller "your visit is booked" with no booking behind it (D-749). A summary written from
those words repeats the claim as fact, and the owner reads "Booked a site visit for Saturday"
over a call that booked nothing. The platform knows three such things for certain, so the
prose is checked against them in code rather than trusted to the prompt:

* a call back is booked: a live `scheduled_callbacks` row for this call;
* the call was handed to a person: a `handoff_attempts` row that connected;
* the agent did something: an `action_invocations` row that completed (a calendar booking,
  an order saved to the CRM or a sheet, a link sent).

A clause that claims one of these without its row is corrected, not deleted, where it carries
facts the owner needs: "booked a site visit for Saturday at 5 pm" becomes "agreed a site visit
for Saturday at 5 pm", so the day and the time stay and only the claim that something was put
in a diary goes. A hand-over that never connected has no truthful softer form, so that clause
goes (`step_truth._without_clauses`). A clause about something only asked for, offered or
still to come ("asked to be called back", "will book a visit") is true and is left alone.

The rule is the claim-level check the summarisation literature recommends (each claim checked
against its source, e.g. FECT, arXiv 2508.00889, read 29 Nov 2026), narrowed to the claims the
platform can verify without a model: the vendor docs say a schema guarantees the shape of an
answer, never that its values are true (Gemini structured output, aistudio.google.com/docs/
structured-output, read 29 Nov 2026: "Always validate the final output in your application
code before using it.").

English only: the summary, headline and next step are stored in English, and the language pass
writes the call-language summary from the checked English (`call_translation`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Final
from uuid import UUID

from calevate_shared.calling_window import IST
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.workers.step_truth import clauses, without_clauses

#: `action_invocations.status` values that mean the action did what it is for
#: (`actions/execution.py`); a 2xx `http_…` status is a custom request that succeeded.
COMPLETED_ACTION_STATUSES: Final = frozenset(
    {"delivered", "booked", "link_sent", "crm_saved", "row_added", "row_updated"}
)


@dataclass(frozen=True, slots=True)
class BookedFacts:
    """What the platform holds about what one call booked. No PII."""

    #: The promised instant of the call back booked on this call, when one is live.
    callback_at: datetime | None = None
    callback_booked: bool = False
    #: A hand-over on this call reached a person.
    handed_over: bool = False
    #: An in-call action completed: the only way a booking, an order or a sent link exists.
    acted: bool = False


#: One statement, scoped to the call by its id and the engine's id for the conversation (a
#: call back or an action can be recorded before the `calls` row exists).
_FACTS_SQL: Final = (
    "SELECT "
    "  (SELECT min(s.requested_at) FROM scheduled_callbacks s "
    "     WHERE (s.source_call_id = c.id OR s.source_execution_id = c.engine_call_id) "
    "       AND s.status <> 'cancelled'), "
    "  EXISTS (SELECT 1 FROM handoff_attempts h "
    "          WHERE h.source_call_id = c.id AND h.outcome = 'connected'), "
    "  EXISTS (SELECT 1 FROM action_invocations a WHERE a.call_ref = c.engine_call_id "
    "          AND (a.status = ANY(:done) OR a.status LIKE 'http_2%')) "
    "FROM calls c WHERE c.id = :cid AND c.tenant_id = :tid"
)


async def load_booked_facts(session: AsyncSession, tenant_id: UUID, call_id: UUID) -> BookedFacts:
    row = (
        await session.execute(
            text(_FACTS_SQL),
            {"cid": call_id, "tid": tenant_id, "done": sorted(COMPLETED_ACTION_STATUSES)},
        )
    ).first()
    if row is None:
        return BookedFacts()
    return BookedFacts(
        callback_at=row[0],
        callback_booked=row[0] is not None,
        handed_over=bool(row[1]),
        acted=bool(row[2]),
    )


#: A clause about something asked for, offered, refused or still to come says nothing was
#: booked, and is true whatever the facts.
_NOT_A_CLAIM: Final = re.compile(
    r"\b(?:not|no|never|ask|asks|asked|asking|want|wants|wanted|request\w*|will|would|could|"
    r"can|should|shall|may|might|offer\w*|suggest\w*|tried|try|trying|unable|cannot|if|once|"
    r"until|before|plans?|planned|hope\w*|intend\w*|going\s+to|to\s+be)\b|n[\u2019']t\b",
    re.I,
)
#: The verbs that say something was put in a diary or a system.
_BOOKED_VERB: Final = r"(?:booked|scheduled|reserved|arranged|fixed|placed|registered|set\s+up)"
_CALLBACK_NOUN: Final = r"(?:call[\s-]?backs?|callbacks?|follow[\s-]?up\s+calls?|return\s+calls?)"
_BOOKING_NOUN: Final = (
    r"(?:appointments?|visits?|orders?|bookings?|reservations?|slots?|demos?|demonstrations?|"
    r"consultations?|meetings?|sessions?|deliver(?:y|ies)|pick[\s-]?ups?|test\s+drives?|"
    r"tables?|tickets?|enrol(?:l)?ments?|admissions?|registrations?|installations?)"
)
_CALLBACK_CLAIM: Final = re.compile(
    rf"\b{_CALLBACK_NOUN}\b[^.;]*?\b{_BOOKED_VERB}\b|\b{_BOOKED_VERB}\b[^.;]*?\b{_CALLBACK_NOUN}\b",
    re.I,
)
_BOOKING_CLAIM: Final = re.compile(
    rf"\b{_BOOKING_NOUN}\b[^.;]*?\b{_BOOKED_VERB}\b|\b{_BOOKED_VERB}\b[^.;]*?\b{_BOOKING_NOUN}\b",
    re.I,
)
_HANDOVER_CLAIM: Final = re.compile(
    r"\btransferr(?:ed|ing)\b|\b(?:connected|put\s+through|handed\s+(?:over|off))\b[^.;]*?\bto\b"
    r"[^.;]*?\b(?:person|human|someone|somebody|staff|team|manager|owner|executive|"
    r"representative|colleague|department|expert|specialist|advis[eo]r|member|sales|support)\b",
    re.I,
)
_VERB: Final = re.compile(rf"\b{_BOOKED_VERB}\b", re.I)


def claims(clause: str, facts: BookedFacts) -> frozenset[str]:
    """The kinds of booking `clause` says happened that `facts` do not hold: `callback`,
    `booking`, `handover`. Empty for a clause about something only asked for or to come."""
    if _NOT_A_CLAIM.search(clause):
        return frozenset()
    found: set[str] = set()
    callback = bool(_CALLBACK_CLAIM.search(clause))
    if callback and not facts.callback_booked:
        found.add("callback")
    if not callback and _BOOKING_CLAIM.search(clause) and not facts.acted:
        found.add("booking")
    if _HANDOVER_CLAIM.search(clause) and not facts.handed_over:
        found.add("handover")
    return frozenset(found)


def unsupported(text: str, facts: BookedFacts) -> frozenset[str]:
    """Every kind of booking some clause of `text` claims without the platform holding it."""
    out: set[str] = set()
    for clause in clauses(text):
        out |= claims(clause, facts)
    return frozenset(out)


def checked(text: str, facts: BookedFacts) -> str:
    """`text` with every unsupported claim corrected: a call back or a booking said to be
    booked reads as agreed ("booked a visit for Saturday" becomes "agreed a visit for
    Saturday", so the day and the time stay), and a hand-over that never connected is taken
    out. Unchanged, byte for byte, when nothing claims more than the facts hold."""
    if not text.strip() or not unsupported(text, facts):
        return text
    softened = text
    for clause in clauses(text):
        if claims(clause, facts) & {"callback", "booking"}:
            softened = softened.replace(clause, _VERB.sub("agreed", clause), 1)
    return without_clauses(softened, lambda clause: "handover" in claims(clause, facts))


def callback_words(at: datetime | None) -> str:
    """The booked call back for the owner, in IST (D-709): "Call back booked for Sun 30 Nov,
    6:00 pm". No closing mark, so a purpose can follow."""
    if at is None:
        return "Call back booked"
    local = at.astimezone(IST)
    hour = local.hour % 12 or 12
    half = "am" if local.hour < 12 else "pm"
    return f"Call back booked for {local:%a} {local.day} {local:%b}, {hour}:{local:%M} {half}"


#: The words that only say WHEN in a "Call them back ..." step: what follows them is the
#: call back's purpose ("to answer their question about the price"), which is kept.
_WHEN_WORDS: Final = frozenset(
    {
        "on", "at", "by", "in", "this", "next", "tomorrow", "today", "tonight", "morning",
        "afternoon", "evening", "night", "after", "before", "around", "about", "between", "the",
        "a", "an", "week", "weekend", "day", "days", "later", "soon", "possible", "as", "when",
        "they", "are", "is", "free", "convenient", "asked", "said", "requested", "hours", "hour",
        "minutes", "minute", "o'clock", "am", "pm", "a.m.", "p.m.", "noon", "midday", "or", "and",
        "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "mon", "tue",
        "tues", "wed", "thu", "thur", "thurs", "fri", "sat", "sun", "january", "february", "march",
        "april", "may", "june", "july", "august", "september", "october", "november", "december",
        "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
        "time", "same"
    }
)  # fmt: skip
_CALL_BACK_STEP: Final = re.compile(
    r"^\s*(?:call|ring|phone)\s+(?:back\s+)?(?:them|the\s+caller|the\s+person)?\s*(?:back)?",
    re.I,
)
_LEADS_IN: Final = frozenset({"about", "and", "or", "as", "the", "a", "an"})
_WHEN_TOKEN: Final = re.compile(r"^(?:\d{1,2}(?:[:.]\d{2})?(?:am|pm|st|nd|rd|th)?|[-,])$", re.I)


def _call_back_purpose(step: str) -> str | None:
    """For a step that is a call back ("Call them back tomorrow evening to confirm the
    visit."), what is left after the call back and its time ("to confirm the visit"), empty
    when nothing is; None when the step is not a call back."""
    found = _CALL_BACK_STEP.match(step)
    if found is None or "back" not in found.group(0).lower():
        return None
    words = step[found.end() :].strip().rstrip(".").split()
    cut = 0
    while cut < len(words):
        word = words[cut].strip(",").lower()
        if word in _WHEN_WORDS or _WHEN_TOKEN.match(word) or not word:
            cut += 1
            continue
        break
    # "about", "and" and an article belong to the time only inside it ("at about 6", "in
    # the evening"); at the end of the run they lead into the purpose ("about the visit").
    while 0 < cut < len(words) and words[cut - 1].strip(",").lower() in _LEADS_IN:
        cut -= 1
    return " ".join(words[cut:]).strip(" ,")


def checked_next_step(step: str | None, facts: BookedFacts) -> str | None:
    """The next step as the owner should act on it. A call back the platform booked is the
    booking itself, at the time it will be placed, with the purpose the model gave: never
    the model's "Call them back tomorrow evening", which reads as a call the owner must make
    and can name another time than the one booked. Otherwise every unsupported claim is
    corrected as in `checked`."""
    if facts.callback_booked:
        purpose = _call_back_purpose(step) if step else ""
        if purpose is not None:
            booked = callback_words(facts.callback_at)
            return f"{booked}, {purpose}." if purpose else f"{booked}."
    if not step:
        return step
    return checked(step, facts).strip() or None


def checked_headline(headline: str | None, facts: BookedFacts) -> str | None:
    """The headline with every unsupported claim corrected; None when nothing is left, so
    the caller draws one from the checked summary instead."""
    if not headline:
        return headline
    return checked(headline, facts).strip() or None


__all__ = [
    "COMPLETED_ACTION_STATUSES",
    "BookedFacts",
    "callback_words",
    "checked",
    "checked_headline",
    "checked_next_step",
    "claims",
    "load_booked_facts",
    "unsupported",
]
