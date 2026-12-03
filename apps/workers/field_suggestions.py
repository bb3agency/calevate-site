"""Suggest changes to what one campaign or inbound line notes from what the business sells
and what its callers ask for (D-889, per job since D-1029), and rebuild what an agent asks
after its details changed.

Queued through the outbox by `agents/field_suggestions.queue_pass`. One pass:

1. **Claim** `field_suggestions_state` from `queued` to `running` (compare-and-swap).
2. **Read** the business's details, the job's script, the quick facts, the job's list,
   and the unlisted answers and captured choices of its calls in the last `RECENT_DAYS` days.
   Everything a caller said is redacted first (D-127 G-1/G-2), and the question goes to Gemini only
   (`gemini_only`, D-827's rule for caller words: Sarvam's terms permit training on inputs).
3. **Unchanged?** When these hash the same as the last finished pass, nothing is spent. The
   owner's "Check again" forgets that hash (`queue_pass(force=True)`).
4. **May it spend?** A trial account's pass is ours; every other account's counts against its
   AI allowance (`require_ai_assist`). Used up, or the platform brake on: `skipped`.
5. **Ask once, clean, meter and store** together. The model's answer is never trusted as is:
   `suggestions_from_model` keeps only changes that fit the agent's fields, never removes a
   choice the agent captured recently, never suggests a detail every lead already carries,
   and drops what the owner turned down before.

When the pass ends and finds itself marked `queued` again (something changed while it ran), it
queues the next pass itself.

Nothing here is logged but ids, codes and counts (hard rule 6).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Final
from uuid import UUID

from calevate_shared.business_frame import BUSINESS_KIND
from calevate_shared.call_words import LivePattern, say
from calevate_shared.device_paths import named_platforms
from calevate_shared.extraction import ExtractionField, FieldType, call_level_detail
from calevate_shared.lead_fields import CORE_KEYS, OUTPUT_KEYS, business_only, core_meaning
from calevate_shared.lead_fields import CORE_LEAD_FIELDS as CORE_FIELDS
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents import agent_pass
from apps.api.agents.assist_leg import google_assist_leg
from apps.api.agents.draft_checks import (
    asks_sensitive,
    carries_personal_data,
    clip_words,
    content_words,
    is_filler,
    restates,
    too_wordy,
)
from apps.api.agents.extraction_routes import validate_fields
from apps.api.agents.field_suggestions import (
    CHOICE_MAX,
    HINT_MAX,
    JOB,
    LABEL_MAX,
    MAX_CHOICES,
    REASON_MAX,
    RECENT_DAYS,
    RECOMPILE_COLLECT_JOB,
    SLOTS,
    JobKind,
    Source,
    Suggestion,
    applicable,
    current_fields,
    job_of_payload,
    normalise,
    stored,
    suggestion_fingerprint,
)
from apps.api.agents.models import MAX_FIELD_SUGGESTIONS
from apps.api.agents.owner_plan_shapes import adoption_call, adoption_reason_field
from apps.api.agents.owner_plan_text import NotedDetail, noted_details
from apps.api.agents.script_builder import recompile_collect
from apps.api.billing.ai_quota import new_assist_ref, platform_brake_tripped, require_ai_assist
from apps.api.billing.models import (
    ASSIST_FEATURE_FIELD_SUGGESTIONS,
    ASSIST_FEATURE_FIELD_SUGGESTIONS_ABSORBED,
)
from apps.api.billing.trials import trial_billing_active
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.crm import assist as crm_assist
from apps.api.crm.columns import FIXED_KEYS
from apps.api.db.session import tenant_session
from apps.api.teach.pinned import list_pinned
from apps.workers.lead_fields_draft import _key_for, business_context
from apps.workers.redaction import redact
from apps.workers.script_assist import JsonAnswer, UnusableAnswerError, ask_json

log = get_logger(__name__)

JOB_NAME: Final = JOB
COLLECT_JOB_NAME: Final = RECOMPILE_COLLECT_JOB

TIMEOUT_S: Final = 45.0
MAX_TOKENS: Final = 1500
SCRIPT_CHARS: Final = 5000
FACTS_CHARS: Final = 2000
#: Unlisted answers shown per field, most asked first.
UNLISTED_PER_FIELD: Final = 10
#: Choices a suggested new field may have.
NEW_FIELD_CHOICES: Final = (2, 12)
#: The types a suggested new field may take: what a caller says, typed by its answer.
NEW_FIELD_TYPES: Final = ("text", "enum", "number", "date")

SYSTEM_PROMPT: Final = (
    f"You keep one phone agent's lead details in step with the {BUSINESS_KIND} it works "
    "for. Lead details are what the agent records about each CALLER after a call: what they "
    "asked for and told us about themselves. A choice detail has a fixed list of choices. "
    "You are given what this campaign or line is FOR, the business's own description, the "
    "agent's script, its quick facts, the agent's current lead details, and what callers "
    "recently asked for that none of a detail's choices fitted, with how many callers said "
    "it.\n"
    "A detail earns its place only if the owner would ACT on it after the call to reach what "
    "this campaign or line is for: how interested the person is, what stops them, what to "
    "follow up on, or what qualifies them. Never a status, progress, outcome, result or goal "
    "detail: whether the aim was met and how far the call got are already read from the "
    "script's steps and the agent's outcomes. A question the script "
    "asks only to steer the conversation (which device someone uses, so the agent can give "
    "the right steps) is not a lead detail, unless the owner would act on the answer.\n"
    "Suggest only changes that make the details fit THIS business better, of three kinds:\n"
    "- add_choices: choices a choice detail lacks, for something the business sells or "
    "handles (named in its description, script or facts), or that at least 2 callers asked "
    "for. Write each choice in the same style as the existing ones, at most "
    f"{CHOICE_MAX} characters.\n"
    "- remove_choices: only a choice for something this business plainly does not deal in "
    "at all. Never remove one because it is sold out or rare: the details record what "
    "callers want, which is worth knowing even when the business cannot supply it.\n"
    "- new_field: a detail that serves what this campaign or line is for (source purpose), "
    "that the script asks callers and the owner would act on (source script), or that "
    "callers keep giving and the business would act on (source calls); never business or "
    "facts alone. A new detail records something NONE of the current details records, even "
    "in other words: never a second outcome, status or progress detail beside one already "
    "there, and never a detail whose answer can be read off another one's choices (a yes/no "
    "follow-up beside an outcome with a follow-up choice). When an existing detail nearly "
    "fits, add_choices to it instead. When the current lead details are EMPTY, propose the "
    "starting set: 3 to "
    f"{MAX_FIELD_SUGGESTIONS} new details, each something callers say. "
    "Never a detail for the "
    "caller's name, phone number, preferred time, language, notes or what they want: every "
    "lead already records those. Give a label of 2 to 4 plain words, choices when a short "
    f"fixed list fits ({NEW_FIELD_CHOICES[0]} to {NEW_FIELD_CHOICES[1]}) or none for free "
    "text, a type: date for a day, number for a count or amount, enum when it has choices, "
    "text otherwise, a hint: one sentence telling the note-taker what to record, and "
    "evidence: the "
    "words of what it is for, of the script, or of the callers' answers, that this detail "
    "serves, copied exactly as they are written there. Any other suggestion leaves evidence "
    "empty.\n"
    "For each, reason: one plain English sentence for the owner saying how it helps them act "
    "on what this campaign or line is for, and source: purpose, script, business, facts or "
    "calls. Never invent products the inputs do not mention. "
    "Name no company, brand or technology. At most "
    f"{MAX_FIELD_SUGGESTIONS} suggestions; none at all is a good answer when the details "
    "already fit. Return ONLY JSON: "
    '{"suggestions": [{"kind": str, "field_key": str or null, "label": str or null, '
    '"values": [str], "type": str, "hint": str or null, "reason": str, "source": str, '
    '"evidence": str}]}.'
)

_ANSWER_SCHEMA: Final = {
    "type": "object",
    "properties": {
        "suggestions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": ["add_choices", "remove_choices", "new_field"],
                    },
                    "field_key": {"type": ["string", "null"]},
                    "label": {"type": ["string", "null"]},
                    "values": {"type": "array", "items": {"type": "string"}},
                    "type": {"type": "string", "enum": list(NEW_FIELD_TYPES)},
                    "hint": {"type": ["string", "null"]},
                    "reason": {"type": "string"},
                    "source": {
                        "type": "string",
                        "enum": ["purpose", "script", "business", "facts", "calls"],
                    },
                    "evidence": {"type": "string"},
                },
                "required": [
                    "kind",
                    "field_key",
                    "label",
                    "values",
                    "type",
                    "hint",
                    "reason",
                    "source",
                    "evidence",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["suggestions"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class Inputs:
    """What one pass reads. `unlisted` and `captured` are keyed by field key; `unlisted`
    values are `(redacted words, callers)` and `captured` maps a choice to how often the
    agent recorded it.

    `context` is everything the model reads except the unlisted answers, which `description`
    appends with their caller counts. They are kept apart so `digest` can hash the context
    without the counts: a hash over the sent text would change with every extra caller."""

    context: str
    fields: list[ExtractionField]
    #: The agent's script as the model read it (redacted), which a new detail's evidence
    #: must be found in when its source is the script.
    script: str = ""
    #: What the campaign or line is for (redacted): its main task, purpose and goal, which a
    #: new detail's evidence must be found in when its source is the purpose.
    purpose: str = ""
    unlisted: dict[str, list[tuple[str, int]]] = field(default_factory=dict)
    captured: dict[str, dict[str, int]] = field(default_factory=dict)
    dismissed: frozenset[str] = frozenset()

    @property
    def description(self) -> str:
        """What the model is sent: the context, then the unlisted answers with their counts."""
        if not any(self.unlisted.values()):
            return self.context
        return (
            f"{self.context}\n\nWhat callers asked for that no choice fitted:\n"
            + _unlisted_text(self.unlisted)
        )

    def digest(self) -> str:
        """The hash a later pass compares against. An unlisted answer counts once it has been
        heard twice, so one more caller saying the same thing does not buy another pass."""
        repeated = {
            key: sorted(normalise(said) for said, n in rows if n >= 2)
            for key, rows in self.unlisted.items()
        }
        body = json.dumps(
            {
                "d": self.context,
                "f": [f.model_dump() for f in self.fields],
                "u": repeated,
                "x": sorted(self.dismissed),
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(body.encode()).hexdigest()


def _choices(raw: Any) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in raw if isinstance(raw, list) else []:
        choice = clip_words(item, CHOICE_MAX)
        if choice and normalise(choice) and normalise(choice) not in seen:
            seen.add(normalise(choice))
            out.append(choice)
    return out


def _callers_for(values: list[str], rows: list[tuple[str, int]]) -> int:
    """Calls whose unlisted answer one of `values` would have caught: the same words, or one
    containing the other once spacing and case are ignored ("6 BHK" and "6BHK flat")."""
    wanted = [normalise(v) for v in values]
    return sum(
        n
        for said, n in rows
        if any(w and (w == normalise(said) or w in normalise(said)) for w in wanted)
    )


def suggestions_from_model(raw: dict[str, Any], inputs: Inputs) -> list[Suggestion]:
    """The model's answer as suggestions that can stand, or fewer. Tolerant like
    `business_outcomes_draft.outcomes_from_model`: a malformed or unsafe item is dropped."""
    items = raw.get("suggestions")
    if not isinstance(items, list):
        return []
    by_key = {f.key: f for f in inputs.fields}
    taken = set(by_key) | set(CORE_KEYS) | set(FIXED_KEYS) | set(OUTPUT_KEYS)
    out: list[Suggestion] = []
    ids: set[str] = set()
    for item in items:
        if not isinstance(item, dict) or len(out) >= MAX_FIELD_SUGGESTIONS:
            continue
        suggestion = _one(item, inputs, by_key, taken)
        if suggestion is None or suggestion.id in ids or suggestion.id in inputs.dismissed:
            continue
        if not applicable(suggestion, inputs.fields):
            continue
        if suggestion.field is not None and restates(
            suggestion.field, [*inputs.fields, *(s.field for s in out if s.field is not None)]
        ):
            continue
        ids.add(suggestion.id)
        if suggestion.field is not None:
            taken.add(suggestion.field.key)
        out.append(suggestion)
    return out


def _one(
    item: dict[str, Any],
    inputs: Inputs,
    by_key: dict[str, ExtractionField],
    taken: set[str],
) -> Suggestion | None:
    kind = item.get("kind")
    source = item.get("source")
    reason = clip_words(item.get("reason"), REASON_MAX)
    if source not in ("purpose", "script", "business", "facts", "calls") or not reason:
        return None
    values = _choices(item.get("values"))
    # Offered to an owner and, accepted, written into every later call's notes: a value
    # that is or holds a phone number, an id or a copied mask has no place in either.
    if carries_personal_data(reason, item.get("label"), item.get("hint"), *values):
        return None
    if kind == "new_field":
        # A new detail is a question the agent will ask every caller, so it must serve this
        # job: what it is for, something its script asks, or what callers keep telling it. The
        # business is in general is no reason to ask a caller of an agent that does not.
        if source not in ("purpose", "script", "calls") or not grounded(item, source, inputs):
            return None
        return _new_field(item, values, reason, source, inputs, taken)
    if kind not in ("add_choices", "remove_choices"):
        return None
    target = by_key.get(str(item.get("field_key") or ""))
    if target is None or target.type != "enum":
        return None
    have = {normalise(v): v for v in target.enum_values or []}
    if kind == "add_choices":
        values = [v for v in values if normalise(v) not in have]
        if not values or len(have) + len(values) > MAX_CHOICES:
            return None
        callers = _callers_for(values, inputs.unlisted.get(target.key, []))
        # No caller asked for it, so the business's own words must name it: a choice for
        # something they never mention is the model's guess at what such a business sells.
        if not callers:
            values = [v for v in values if mentioned(v, inputs.context)]
            if not values:
                return None
    else:
        recorded = inputs.captured.get(target.key, {})
        # The stored spelling, and never one the agent captured recently: removing a choice
        # callers are choosing would turn their answers into unlisted ones.
        values = [
            have[normalise(v)]
            for v in values
            if normalise(v) in have and not recorded.get(have[normalise(v)])
        ]
        if not values or len(have) - len(values) < 2:
            return None
        callers = 0
    return Suggestion(
        id=suggestion_fingerprint(kind, target.key, values),
        kind=kind,
        field_key=target.key,
        field_label=target.label,
        values=values,
        reason=reason,
        source=source,
        callers=callers,
    )


def _stems(text: str) -> set[str]:
    return {word.removesuffix("s") for word in content_words(text)}


def mentioned(choice: str, text: str) -> bool:
    """Whether every word that names something in `choice` is in `text`, a plural read as
    its singular ("Blue pens" in a description that sells "blue pen"). A choice of no
    such word ("Yes", "Other", "6") names no product and passes."""
    return _stems(choice) <= _stems(text)


#: The shortest evidence that can tie a detail to the text: a few letters match by chance.
MIN_EVIDENCE_CHARS: Final = 6


def grounded(item: dict[str, Any], source: str, inputs: Inputs) -> bool:
    """Is a new detail's evidence found, as written, in what its `source` names (A-08)? The
    model's own label for where a detail came from is not checked by anything else: a model
    that tagged a detail "script" for a business whose script never asks it got through."""
    evidence = normalise(str(item.get("evidence") or ""))
    if len(evidence) < MIN_EVIDENCE_CHARS:
        return False
    if source == "purpose":
        return evidence in normalise(inputs.purpose)
    if source == "script":
        return evidence in normalise(inputs.script)
    return any(
        evidence in normalise(said) for rows in inputs.unlisted.values() for said, _n in rows
    )


#: Why the adoption detail is offered, as the owner reads it.
ADOPTION_REASON_WHY: Final = (
    "These calls check whether people have started using it; noting why not lets the "
    "campaign's results show what keeps people from starting."
)


#: Why a detail the owner's request lists is offered, as the owner reads it.
NOTED_DETAIL_WHY: Final = "Your request asks the calls to note this."
#: A detail about which device the person has: its choices are the devices the text names.
_DEVICE_DETAIL: Final = LivePattern(lambda: say("field_suggestions._DEVICE_DETAIL"), re.IGNORECASE)


def _offered(field: ExtractionField, reason: str) -> Suggestion:
    values = list(field.enum_values or [])
    return Suggestion(
        id=suggestion_fingerprint("new_field", "", values, field.label),
        kind="new_field",
        field_key=field.key,
        field_label=field.label,
        values=values,
        field=field,
        reason=reason,
        source="purpose",
    )


def _noted_field(
    detail: NotedDetail, purpose: str, taken: list[ExtractionField]
) -> ExtractionField | None:
    """The typed detail the owner's request asks to note: a choice of the options they list
    ("which phone (Android / iPhone)"), or of the devices the text names for a detail about
    the device, else free text. None for a detail already noted under its label."""
    labels = {normalise(f.label) for f in [*taken, *CORE_FIELDS]}
    if normalise(detail.label) in labels or core_meaning(detail.label) is not None:
        return None
    key = _key_for(detail.label, {f.key for f in taken})
    if key is None:
        return None
    choices = list(detail.choices)
    if not choices and _DEVICE_DETAIL.search(detail.label):
        devices = [p.label for p in named_platforms(purpose)]
        choices = devices if len(devices) >= 2 else []
    if choices and "other" not in {c.casefold() for c in choices}:
        choices.append("Other")
    return ExtractionField(
        key=key,
        label=detail.label,
        type="enum" if choices else "text",
        enum_values=choices or None,
        reason=_noted_reason(detail.label),
    )


#: A detail about a language: the core notes the language the call was spoken in, so a
#: language detail the owner names is about something else, and says so to the extractor.
_LANGUAGE_DETAIL: Final = re.compile(r"\blanguages?\b", re.IGNORECASE)


def _noted_reason(label: str) -> str:
    """What the extractor reads for a detail the owner's request names. An "App language"
    the farmer chose in the app was filled with the language the call was spoken in until
    the two were told apart."""
    said = label.casefold()
    if _LANGUAGE_DETAIL.search(label):
        return (
            f"The {said} the person chose or asked for, as they said it. Not the language they "
            "spoke on this call."
        )
    return f"What the person said about it: {said}."


#: The name and reason of the suggestion to stop noting what the owner's request leaves out.
LEFT_OUT_LABEL: Final = "Not in your request's details"
LEFT_OUT_WHY: Final = (
    "Your request lists the details these calls note, and these are not among them. Calls "
    "already made keep what they noted."
)


#: The name and reason of the suggestion to stop noting details that restate the call's own
#: reading: where it got to (the step reading) and whether it met its goal (`calls.goal_reached`).
RESTATING_LABEL: Final = "Already on every call"
RESTATING_WHY: Final = (
    "Every call already records where it got to and whether it met its goal; these repeat "
    "that, and can disagree with it. Calls already made keep what they noted."
)


def _stop_noting(gone: list[str], label: str, reason: str) -> Suggestion | None:
    if not gone:
        return None
    gone = gone[:MAX_CHOICES]
    return Suggestion(
        id=suggestion_fingerprint("remove_fields", "", gone),
        kind="remove_fields",
        field_key="",
        field_label=label,
        values=gone,
        reason=reason,
        source="purpose",
    )


def _left_out(fields: list[ExtractionField], wanted: list[ExtractionField]) -> Suggestion | None:
    """Stop noting each of the job's details that the owner's request does not list
    (`wanted`: the details it names, as the job notes them or as offered)."""
    keys = {f.key for f in wanted}
    labels = {normalise(f.label) for f in wanted}
    gone = [f.label for f in fields if f.key not in keys and normalise(f.label) not in labels]
    return _stop_noting(gone, LEFT_OUT_LABEL, LEFT_OUT_WHY)


def _restating(fields: list[ExtractionField]) -> Suggestion | None:
    """Stop noting the job's judgements of the call itself ("Campaign Goal Met", "Setup
    Progress", "Interaction Outcome"): new lists never get one (`lead_fields_draft.
    fields_from_model`), and a list made before keeps asking the extractor to restate the
    goal verdict and the step reading beside them."""
    gone = [f.label for f in fields if call_level_detail(f.key, f.label)]
    return _stop_noting(gone, RESTATING_LABEL, RESTATING_WHY)


def shape_suggestions(kind: JobKind, inputs: Inputs) -> list[Suggestion]:
    """The details the call needs, offered by code rather than the model:

    * a campaign whose calls check whether people have started using something
      (`owner_plan_shapes`) is offered `ADOPTION_REASON_FIELD`, a typed choice whose counts
      the results page shows (`campaigns/results` reads choice fields), with the person's
      own words kept where no choice fits, its choices the owner's own reasons where they
      list them;
    * each detail the owner's request or task lists to note ("DETAILS TO NOTE: why not using
      yet; which phone (Android / iPhone); how far they got", `owner_plan_text.
      noted_details`), typed as a choice where they list options (28 Nov 2026: all three
      were ignored); one that means a core detail ("Call back", "Preferred language") is
      not, because every call notes the core already (`lead_fields.core_meaning`);
    * when the request lists its details, one suggestion to stop noting the job's details it
      leaves out (`_left_out`). Without it, accepting every detail the request named still
      left the ten the job started with being asked and noted beside them (29 Nov 2026);
      with no such list, one to stop noting the job's judgements of the call itself
      (`_restating`), which repeat its goal verdict and step reading.

    Offered, never added: the job's list changes only when the owner accepts (D-715). A
    detail the job already notes under its key or label is not offered again. At most
    `MAX_FIELD_SUGGESTIONS`, the first place kept for the one to stop noting."""
    out: list[Suggestion] = []
    taken = list(inputs.fields)
    named: list[ExtractionField] = []

    def fits(field: ExtractionField) -> bool:
        if any(f.key == field.key or normalise(f.label) == normalise(field.label) for f in taken):
            return False
        try:
            validate_fields([*taken, field])
        except ProblemError:
            return False
        return True

    if kind == "campaign" and adoption_call(inputs.purpose):
        wanted = adoption_reason_field(inputs.purpose)
        if fits(wanted):
            out.append(_offered(wanted, ADOPTION_REASON_WHY))
        # Noted already, or offered just now: the owner's "why not using yet" is this detail.
        taken.append(wanted)
        named.append(wanted)
    details = noted_details(inputs.purpose)
    for detail in details:
        same = next((f for f in taken if normalise(f.label) == normalise(detail.label)), None)
        if same is not None:
            named.append(same)
            continue
        field = _noted_field(detail, inputs.purpose, taken)
        if field is not None and fits(field):
            out.append(_offered(field, NOTED_DETAIL_WHY))
            taken.append(field)
            named.append(field)
    fields = list(inputs.fields)
    left_out = _left_out(fields, named) if details else _restating(fields)
    if left_out is None:
        return out[:MAX_FIELD_SUGGESTIONS]
    # First, so "Accept all" takes the old details away before it adds the new ones: the
    # list is measured against the engine's box at every save (`notes.save_notes`).
    return [left_out, *out[: MAX_FIELD_SUGGESTIONS - 1]]


def _new_field(
    item: dict[str, Any],
    values: list[str],
    reason: str,
    source: Source,
    inputs: Inputs,
    taken: set[str],
) -> Suggestion | None:
    label = clip_words(item.get("label"), LABEL_MAX)
    key = _key_for(label, set()) if label else None
    # A label that spells a detail the agent or every lead already has ("Name", "BHK" a
    # second time) is that detail again, not a new one; a numbered "name_2" would be a
    # second column for the same answer.
    labels = {normalise(f.label) for f in inputs.fields} | {normalise(f.label) for f in CORE_FIELDS}
    if key is None or key in taken or normalise(label) in labels or core_meaning(label):
        return None
    # A heading the owner reads at a glance, naming something only this business records.
    if is_filler(label) or too_wordy(label) or asks_sensitive(label):
        return None
    # A judgement of the call restates the step reading and the outcome, and disagreed with
    # them on the Rytu Khata call of 28 Nov 2026 (`lead_fields_draft.fields_from_model`).
    if call_level_detail(key, label):
        return None
    low, high = NEW_FIELD_CHOICES
    choices = values if low <= len(values) <= high else []
    asked = item.get("type")
    kind: FieldType = "enum" if choices else ("number" if asked == "number" else "text")
    if not choices and asked == "date":
        kind = "date"
    candidate = ExtractionField(
        key=key,
        label=label,
        type=kind,
        enum_values=choices or None,
        reason=clip_words(item.get("hint"), HINT_MAX),
        required=False,
    )
    try:
        validate_fields([*inputs.fields, candidate])
    except ProblemError:
        return None
    return Suggestion(
        id=suggestion_fingerprint("new_field", "", choices, label),
        kind="new_field",
        field_key=key,
        field_label=label,
        values=choices,
        field=candidate,
        reason=reason,
        source=source,
        callers=0,
    )


def script_text(script: Any) -> str:
    """The business-facing words of a saved script: what it says the business is, sells,
    asks and answers. Read defensively, so an older script shape costs a line, not the pass."""
    if not isinstance(script, dict):
        return ""
    lines: list[str] = []
    for key, title in (
        ("business_line", "The business"),
        ("identity", "Who the agent is"),
        ("goal", "What the agent is for"),
        ("outbound_purpose", "Why it calls"),
    ):
        if script.get(key):
            lines.append(f"{title}: {script[key]}")
    for stage in script.get("stages") or []:
        if isinstance(stage, dict):
            lines.append(f"Step '{stage.get('name', '')}': {stage.get('instruction', '')}")
    for step in script.get("steps") or []:
        if isinstance(step, dict) and step.get("instruction"):
            lines.append(f"Step: {step['instruction']}")
    for faq in script.get("faqs") or []:
        if isinstance(faq, dict):
            lines.append(f"Q: {faq.get('question', '')} A: {faq.get('answer', '')}")
    for objection in script.get("objections") or []:
        if isinstance(objection, dict):
            lines.append(
                f"If a caller says {objection.get('objection', '')}: "
                f"{objection.get('response', '')}"
            )
    if script.get("raw_override"):
        lines.append(f"Script: {script['raw_override']}")
    return "\n".join(" ".join(str(line).split()) for line in lines)


def _table(kind: JobKind) -> str:
    """The job's table, as a conditional of literals so `scripts/check_raw_sql.py` can read it."""
    return "campaigns" if kind == "campaign" else "inbound_lines"


def _aims(kind: JobKind) -> str:
    """What the job is for: a campaign's main task, purpose and goal; a line's main task; and
    the owner's request for either's script."""
    # The owner's request for the script (the open draft's, else the one the saved script was
    # kept from): its "details to note" are offered by `shape_suggestions`.
    request = "COALESCE(j.script_proposal->'ask'->>'instruction', j.script_request)"
    if kind == "campaign":
        return f"j.main_task, j.purpose, j.goal, {request}"
    return f"j.main_task, NULL, NULL, {request}"


def _calls_of(kind: JobKind) -> str:
    return "c.campaign_id = :jid" if kind == "campaign" else "c.inbound_line_id = :jid"


def _purpose_text(aims: list[str], script: Any) -> str:
    """What the job is for, one aim per line: its `_aims`, then its script's goal and why it
    calls."""
    if isinstance(script, dict):
        aims = [
            *aims,
            *(str(script[key]) for key in ("goal", "outbound_purpose") if script.get(key)),
        ]
    return "\n".join(" ".join(aim.split()) for aim in aims)


async def offer_request_details(session: AsyncSession, kind: JobKind, job_id: UUID) -> bool:
    """Put the details the job's request names on offer now, in the caller's transaction:
    `shape_suggestions` before whatever is already waiting (with no details listed, only the
    ones to stop noting). True when the offer changed.

    The owner's own request is read by code and nothing reaches a model, so neither the AI
    allowance nor Pip's consent stands in front of it: on the Rytu Khata campaign of 29 Nov
    2026 a kept request listed five details, and the calls went on noting the ten the
    campaign started with. The model's pass (`suggest_lead_details`) offers the same ones
    again with its own when it runs."""
    row = (
        await session.execute(
            text(
                "SELECT j.script, "
                f"{_aims(kind)}, j.extraction_fields, j.field_suggestions, "
                f"j.field_suggestions_dismissed FROM {_table(kind)} j "
                "WHERE j.id = :jid AND j.archived_at IS NULL FOR UPDATE"
            ),
            {"jid": job_id},
        )
    ).first()
    if row is None:
        return False
    aims = [str(aim) for aim in row[1:5] if aim]
    fields = business_only(row[5] or [])
    waiting = stored(row[6])
    turned_down = {str(d) for d in row[7] or []}
    inputs = Inputs(context="", fields=fields, purpose=redact(_purpose_text(aims, row[0])).text)
    offered = [s for s in shape_suggestions(kind, inputs) if s.id not in turned_down]
    if not noted_details(inputs.purpose):
        # With no list of its own in the request, only the details to stop noting are code's
        # to offer at once; a new detail waits for the pass, which reads the whole job.
        offered = [s for s in offered if s.kind == "remove_fields"]
    # No early return on an empty offer: a waiting suggestion to stop noting was worked out
    # from an earlier request, and kept it would ask to drop details the current one lists.
    labels = {normalise(s.field_label) for s in offered if s.kind == "new_field"}
    ids = {s.id for s in offered}
    kept = [
        s
        for s in waiting
        if s.id not in ids
        # The one to stop noting is worked out afresh against the request just kept, and
        # only code offers one (`shape_suggestions`), so a waiting one is always replaced.
        and s.kind != "remove_fields"
        and not (s.kind == "new_field" and normalise(s.field_label) in labels)
        and applicable(s, fields)
    ]
    suggestions = [*offered, *kept][:MAX_FIELD_SUGGESTIONS]
    if [s.id for s in suggestions] == [s.id for s in waiting]:
        return False
    await session.execute(
        text(
            f"UPDATE {_table(kind)} SET field_suggestions = CAST(:s AS jsonb), "
            "updated_at = now() WHERE id = :jid"
        ),
        {"jid": job_id, "s": json.dumps([s.model_dump(mode="json") for s in suggestions])},
    )
    return True


async def gather(tenant_id: UUID, kind: JobKind, job_id: UUID, *, dismissed: list[str]) -> Inputs:
    description, _vertical = await business_context(tenant_id)
    async with tenant_session(tenant_id) as session:
        job = (
            await session.execute(
                text(
                    # The job's own script, which its calls speak (D-997); a job with none
                    # yet reads its voice's latest saved script, staged or live.
                    "SELECT COALESCE(j.script, pv.structured_script), "
                    f"{_aims(kind)} "
                    f"FROM {_table(kind)} j JOIN agents a ON a.id = j.agent_id "
                    "LEFT JOIN prompt_versions pv "
                    "ON pv.id = COALESCE(a.system_prompt_id, a.live_prompt_id) "
                    "WHERE j.id = :jid"
                ),
                {"jid": job_id},
            )
        ).one()
        script = job[0]
        aims = [str(aim) for aim in job[1:] if aim]
        facts = await list_pinned(session)
        fields = await current_fields(session, kind, job_id)
        choice_keys = [f.key for f in fields if f.type == "enum"]
        unlisted_rows = (
            (
                await session.execute(
                    text(
                        "SELECT kv.key, kv.value FROM call_extractions ce "
                        "JOIN calls c ON c.id = ce.call_id AND c.tenant_id = ce.tenant_id "
                        "CROSS JOIN LATERAL jsonb_each_text(ce.unlisted) AS kv "
                        f"WHERE {_calls_of(kind)} AND ce.unlisted IS NOT NULL "
                        f"AND ce.updated_at > now() - interval '{RECENT_DAYS} days'"
                    ),
                    {"jid": job_id},
                )
            ).all()
            if choice_keys
            else []
        )
        captured_rows = (
            (
                await session.execute(
                    text(
                        "SELECT kv.key, kv.value, count(*) FROM call_extractions ce "
                        "JOIN calls c ON c.id = ce.call_id AND c.tenant_id = ce.tenant_id "
                        "CROSS JOIN LATERAL jsonb_each_text(ce.data) AS kv "
                        f"WHERE {_calls_of(kind)} AND kv.key = ANY(:keys) "
                        f"AND ce.updated_at > now() - interval '{RECENT_DAYS} days' "
                        "GROUP BY kv.key, kv.value"
                    ),
                    {"jid": job_id, "keys": choice_keys},
                )
            ).all()
            if choice_keys
            else []
        )
    unlisted = _aggregate(unlisted_rows, choice_keys)
    captured: dict[str, dict[str, int]] = {}
    for key, value, count in captured_rows:
        captured.setdefault(str(key), {})[str(value)] = int(count)
    quick = "\n".join(f"{f.question}: {f.answer}" if f.question else f.answer for f in facts)
    context, body, purpose = model_view(
        kind,
        purpose=_purpose_text(aims, script),
        description=description,
        script=script_text(script),
        facts=quick,
        fields=fields,
    )
    # The unlisted answers are appended by `Inputs.description`; `_aggregate` redacted them.
    return Inputs(
        context=context,
        script=body,
        purpose=purpose,
        fields=fields,
        unlisted=unlisted,
        captured=captured,
        dismissed=frozenset(dismissed),
    )


def model_view(
    kind: JobKind,
    *,
    purpose: str,
    description: str,
    script: str,
    facts: str,
    fields: list[ExtractionField],
) -> tuple[str, str, str]:
    """What the model reads, the script and the purpose, each redacted WHOLE and only then
    cut to its share. Cut first, a phone number across the cut keeps eight of its ten
    digits, too few for `redact` to know it as a phone, and those reach the model unmasked
    (the defect `copilot_memory._facts_of` had, 0.7.3)."""
    purpose = redact(purpose).text
    script = redact(script).text[:SCRIPT_CHARS] if script else ""
    noun = "campaign" if kind == "campaign" else "line"
    parts = [f"What this {noun} is for:\n{purpose or 'Not written yet.'}", description]
    if script:
        parts.append("The agent's script:\n" + script)
    if facts:
        parts.append("Quick facts:\n" + redact(facts).text[:FACTS_CHARS])
    parts.append("The agent's lead details now:\n" + _fields_text(fields))
    return redact("\n\n".join(parts)).text, script, purpose


def _aggregate(rows: Any, choice_keys: list[str]) -> dict[str, list[tuple[str, int]]]:
    """Unlisted answers per field, one row per distinct answer (spacing and case aside), the
    most asked first. Redacted here: these are callers' words."""
    groups: dict[str, dict[str, tuple[str, int]]] = {}
    for key, said in rows:
        if key not in choice_keys or not said:
            continue
        words = redact(str(said)).text
        bucket = groups.setdefault(str(key), {})
        norm = normalise(words)
        first, n = bucket.get(norm, (words, 0))
        bucket[norm] = (first, n + 1)
    return {
        key: sorted(bucket.values(), key=lambda row: -row[1])[:UNLISTED_PER_FIELD]
        for key, bucket in groups.items()
    }


def _fields_text(fields: list[ExtractionField]) -> str:
    if not fields:
        return "EMPTY: none beyond the details every lead carries. Propose the starting set."
    lines = []
    for f in fields:
        if f.type == "enum":
            lines.append(f"- {f.key} '{f.label}': choices {', '.join(f.enum_values or [])}")
        else:
            lines.append(f"- {f.key} '{f.label}': free {f.type}")
    return "\n".join(lines)


def _unlisted_text(unlisted: dict[str, list[tuple[str, int]]]) -> str:
    return "\n".join(
        f"- {key}: "
        + "; ".join(f"'{said}' ({n} caller{'s' if n != 1 else ''})" for said, n in rows)
        for key, rows in unlisted.items()
        if rows
    )


async def _finish(tenant_id: UUID, kind: JobKind, job_id: UUID, state: str) -> None:
    """Close the pass, or, when it was asked for again while it ran, start the next one."""
    async with tenant_session(tenant_id) as session:
        await agent_pass.finish(
            session, SLOTS[kind], tenant_id=tenant_id, row_id=job_id, state=state
        )


async def _blocked(tenant_id: UUID, *, absorbed: bool) -> bool:
    async with tenant_session(tenant_id) as session:
        if absorbed:
            return await platform_brake_tripped(session)
        try:
            await require_ai_assist(session, tenant_id=tenant_id)
        except ProblemError:
            return True
    return False


async def _store(
    tenant_id: UUID,
    kind: JobKind,
    job_id: UUID,
    inputs: Inputs,
    answer: JsonAnswer[list[Suggestion]] | None,
    *,
    feature: str,
) -> None:
    """Meter the answer and store the suggestions and the inputs hash in ONE transaction."""
    async with tenant_session(tenant_id) as session:
        if answer is not None:
            await crm_assist.meter_earlier(
                session, tenant_id=tenant_id, earlier=answer.earlier, feature=feature
            )
            await crm_assist.meter_assist(
                session,
                tenant_id=tenant_id,
                ref=new_assist_ref(),
                result=answer,
                feature=feature,
                model=answer.model,
            )
        # Read again under the row lock, as `dismiss` takes it: a suggestion the owner turned
        # down while the model was asked would otherwise be offered again until the next pass.
        dismissed = (
            await session.execute(
                text(
                    f"SELECT field_suggestions_dismissed FROM {_table(kind)} "
                    "WHERE id = :jid FOR UPDATE"
                ),
                {"jid": job_id},
            )
        ).scalar()
        turned_down = {str(d) for d in dismissed or []}
        offered = [*shape_suggestions(kind, inputs), *(answer.value if answer is not None else [])]
        labels: set[str] = set()
        suggestions = []
        for s in offered:
            if s.id in turned_down or (
                s.kind == "new_field" and normalise(s.field_label) in labels
            ):
                continue
            labels.add(normalise(s.field_label))
            suggestions.append(s)
        suggestions = suggestions[:MAX_FIELD_SUGGESTIONS]
        closed = (
            await session.execute(
                text(
                    f"UPDATE {_table(kind)} SET field_suggestions = CAST(:s AS jsonb), "
                    "field_suggestions_inputs = :h, "
                    "field_suggestions_state = CASE WHEN field_suggestions_state = 'running' "
                    "  THEN 'done' ELSE field_suggestions_state END, "
                    "field_suggestions_at = now(), updated_at = now() "
                    "WHERE id = :jid RETURNING field_suggestions_state"
                ),
                {
                    "jid": job_id,
                    "h": inputs.digest(),
                    "s": json.dumps([s.model_dump(mode="json") for s in suggestions]),
                },
            )
        ).scalar()
        if closed == "queued":
            await agent_pass.requeue_if_asked(
                session, SLOTS[kind], tenant_id=tenant_id, row_id=job_id
            )


#: Sent back for one repair when the answer had no list of suggestions.
SUGGESTIONS_SHAPE_PROBLEM: Final = (
    "the answer must be an object whose `suggestions` is a list; an empty list when the "
    "details already fit"
)


def _parser(inputs: Inputs) -> Any:
    def parse(raw: dict[str, Any]) -> list[Suggestion] | None:
        # An empty list is a real answer ("the details already fit"); only a malformed one is
        # no answer, so the ladder's repair gets its chance.
        if not isinstance(raw.get("suggestions"), list):
            raise UnusableAnswerError(SUGGESTIONS_SHAPE_PROBLEM)
        return suggestions_from_model(raw, inputs)

    return parse


async def _run(tenant_id: UUID, kind: JobKind, job_id: UUID, *, previous: str | None) -> str:
    async with tenant_session(tenant_id) as session:
        dismissed = (
            await session.execute(
                text(f"SELECT field_suggestions_dismissed FROM {_table(kind)} WHERE id = :jid"),
                {"jid": job_id},
            )
        ).scalar()
        absorbed = await trial_billing_active(session, tenant_id=tenant_id)
    inputs = await gather(tenant_id, kind, job_id, dismissed=[str(d) for d in dismissed or []])
    if previous == inputs.digest():
        await _finish(tenant_id, kind, job_id, "done")
        return "unchanged"
    if await _blocked(tenant_id, absorbed=absorbed):
        await _finish(tenant_id, kind, job_id, "skipped")
        return "skipped"
    feature = (
        ASSIST_FEATURE_FIELD_SUGGESTIONS_ABSORBED if absorbed else ASSIST_FEATURE_FIELD_SUGGESTIONS
    )
    leg = google_assist_leg()
    if not leg.serves_dashboard:
        alert(
            "CORE_LOGIC",
            "lead_suggestions_unavailable",
            detail="The Gemini leg the lead-detail suggestions use cannot serve; none were made.",
            tenant_id=str(tenant_id),
            job_id=str(job_id),
        )
        await _finish(tenant_id, kind, job_id, "failed")
        return "failed"
    try:
        answer: JsonAnswer[list[Suggestion]] = await ask_json(
            inputs.description,
            SYSTEM_PROMPT,
            parse=_parser(inputs),
            azure_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "lead_detail_suggestions",
                    "strict": True,
                    "schema": _ANSWER_SCHEMA,
                },
            },
            tenant_leg=leg,
            max_tokens=MAX_TOKENS,
            task="field_suggestions",
            timeout_s=TIMEOUT_S,
            health_leg="lead_suggestions",
            gemini_only=True,
        )
    except ProblemError as refused:
        async with tenant_session(tenant_id) as session:
            await crm_assist.meter_refusal(
                session, tenant_id=tenant_id, refusal=refused, feature=feature
            )
        await _finish(tenant_id, kind, job_id, "failed")
        log.warning(
            "lead_suggestions_failed",
            extra={"tenant_id": str(tenant_id), "job_id": str(job_id), "code": refused.code},
        )
        return "failed"
    await _store(tenant_id, kind, job_id, inputs, answer, feature=feature)
    return f"stored_{len(answer.value)}"


async def suggest_lead_details(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Claim the job's queued pass, read, ask once, store what can stand."""
    del ctx
    tenant_id = UUID(str(payload["tenant_id"]))
    job = job_of_payload(payload)
    if job is None:
        log.info("lead_suggestions_run", extra={"tenant_id": str(tenant_id), "outcome": "no_job"})
        return "no_job"
    kind, job_id = job
    async with tenant_session(tenant_id) as session:
        claimed, previous = await agent_pass.claim(session, SLOTS[kind], row_id=job_id)
    if not claimed:
        outcome = "not_queued"
    else:
        try:
            outcome = await _run(tenant_id, kind, job_id, previous=previous)
        except Exception:
            log.exception(
                "lead_suggestions_crashed",
                extra={"tenant_id": str(tenant_id), "job_id": str(job_id)},
            )
            await _finish(tenant_id, kind, job_id, "failed")
            outcome = "failed"
    log.info(
        "lead_suggestions_run",
        extra={"tenant_id": str(tenant_id), "job_id": str(job_id), "outcome": outcome},
    )
    return outcome


async def rebuild_collect(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Rebuild what one agent asks callers for after its lead details changed (D-889), and
    republish it when it is live. A refusal from the voice platform keeps the agent on what it
    had and tells an operator; the owner's save already stood."""
    del ctx
    tenant_id = UUID(str(payload["tenant_id"]))
    agent_id = UUID(str(payload["agent_id"]))
    try:
        async with tenant_session(tenant_id) as session:
            version = await recompile_collect(session, tenant_id=tenant_id, agent_id=agent_id)
    except ProblemError as exc:
        log.warning(
            "collect_rebuild_refused", extra={"agent_id": str(agent_id), "reason": exc.code}
        )
        alert(
            "CORE_LOGIC",
            "collect_rebuild_not_delivered",
            detail=(
                "An agent's lead details changed but its script could not be rebuilt with them; "
                "it keeps asking for the previous ones. The reason code says why."
            ),
            tenant_id=str(tenant_id),
            agent_id=str(agent_id),
            reason=exc.code,
        )
        return "refused"
    return "rebuilt" if version is not None else "unchanged"


__all__ = [
    "ADOPTION_REASON_WHY",
    "COLLECT_JOB_NAME",
    "JOB_NAME",
    "SYSTEM_PROMPT",
    "Inputs",
    "gather",
    "mentioned",
    "model_view",
    "offer_request_details",
    "rebuild_collect",
    "script_text",
    "shape_suggestions",
    "suggest_lead_details",
    "suggestions_from_model",
]
