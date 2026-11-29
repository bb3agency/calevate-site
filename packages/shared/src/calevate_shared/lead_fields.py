"""The lead details every business gets, and how they combine with a business's own.

A lead's captured details come in two halves (founder decision 15, 10 Oct 2026):

* **The core** — a fixed set every business captures on every call, whatever it sells:
  who called, what they want, when, another number, the language and anything else worth
  a note. What happens next is not a field: the extraction pass writes it for every call
  as `ExtractionOutput.next_step`. The core is defined here, in code, and is never stored
  in an agent's schema, so no client edit, template or generated set can remove it.
* **The business fields** — what THIS business needs on top: a vertical's standard set,
  a set drafted once by AI for a custom business, or whatever the client has made of either
  since. These are the rows of `extraction_schemas.fields` and are versioned there.

The core is COMPOSED IN at read time (`with_core`) rather than written into every stored
version. Writing it would need a data migration over every agent and would make the core a
copy that a stored version could disagree with; composing it means every reader that builds
an extraction spec or a column list asks one function and gets the same answer. The cost is
that each reader must ask — `tests/lead_fields_test.py` pins the readers that build an
extraction spec or a column list.

The stored list of some older agents already holds `need` and `preferred_time` (the old
neutral set for a custom business). Those keys are core keys with the same meaning, so the
core definition wins and the stored copy is dropped on read; values captured under them
stay where they are and keep showing.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any, Final

from calevate_shared.extraction import (
    CALLER_LANGUAGE_KEY,
    CALLER_LANGUAGE_REASON,
    NEED_KEY,
    ExtractionField,
)

#: The fixed core, in display order. Every `reason` is the instruction the extraction model
#: reads (`build_extraction_prompt`). None is required: a wrong-number or silent call
#: correctly captures nothing, and a required miss marks the extraction invalid.
#:
#: Only `other_number` may hold a phone number. `is_phone_field` decides that from the key,
#: label and reason, so the other reasons avoid the words "number", "phone", "mobile" and
#: "contact" on purpose.
CORE_LEAD_FIELDS: Final[tuple[ExtractionField, ...]] = (
    ExtractionField(
        key="name",
        label="Name",
        type="text",
        reason="The caller's own name, as they said it. Not a name the agent used.",
    ),
    ExtractionField(
        key=NEED_KEY,
        label="What they want",
        type="text",
        reason="What the caller wants or why they called, in a few words of their own.",
    ),
    ExtractionField(
        key="preferred_time",
        label="Preferred time",
        type="text",
        reason=(
            "When the caller wants to be called back, visit, collect or be served, in their "
            "own words. Leave empty if they named no time."
        ),
    ),
    ExtractionField(
        key="other_number",
        label="Other number",
        type="text",
        reason=(
            "A different phone number the caller asked to be reached on. Leave empty when "
            "they gave none or meant the number they called from."
        ),
    ),
    # Names no language here: `build_extraction_prompt` gives it the agent's own as examples
    # (`extraction.caller_language_reason`), so no language is the only one a caller can be.
    ExtractionField(
        key=CALLER_LANGUAGE_KEY,
        label="Language",
        type="text",
        reason=CALLER_LANGUAGE_REASON,
    ),
    ExtractionField(
        key="notes",
        label="Notes",
        type="text",
        reason=(
            "Anything else the business should know before calling back that no other "
            "field holds, in one short sentence. Never a copy of the conversation."
        ),
    ),
)

CORE_KEYS: Final[frozenset[str]] = frozenset(f.key for f in CORE_LEAD_FIELDS)

#: The keys the extraction pass answers for every call beside the fields
#: (`build_extraction_prompt`'s "Also include"). A field under one of them would be a
#: second, conflicting value for the same JSON key, so none may be a field key.
OUTPUT_KEYS: Final[frozenset[str]] = frozenset(
    {
        "summary",
        "headline",
        "next_step",
        "sentiment",
        "outcome_tag",
        "business_outcome",
        "out_of_scope",
        "callback_requested",
        "requested_callback_date",
        "requested_callback_time",
        "next_step_by",
        "goal_reason",
        "goal_reached",
        "refusal_reason",
        "unlisted",
    }
)

# `NEED_KEY` (imported above) is the core field a screen shows as "what they want": the one
# the leads table and the call's captured panel lead with. It is defined beside the
# extraction prompt, which gives it its own instruction on an outbound call.


def _as_field(field: ExtractionField | Mapping[str, Any]) -> ExtractionField:
    return field if isinstance(field, ExtractionField) else ExtractionField.model_validate(field)


def business_only(
    fields: Iterable[ExtractionField | Mapping[str, Any]] | None,
) -> list[ExtractionField]:
    """The stored list without any field whose key is a core key, in stored order."""
    return [f for f in (_as_field(raw) for raw in fields or ()) if f.key not in CORE_KEYS]


#: The longest name a client may give a core detail: a column header, not a sentence.
CORE_LABEL_MAX_CHARS: Final = 40


def clean_core_labels(labels: Mapping[str, Any] | None) -> dict[str, str]:
    """A client's own names for the core details, keyed by core key, as stored and served.

    Only the shown name is the client's: the key and the reason the extraction model reads
    stay the platform's, so the caller notice, the one phone-holding field and every reader
    keep one meaning. Unknown keys, blanks and a name equal to the default are dropped (no
    override), each name is trimmed and cut to `CORE_LABEL_MAX_CHARS`, and a name another
    detail already uses keeps the default, so two columns never read the same."""
    defaults = {f.key: f.label for f in CORE_LEAD_FIELDS}
    taken = {label.casefold() for label in defaults.values()}
    out: dict[str, str] = {}
    for key, raw in (labels or {}).items():
        if key not in defaults or not isinstance(raw, str):
            continue
        label = " ".join(raw.split())[:CORE_LABEL_MAX_CHARS].strip()
        if not label or label == defaults[key]:
            continue
        folded = label.casefold()
        if folded in taken and folded != defaults[key].casefold():
            continue
        taken.add(folded)
        out[key] = label
    return out


def core_fields(labels: Mapping[str, str] | None = None) -> list[ExtractionField]:
    """The core as a client sees it: each detail under the client's own name when they have
    one (`clean_core_labels`), its key and reason unchanged."""
    named = clean_core_labels(labels)
    return [
        f.model_copy(update={"label": named[f.key]}) if f.key in named else f
        for f in CORE_LEAD_FIELDS
    ]


def with_core(
    fields: Iterable[ExtractionField | Mapping[str, Any]] | None,
    labels: Mapping[str, str] | None = None,
) -> list[ExtractionField]:
    """The core, then the business fields: what an extraction captures and a lead shows.

    `labels` is the client's names for the core (`core_fields`), for what a person reads;
    an extraction spec is built without them, so the model always reads the platform's."""
    return [*core_fields(labels), *business_only(fields)]


