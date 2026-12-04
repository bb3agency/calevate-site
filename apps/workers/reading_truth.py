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
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any, Final
from uuid import UUID

from calevate_shared.call_words import Live, LivePattern, say, words
from calevate_shared.calling_window import IST
from calevate_shared.extraction import ExtractionField, ExtractionSchemaSpec
from calevate_shared.lead_fields import core_meaning
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.callbacks.on_call import BOOKED_WORDS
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
    #: The call back booked on this call was called off after the call ended, and no other is
    #: live: nobody is owed one, whatever the caller asked for.
    callback_called_off: bool = False
    #: A hand-over on this call reached a person.
    handed_over: bool = False
    #: An in-call action completed: the only way a booking, an order or a sent link exists.
    acted: bool = False


#: Did somebody call off, after the call `c` ended, a call back booked on it? A cancel during
#: the call is the caller changing the time, and says nothing about what they want now.
CALLED_OFF_SQL: Final = (
    "EXISTS (SELECT 1 FROM scheduled_callbacks x "
    "WHERE (x.source_call_id = c.id OR x.source_execution_id = c.engine_call_id) "
    "AND x.status = 'cancelled' AND x.settled_at > c.ended_at)"
)

#: One statement, scoped to the call by its id and the engine's id for the conversation (a
#: call back or an action can be recorded before the `calls` row exists).
_FACTS_SQL: Final = (
    "SELECT "
    "  (SELECT min(s.requested_at) FROM scheduled_callbacks s "
    "     WHERE (s.source_call_id = c.id OR s.source_execution_id = c.engine_call_id) "
    "       AND s.status <> 'cancelled'), "
    f"  {CALLED_OFF_SQL}, "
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
        callback_called_off=row[0] is None and bool(row[1]),
        handed_over=bool(row[2]),
        acted=bool(row[3]),
    )


#: A clause about something asked for, offered, refused or still to come says nothing was
#: booked, and is true whatever the facts.
_NOT_A_CLAIM: Final = LivePattern(lambda: say("reading_truth._NOT_A_CLAIM"), re.I)


def _booked_verb() -> str:
    """The verbs that say something was put in a diary or a system."""
    return f"(?:{say('reading_truth._BOOKED_VERB')})"


def _claim(noun_key: str) -> str:
    """A clause naming the noun of `noun_key` and a booked verb, in either order."""
    noun, verb = f"(?:{say(noun_key)})", _booked_verb()
    return rf"\b{noun}\b[^.;]*?\b{verb}\b|\b{verb}\b[^.;]*?\b{noun}\b"


_CALLBACK_CLAIM: Final = LivePattern(lambda: _claim("reading_truth._CALLBACK_NOUN"), re.I)
_BOOKING_CLAIM: Final = LivePattern(lambda: _claim("reading_truth._BOOKING_NOUN"), re.I)
_HANDOVER_CLAIM: Final = LivePattern(lambda: say("reading_truth._HANDOVER_CLAIM"), re.I)
_VERB: Final = LivePattern(lambda: rf"\b{_booked_verb()}\b", re.I)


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


def day_words(day: date) -> str:
    """A day as the owner reads one: "Mon 7 Dec"."""
    return f"{day:%a} {day.day} {day:%b}"


def slot_words(at: datetime) -> str:
    """An instant as the owner reads one, in IST (D-709): "Mon 7 Dec, 12:30 pm"."""
    local = at.astimezone(IST)
    hour = local.hour % 12 or 12
    half = "am" if local.hour < 12 else "pm"
    return f"{day_words(local.date())}, {hour}:{local:%M} {half}"


def callback_words(at: datetime | None) -> str:
    """The booked call back for the owner: "Call back booked for Sun 30 Nov, 6:00 pm". No
    closing mark, so a purpose can follow."""
    if at is None:
        return BOOKED_WORDS
    return f"{BOOKED_WORDS} for {slot_words(at)}"


def _callback_field(field: ExtractionField, *, asked: bool) -> bool:
    """Does this field hold when to call the person back? A field named for it ("Call back
    time", `core_meaning`), or the core preferred time on a call where a call back was asked
    for or booked: there the time the caller named is the call back's."""
    if field.type not in ("text", "date"):
        return False
    named = core_meaning(field.label) == "preferred_time"
    return named or (asked and field.key == "preferred_time")


def callback_times(
    data: Mapping[str, Any],
    spec: ExtractionSchemaSpec,
    facts: BookedFacts,
    *,
    asked: bool,
    requested_day: str | None,
    requested_clock: str | None,
) -> dict[str, Any]:
    """The call-back fields the caller filled, each as the day and time it resolves to.

    The caller's words ("this Monday") read as a time only on the day of the call; the owner
    reads the field days later. So a field that holds when to call back is the booked call
    back's IST slot when this call booked one, else the day (and time) the reading worked out
    from the call's IST date (`requested_callback_date`/`_time`, D-1079), in the owner's
    format ("Mon 7 Dec, 12:30 pm"). A date field takes the ISO day. A field the caller left
    empty stays empty, and words with no resolvable day are kept as said."""
    asked = asked or facts.callback_booked
    out: dict[str, Any] = {}
    for field in spec.fields:
        value = data.get(field.key)
        if value in (None, "") or not _callback_field(field, asked=asked):
            continue
        if facts.callback_at is not None:
            local = facts.callback_at.astimezone(IST)
            out[field.key] = local.date().isoformat() if field.type == "date" else slot_words(local)
        elif requested_day is not None:
            day = date.fromisoformat(requested_day)
            if field.type == "date":
                out[field.key] = day.isoformat()
            elif requested_clock is not None:
                hour, minute = (int(part) for part in requested_clock.split(":"))
                out[field.key] = slot_words(datetime.combine(day, time(hour, minute), IST))
            else:
                out[field.key] = day_words(day)
    return {key: value for key, value in out.items() if value != data.get(key)}


#: The words that only say WHEN in a "Call them back ..." step: what follows them is the
#: call back's purpose ("to answer their question about the price"), which is kept.
_WHEN_WORDS: Final = Live(lambda: frozenset(words("reading_truth._WHEN_WORDS")))
_CALL_BACK_STEP: Final = LivePattern(lambda: say("reading_truth._CALL_BACK_STEP"), re.I)
_LEADS_IN: Final = Live(lambda: frozenset(words("reading_truth._LEADS_IN")))
_WHEN_CLAUSE: Final = Live(lambda: frozenset(words("reading_truth._WHEN_CLAUSE")))
_PURPOSE_OPENS: Final = Live(lambda: frozenset(words("reading_truth._PURPOSE_OPENS")))
_WHEN_TOKEN: Final = LivePattern(lambda: say("reading_truth._WHEN_TOKEN"), re.I)


def _call_back_purpose(step: str) -> str | None:
    """For a step that is a call back ("Call them back tomorrow evening to confirm the
    visit."), what is left after the call back and its time ("to confirm the visit"), empty
    when nothing is; None when the step is not a call back."""
    found = _CALL_BACK_STEP.match(step)
    if found is None or "back" not in found.group(0).lower():
        return None
    words = step[found.end() :].strip().rstrip(".").split()
    when, leads_in = _WHEN_WORDS(), _LEADS_IN()
    cut = 0
    while cut < len(words):
        word = words[cut].strip(",").lower()
        if word in when or _WHEN_TOKEN.match(word) or not word:
            cut += 1
            continue
        break
    # "about", "and" and an article belong to the time only inside it ("at about 6", "in
    # the evening"); at the end of the run they lead into the purpose ("about the visit").
    # "when they have time" is all time, whatever verb it uses, so it runs to the words that
    # open a purpose ("when they have time, to finish the set-up").
    said = [word.strip(",").lower() for word in words]
    opens = _WHEN_CLAUSE()
    if any(word in opens for word in said[: cut + 1]):
        purpose = _PURPOSE_OPENS()
        cut = next((i for i in range(cut, len(words)) if said[i] in purpose), len(words))
        return " ".join(words[cut:]).strip(" ,")
    while 0 < cut < len(words) and words[cut - 1].strip(",").lower() in leads_in:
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
    if facts.callback_called_off and step and _call_back_purpose(step) is not None:
        return None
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
    "CALLED_OFF_SQL",
    "COMPLETED_ACTION_STATUSES",
    "BookedFacts",
    "callback_times",
    "callback_words",
    "checked",
    "checked_headline",
    "checked_next_step",
    "claims",
    "day_words",
    "load_booked_facts",
    "slot_words",
    "unsupported",
]