#: The names a business detail goes by when it means a core detail: "Preferred language" is
#: the call's language, "Call back time" the preferred time, "Caller name" the name. Only the
#: core concept with words that add no subject of their own: "App language", "Farm name" and
#: "Shop number" each name something else and stay business details, and so does a
#: "Preferred day" with choices of its own (a visit's weekday or Saturday). Matched against the
#: label folded to lower-case words (`core_meaning`).
_CORE_MEANINGS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    (
        CALLER_LANGUAGE_KEY,
        re.compile(
            r"^(?:(?:preferred|caller|callers|customer|customers|their|call|spoken|"
            r"speaking|conversation)\s+)*language(?:\s+(?:spoken|preferred|preference))?$"
        ),
    ),
    (
        "preferred_time",
        re.compile(
            r"^(?:(?:preferred|requested|best)\s+)?(?:call\s*back|callback)"
            r"(?:\s+(?:time|day|date|day\s+and\s+time|date\s+and\s+time|request(?:ed)?))?$"
            r"|^(?:best\s+time\s+to|when\s+to)\s+call(?:\s+back)?$"
        ),
    ),
    (
        "name",
        re.compile(
            r"^(?:(?:caller|callers|customer|customers|contact|person|persons|lead|their|"
            r"full)\s+)*name$"
        ),
    ),
    (
        "other_number",
        re.compile(
            r"^(?:other|alternate|alternative|another|second|extra)\s+"
            r"(?:phone\s+|mobile\s+|contact\s+)?(?:number|phone|mobile)$"
        ),
    ),
)


def core_meaning(label: str) -> str | None:
    """The key of the core detail a business detail named `label` would duplicate, or None.

    A business field for the call's language beside the core one showed "Language: Telugu"
    and "Preferred Language: English" on one call, the second being the language the person
    wanted an app in: two values under two names for what read as one detail."""
    words = " ".join(re.sub(r"[^a-z0-9]+", " ", label.casefold().replace("'", "")).split())
    for key, pattern in _CORE_MEANINGS:
        if pattern.match(words):
            return key
    return None


__all__ = [
    "CORE_KEYS",
    "CORE_LABEL_MAX_CHARS",
    "CORE_LEAD_FIELDS",
    "NEED_KEY",
    "OUTPUT_KEYS",
    "business_only",
    "clean_core_labels",
    "core_fields",
    "core_meaning",
    "with_core",
]
