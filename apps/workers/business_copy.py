"""Write one client's business-tailored examples and suggestions (D-827).

Queued through the outbox (`tenancy/business_copy.queue_generation`) when an account is
created, when the owner asks Pip to refresh them, when an operator asks, and by the daily
check (`sweep_business_copies`) for an account whose last look is 15 days old or whose copy
was written under an older `PROMPT_VERSION` (also walked once at worker start after a
version change, `upgrade_business_copies`), and when what the copy is written from changes
(`tenancy/business_copy.queue_on_change`: the business type, profile, facts, overview or
knowledge), after a short settle. One run:

1. **Claim** the account's row (`running_since`, compare-and-swap), so two runs never
   overlap; a claim older than `CLAIM_TTL` belongs to a run that died.
2. **Read the inputs**: everything `lead_fields_draft.business_context` knows about the
   business (profile, facts, type, knowledge titles, agents), the owner's overview, its
   pinned facts, its lead details, its open knowledge gaps and its callers' recent
   unanswered questions. All of it passes through `redact()` (D-127 G-1/G-2); the gap quotes
   are stored redacted already and are redacted again here. Their fingerprint is
   `inputs_hash`; the scheduled check and a change's run stop with `inputs_unchanged` when it
   matches the copy in use.
3. **May it spend?** A trial account's first generation at signup and an operator's refresh
   are ours (`ASSIST_FEATURE_BUSINESS_COPY_ABSORBED`); they stop only on the platform AI
   brake. Everything else is the client's AI allowance (`require_ai_assist`): used up, the
   run stops with `allowance_used_up` and the copy in use stays.
4. **Ask Gemini, and only Gemini** (`script_assist.ask_json(gemini_only=True)`): the inputs
   include callers' questions, and the Sarvam standby's terms permit training on inputs
   (Sarvam ToS s.17.5). The answer must parse as `GeneratedCopy` and pass `copy_problems`;
   one repair; then the parts the repair still gets wrong are left out where the copy can
   do without them (`salvage`), else an honest stop (`answer_unusable`). Every capability
   verdict must quote the owner's own words; one whose quote the code cannot find in them is
   kept as unknown (`ground_capabilities`). A stop keeps the
   copy in use, records its problems on the row for the admin panel (`last_problems`,
   paths and rules only) and raises `business_copy_unavailable` for an operator.
5. **Meter and store together**: the answer's tokens (with the cached-input split the
   ledger records) under the feature step 3 chose, and the new copy, in one transaction.

Nothing here is logged but ids, codes and counts (hard rule 6).
"""

from __future__ import annotations

import copy as copylib
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final, cast
from uuid import UUID

from calevate_shared.business_frame import BUSINESS_KIND
from calevate_shared.call_script import SOUNDS_LIKE_MAX
from calevate_shared.calling_window import ist_wall_clock
from calevate_shared.languages import find_language
from calevate_shared.spoken_guard import generation_guidance
from pydantic import ValidationError
from sqlalchemy import text

from apps.api.admin.capability_overrides import apply_overrides
from apps.api.agents.assist_leg import google_assist_leg
from apps.api.agents.languages import platform_default_language
from apps.api.agents.starters import CATALOGUE, LINE_SETS, vertical_of
from apps.api.billing.ai_quota import (
    new_assist_ref,
    platform_brake_tripped,
    require_ai_assist,
)
from apps.api.billing.models import (
    ASSIST_FEATURE_BUSINESS_COPY,
    ASSIST_FEATURE_BUSINESS_COPY_ABSORBED,
)
from apps.api.billing.trials import trial_billing_active
from apps.api.campaigns.notes import account_fields
from apps.api.copilot.consent import account_content_may_reach_models
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import enqueue, job_id_for
from apps.api.crm import assist as crm_assist
from apps.api.db.base import uuid7
from apps.api.db.session import admin_session, tenant_session, untenanted_session
from apps.api.reliability.service import enqueue_outbox_once
from apps.api.tenancy.business_copy import (
    BOOKING_JOB_KEYS,
    CAPABILITY_KEYS,
    CHIP_MAX,
    CLAIM_TTL,
    CLINIC_WORD_LIST,
    EMPTY_REPAIR,
    LEFT_OUT,
    LINE_MAX,
    MAX_CHIPS,
    MAX_OBJECTIONS,
    MAX_PIP_QUESTIONS,
    MAX_PROBLEMS,
    MAX_QUESTIONS,
    MAX_STEPS,
    MIN_CHIPS,
    MIN_QUESTIONS,
    MIN_STEPS,
    PLACEHOLDER_KEYS,
    PROSE_MAX,
    QUESTION_MAX,
    REFRESH_EVERY,
    SENSITIVE_KINDS,
    SHORT_MAX,
    STARTER_WORD_KEYS,
    GeneratedCopy,
    Placeholders,
    StopReason,
    Trigger,
    copy_problems,
    health_allowed,
    missing_placeholders,
    profile_problems,
    screen_guide_problems,
)
from apps.api.tenancy.models import BUSINESS_COPY_TRIGGERS
from apps.workers.campaign_script_ask import copied_in
from apps.workers.fleet_walk import WalkBudget, resumed_walk
from apps.workers.lead_fields_draft import business_context
from apps.workers.model_tiers import FlexAllowance
from apps.workers.redaction import redact
from apps.workers.script_assist import (
    ANSWER_UNUSABLE_CODE,
    JsonAnswer,
    UnusableAnswerError,
    ask_json,
)

log = get_logger(__name__)

#: The ARQ name; `tenancy/business_copy.JOB` is the enqueue side's spelling.
JOB_NAME: Final = "generate_business_copy"

#: Bumped when the instruction or the shape changes. It is part of `inputs_hash` and stored
#: on the row, so a copy written under an older version is rewritten at once
#: (`upgrade_business_copies`, queued at worker start) rather than at its next 15-day check.
#: Version 4: the capability profile, objections, caller noun and Pip questions.
#: Version 5: the ready-made agents' own words (`StarterWords`, audit of 5 Nov 2026, G1-3).
#: Version 6: the instruction states every rule the checks enforce (the medical words, the
#: symbols, the ellipsis, the spoken push-backs, the line caps), so a first answer can pass.
#: Version 7: "appointment" is no longer a medical word, and the business is not framed as
#: small (`calevate_shared.business_frame.BUSINESS_FRAME`).
#: Version 8: what a caller may ask that the agent must never advise on or must route
#: (`sensitive`, W3.8).
#: Version 9: each capability quotes the owner's words that show it, or is null when none
#: do; "what a business of this kind usually does" is no longer a ground. The owner's
#: overview is read. Every stored profile is judged again once (ours, `_absorbed`).
PROMPT_VERSION: Final = 9

#: The description handed to the model, in characters.
MAX_INPUT_CHARS: Final = 9000
#: The owner's overview ("About the business") is their richest words; capped so one long
#: overview cannot crowd out the rest of the description.
MAX_OVERVIEW_CHARS: Final = 1500
MAX_PINNED_FACTS: Final = 20
MAX_GAPS: Final = 15
MAX_RECENT_QUESTIONS: Final = 15
#: Callers' questions older than this no longer describe what callers ask.
RECENT_QUESTION_DAYS: Final = 30

#: Each request's budget. The answer is a few thousand tokens of JSON; `ask_json` gives the
#: Gemini leg two budgets for the request and its one repair, inside the worker's 300 s.
REQUEST_TIMEOUT_S: Final = 60.0
MAX_ANSWER_TOKENS: Final = 6000


def _flex_for(trigger: Trigger) -> FlexAllowance | None:
    """The daily check's refresh asks on Flex; a run somebody asked for does not
    (`model_tiers.MODEL_CALLS`, D-930)."""
    return FlexAllowance("business_copy_scheduled") if trigger == "scheduled" else None


#: What each placeholder key is, for the instruction. Mirrors `verticalExamples.ts`.
PLACEHOLDER_MEANINGS: Final[dict[str, str]] = {
    "knowledge_title": "the title of a note the owner would write for the agents",
    "knowledge_answer": "an answer the owner would teach for a caller's question",
    "extraction_reason": "why one detail matters, as a clause starting with 'so we can'",
    "script_brief": "what the owner types to have a call script drafted",
    "extraction_label": "one detail the agent writes down about a caller, as a short label",
    "extraction_options": "choices for a pick-one detail, comma separated",
    "end_call_rules": "two rules for ending calls, one per line",
    "lead_search": "what a caller asked for, as the owner would search for it",
    "booking_job_title": (
        "the name of the job where the agent books callers in or takes their orders, 2 to 4 "
        "words, like 'Take bookings'; an empty string when callers neither book nor order"
    ),
    "booking_job_line": (
        "one line saying the agent can check the calendar and book callers in or take their "
        "orders; an empty string when callers neither book nor order"
    ),
    "teach_note": (
        "two or three short sentences the owner types to teach the agents: one fact callers "
        "ask about (a price only if this business tells callers prices), and one thing never "
        "to promise"
    ),
    "business_line": "the business in one line, lower case, like 'a family-run bakery in Guntur'",
    "agent_role": "two sentences in the second person telling the agent its role on the phone",
    "call_goal": "one sentence: what a good call achieves for this business",
    "outbound_purpose": (
        "one sentence the agent says to explain why it is calling, true of anyone this "
        "business calls; never say the person enquired, asked, booked or contacted it"
    ),
    "call_ending": "one sentence: how the agent should end a call",
    "pronounce_word": "a product, place or person name callers of this business say",
    "pronounce_say_as": "how to say that name aloud, in hyphenated syllables",
    "script_change": "one change the owner might ask for in the agent's script",
    "script_change_idea": "another such change, under eight words, starting with a verb",
    "fact_question": "a short question callers ask that has a one-line answer",
    "fact_answer": "the one-line answer to that question, as the agent should give it",
    "test_expectation": "what the agent should have done on a call that went wrong, as an order",
    "campaign_name": "the name of an outbound calling campaign, 2 to 5 words",
    "message_title": "what a WhatsApp message to customers is for, 2 to 4 words",
    "message_body": (
        "that WhatsApp message, one sentence with {{1}} where the customer's name goes, "
        "never at its start or end"
    ),
    "outcome_label": "how one kind of call ended, as a short label, like 'Wants to go ahead'",
    "outcome_meaning": "one sentence saying what that outcome means",
}

_STR: Final[dict[str, object]] = {"type": "string"}


def _strings(minimum: int, maximum: int) -> dict[str, object]:
    return {"type": "array", "items": _STR, "minItems": minimum, "maxItems": maximum}


def _object(properties: dict[str, object]) -> dict[str, object]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def answer_schema(starter_counts: dict[str, int]) -> dict[str, object]:
    """The strict response format: the closed key set of `GeneratedCopy`."""
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "calevate_business_copy",
            "strict": True,
            "schema": _object(
                {
                    "placeholders": _object(dict.fromkeys(PLACEHOLDER_KEYS, _STR)),
                    "steps": {
                        "type": "array",
                        "items": _object({"name": _STR, "example_line": _STR}),
                        "minItems": MIN_STEPS,
                        "maxItems": MAX_STEPS,
                    },
                    "starter_lines": _object(
                        {job: _strings(n, n) for job, n in starter_counts.items()}
                    ),
                    "caller_details": _strings(MIN_CHIPS, MAX_CHIPS),
                    "example_questions": _strings(MIN_QUESTIONS, MAX_QUESTIONS),
                    "screen_guide": _object({"suggested": {"type": "boolean"}, "reason": _STR}),
                    # The quote, then the reason, then the verdict: JSON is generated left
                    # to right, so the grounds are written before the verdict they decide.
                    # Null is an answer: Gemini's and Azure's strict schemas both take a
                    # type union with null (cited in the map, ai-accuracy-2026-11-29).
                    "capabilities": _object(
                        dict.fromkeys(
                            CAPABILITY_KEYS,
                            _object(
                                {
                                    "evidence": _STR,
                                    "reason": _STR,
                                    "applies": {"type": ["boolean", "null"]},
                                }
                            ),
                        )
                    ),
                    "objections": {
                        "type": "array",
                        "items": _object({"caller_says": _STR, "how_to_answer": _STR}),
                        "minItems": 0,
                        "maxItems": MAX_OBJECTIONS,
                    },
                    "caller_noun": _STR,
                    "pip_questions": _strings(0, MAX_PIP_QUESTIONS),
                    "starter_words": _object(dict.fromkeys(STARTER_WORD_KEYS, _STR)),
                    "sensitive": {
                        "type": "array",
                        "items": {"type": "string", "enum": list(SENSITIVE_KINDS)},
                        "minItems": 0,
                        "maxItems": len(SENSITIVE_KINDS),
                    },
                }
            ),
        },
    }


@dataclass(frozen=True, slots=True)
class Inputs:
    """What one run is written from, already redacted."""

    description: str
    #: The BCP-47 tag of the business's main call language.
    language: str
    vertical: str | None
    #: The owner's own description of the business (redacted): a medical word it uses may
    #: appear in the copy whatever the business is judged to be.
    owner_words: str
    #: Each starter job's steps as (title, instruction), for the account's business type.
    starter_steps: dict[str, tuple[tuple[str, str], ...]]
    inputs_hash: str
    #: The lines of `description` that are the owner's own word on what the business does
    #: (`evidence_of`): what a capability verdict must quote.
    evidence: str = ""

    @property
    def starter_counts(self) -> dict[str, int]:
        return {job: len(steps) for job, steps in self.starter_steps.items()}


#: The one place the instruction names the medical words: the check refuses each of them for
#: a business that gives no health care, and "medical words" alone does not tell a model which
#: words those are. Kept apart so a test can show no other part of the prompt leads the model
#: towards them.
MEDICAL_WORDS_RULE: Final = (
    "Use medical or health-care words only when health_business is true or the description "
    "itself uses them; these count as medical words, plurals too: "
    + ", ".join(CLINIC_WORD_LIST)
    + ". For a booking that is not health care say booking, appointment, visit, slot or "
    "meeting. When a "
    "ready-made step below names something this business does not do (a doctor or a "
    "hospital for a business that gives no health care), write its line for what this "
    "business does at that step. "
)


def instruction_for(inputs: Inputs) -> str:
    """The system instruction. Fixed text first and the per-account parts last, so the
    fixed part is a prefix Gemini's implicit cache can reuse."""
    language = find_language(inputs.language)
    language_name = language.english_name if language is not None else inputs.language
    keys = "; ".join(f"{key}: {meaning}" for key, meaning in PLACEHOLDER_MEANINGS.items())
    starters = " ".join(
        f"{job}: "
        + " | ".join(
            f"step {i}: {title} ({instruction})" for i, (title, instruction) in enumerate(steps, 1)
        )
        for job, steps in inputs.starter_steps.items()
    )
    return (
        f"You write the example text one {BUSINESS_KIND} sees in its dashboard for an "
        "AI phone agent: the greyed-out examples inside empty form fields, suggested script "
        "steps, details to ask callers and questions callers ask. Write for THIS business, "
        "from the description you are given: use its own products, services, places and "
        "words where it gives them, and where it does not, write an example that plainly "
        "fits this kind of business. Examples show what to type; they are never facts the "
        "business must stand behind, so invent no offers, discounts or guarantees. "
        "Never copy a person's name, a phone number, an address or anything marked "
        "[redacted] or [phone ...] from the description. "
        "Plain text only: no markdown, bullets, numbering or emoji, and none of these "
        "characters anywhere: * # ` _ ~ | [ ] < >. Never name a technology or AI company "
        "unless the description itself names it. "
        "Everything is in plain English except the spoken lines (every example_line, every "
        "starter line and each objection's caller_says), which are what is said aloud on the "
        "phone, in the main call language named below, the way people speak it, each under "
        f"{SOUNDS_LIKE_MAX} characters, with numbers, prices and times in words: never "
        "digits, rupee signs, slashes or an ellipsis. "
        "Fields: placeholders, one value per key ("
        + keys
        + f"); steps: {MIN_STEPS} to {MAX_STEPS} steps a call with this business goes "
        "through, each a name of 2 to 6 words and an example_line; starter_lines: for each "
        "ready-made script below, exactly one example_line per step, in step order; "
        f"caller_details: {MIN_CHIPS} to {MAX_CHIPS} details the agent may ask a caller for, "
        "1 to 4 words each; example_questions: "
        f"{MIN_QUESTIONS} to {MAX_QUESTIONS} questions callers of this business ask, "
        "favouring the real ones in the description, rewritten without names or numbers; "
        "screen_guide: suggested is true only when this business's callers are often on its "
        "own app or website during the call (installing it, signing up, ordering, paying or "
        "changing a setting), so its phone agent should walk them through it one tap at a "
        "time, and false when its callers just talk, ask or book; reason is one short "
        "sentence to the owner saying what their callers do on screen when suggested, and an "
        "empty string when not. "
        "capabilities: judge what THIS business does with the people who call it, only from "
        "what the description says. For each, evidence first: the words from the description "
        "that show it, copied exactly, never from the business name, its phone agents' names, "
        "the details its agents write down or what callers asked; then reason, one short "
        "sentence to the owner naming what shows it; then applies, true or false when the "
        "evidence shows it, and null with an empty evidence and reason when nothing in the "
        "description shows it. Never judge from what businesses of this kind usually do: the "
        "business type line is evidence for health_business alone, never for bookings, "
        "orders, prices, premises or selling. takes_bookings, "
        "callers book a time, slot, visit or meeting; takes_orders, callers order goods for "
        "pickup or delivery; quotes_prices, the business tells callers its prices; "
        "has_premises, callers come to a place such as a shop, office or site; sells, the "
        "business sells products or services to its callers at all, false for a free app "
        "helping its registered users, a helpline or a charity; health_business, it gives "
        "health or medical care, such as a pharmacy, a diagnostic lab, physiotherapy, "
        "veterinary care or a medical practice. "
        "Every other field must agree with these judgements: when callers neither book nor "
        "order, booking_job_title and booking_job_line are empty strings; when the business "
        "quotes no prices, no example names a price; when it sells nothing, no example "
        "speaks of buying, orders or sales; while one is null, no example takes it for "
        "granted. "
        + MEDICAL_WORDS_RULE
        + f"objections: 0 to {MAX_OBJECTIONS} push-backs this business's callers really raise, "
        "only ones that fit what it does, none rather than a made-up one; caller_says is how "
        "a caller says it, short, in the main call language, and how_to_answer is short "
        "guidance in English. "
        "caller_noun: what this business calls the people on its calls, one to three plain "
        "English words, singular, lower case, such as customer, user, member, student "
        "or client. "
        f"pip_questions: 0 to {MAX_PIP_QUESTIONS} short questions the owner of THIS business "
        "would ask an assistant about its calls, in English. "
        "starter_words: the words this business's ready-made phone agents use, in English, "
        "replacing the trade words in the ready-made scripts below: answer_name, a 1 to 4 "
        "word name for the agent that answers its calls; calling_name, the same for the agent "
        "that calls people on its lists; topics, what its callers ask about, as words after "
        "'help callers with'; capture, the details its agent asks a caller for, in the order "
        "a conversation reaches them, as a clause; caution, the one thing its agent must "
        "never do or promise, as one sentence starting with Never. "
        "sensitive: what this business's callers may ask for or be in that its agent must "
        "never advise on or must send elsewhere at once, judged from what it does, never "
        "from its name alone; each at most once, an empty list when none fits: health_advice, "
        "callers may ask about an illness, a medicine or a treatment; money_advice, callers "
        "may ask what to invest in, borrow, insure or pay in tax; legal_advice, callers may "
        "ask what the law allows them or what to do in a dispute; urgent_danger, a caller may "
        "be hurt, ill or in danger right now and need emergency help. An app, a shop or a "
        "service that only sells or supports has none. "
        f"Keep short values under {SHORT_MAX} characters, one-line values under {LINE_MAX}, "
        f"prose under {PROSE_MAX}, details under {CHIP_MAX} and questions under "
        f"{QUESTION_MAX}; each capability reason under {LINE_MAX}. Only end_call_rules has a "
        "line break, between its two rules. "
        "Return ONLY the JSON object.\n"
        f"Main call language: {language_name}."
        + "\nReady-made scripts: "
        + starters
        + "\n"
        + generation_guidance(inputs.language, inputs.vertical)
    )


def parse_answer(raw: dict[str, Any], *, inputs: Inputs) -> GeneratedCopy:
    """The model's answer as `GeneratedCopy`, or `UnusableAnswerError` naming what to fix,
    which `ask_json` sends back once. Paths and rules only, never the answer's text."""
    grounded, _unsupported = ground_capabilities(raw, inputs.evidence)
    copy, problems = answer_problems(grounded, inputs=inputs)
    if copy is None or problems:
        raise _unusable(problems)
    return copy


# --- grounding the capability profile -----------------------------------------------------

#: Lines of the description that are not the owner's word on what the business does. The
#: name: a business named like a hospital may be a shop, and the business-type suggestion
#: refuses a name alone for the same reason. The agents' names: on an account once given a
#: type by default they were written from that default. The lead details: a type's standard
#: set seeds them. Callers' questions: a caller asking for delivery does not mean the business
#: delivers.
_NOT_EVIDENCE: Final = (
    "Business name:",
    "Phone agent ",
    "Details its agents write down:",
    "Callers asked and the agent could not answer",
    "A caller recently asked:",
)
#: A quote shorter than this proves nothing ("a", "we").
MIN_EVIDENCE_CHARS: Final = 4
#: `lead_fields_draft.business_context`'s line for the type on file.
_TYPE_LINE: Final = "Business type:"
#: The only capabilities the type line may ground (`ground_capabilities`).
_TYPE_GROUNDS: Final = frozenset({"health_business"})
#: Why a verdict was kept as unknown, for the admin panel (`tenancy.explain_problem`).
UNGROUNDED_RULE: Final = "no words of the owner's show it, so it stays unknown"


def evidence_of(description: str) -> str:
    """The lines of the description a capability verdict may quote."""
    return "\n".join(
        line for line in description.splitlines() if not line.startswith(_NOT_EVIDENCE)
    )


def _grounded(quote: object, evidence: str) -> bool:
    return (
        isinstance(quote, str)
        and len(quote.strip()) >= MIN_EVIDENCE_CHARS
        and copied_in(quote, evidence)
    )


def ground_capabilities(raw: dict[str, Any], evidence: str) -> tuple[dict[str, Any], list[str]]:
    """The answer with each capability verdict the owner's words do not show turned back into
    unknown, and the `path: rule` of each one turned back.

    A model told to judge from a thin description fills the gap with what such businesses
    usually do: a guessed True puts a booking or a price in an agent's mouth, a guessed False
    hides a switch the owner may need. So a verdict stands only when its quoted evidence is a
    passage of the owner's details, checked by code (`copied_in`) rather than on the model's
    say-so (platform.claude.com/docs/en/test-and-evaluate/strengthen-guardrails/
    reduce-hallucinations, "Verify with citations", read 29 Nov 2026). The quote is not
    stored; the reason is. An unknown carries no reason, so every unknown reads the same."""
    caps = raw.get("capabilities")
    if not isinstance(caps, dict):
        return raw, []
    # The type a person chose says what every business of that type does, which is health
    # care for a health type and nothing about bookings, orders, prices, premises or selling
    # (a restaurant may take no phone orders; a salon may quote no prices).
    without_type = "\n".join(
        line for line in evidence.splitlines() if not line.startswith(_TYPE_LINE)
    )
    grounded: dict[str, Any] = {}
    unsupported: list[str] = []
    for key, judged in caps.items():
        if not isinstance(judged, dict):
            grounded[key] = judged
            continue
        pool = evidence if key in _TYPE_GROUNDS else without_type
        kept = {k: v for k, v in judged.items() if k != "evidence"}
        if kept.get("applies") is None:
            kept["reason"] = ""
        elif not _grounded(judged.get("evidence"), pool):
            kept = {"reason": "", "applies": None}
            unsupported.append(f"capabilities.{key}.applies: {UNGROUNDED_RULE}")
        grounded[key] = kept
    return {**raw, "capabilities": grounded}, unsupported


def answer_problems(
    raw: dict[str, Any], *, inputs: Inputs, left_out: frozenset[str] = frozenset()
) -> tuple[GeneratedCopy | None, list[str]]:
    """The answer as `GeneratedCopy` (None when it does not have the shape) and every rule
    it breaks, as `path: rule`. `left_out` names the parts `salvage` removed, which are then
    not asked for again."""
    try:
        copy = GeneratedCopy.model_validate(_tidy_caller_noun(_without_empty_booking_job(raw)))
    except ValidationError as invalid:
        return None, [
            f"{'.'.join(str(p) for p in error['loc'])}: {error['type']}"
            for error in invalid.errors(include_input=False, include_url=False)
        ]
    problems = [
        f"placeholders.{key}: missing"
        for key in missing_placeholders(copy.placeholders)
        if f"placeholders.{key}" not in left_out
    ]
    problems += copy_problems(
        copy, health=health_allowed(copy), language=inputs.language, allowed=inputs.owner_words
    )
    if "screen_guide" not in left_out:
        problems += screen_guide_problems(copy)
    problems += [
        problem for problem in profile_problems(copy) if problem.partition(":")[0] not in left_out
    ]
    for job, count in inputs.starter_counts.items():
        given = len(getattr(copy.starter_lines, job))
        if given != count and f"starter_lines.{job}" not in left_out:
            problems.append(f"starter_lines.{job}: exactly {count} lines, one per step")
    return copy, problems


# --- keeping what passed ------------------------------------------------------------------------

#: The lists a refused part is taken out of, and how many items each must keep.
_DROPPABLE_ITEMS: Final[dict[str, int]] = {
    "objections": 0,
    "pip_questions": 0,
    "example_questions": MIN_QUESTIONS,
    "caller_details": MIN_CHIPS,
    "steps": MIN_STEPS,
}
#: Whole parts a stored copy may lack: every reader already treats them as not written yet
#: (a copy from an earlier prompt has none of them). The caller noun is one: every screen
#: and plan that uses it says "person" or "caller" without it, and holding the whole copy on
#: it left a client's profile unjudged on every run (production, 9 Nov 2026).
_DROPPABLE_PARTS: Final = frozenset({"starter_words", "screen_guide", "caller_noun", "sensitive"})
#: The placeholders a stored copy may lack: the screens show their neutral example instead.
#: The first eight are required of every copy, and the booking job must agree with the
#: capabilities, so neither is ever left out.
_DROPPABLE_PLACEHOLDERS: Final = frozenset(
    key
    for key, field in Placeholders.model_fields.items()
    if not field.is_required() and key not in BOOKING_JOB_KEYS
)


def salvage(
    raw: dict[str, Any], problems: list[str], *, inputs: Inputs
) -> tuple[GeneratedCopy, list[str]] | None:
    """The final answer with each refused part taken out, when what is left is a whole copy,
    and the problems that took each part out; None when a refused part cannot go.

    Without this, ONE example line the checks refuse (a digit in a spoken line, a textbook
    word) threw away the whole answer, the capability profile with it, and every scheduled
    run tried and failed again: the profile was never judged. A part the screens can do
    without (an example, a suggestion, a ready-made line set) is left out instead and the
    screens show their neutral example for it. What every screen and plan relies on is
    never left out: the capability judgement, the required placeholders and the booking
    job, which must agree with the judgement."""
    working = copylib.deepcopy(raw)
    removed: set[str] = set()
    why: list[str] = []
    # Each pass removes at least one part or gives up, so the loop ends: a part refused for
    # its shape hides the text rules behind it until it validates, hence more than one pass.
    while _take_out(working, {p.partition(": ")[0] for p in problems}, removed):
        why += problems
        copy, problems = answer_problems(working, inputs=inputs, left_out=frozenset(removed))
        if copy is not None and not problems:
            return copy, why
    return None


def _take_out(working: dict[str, Any], paths: set[str], removed: set[str]) -> bool:
    """Remove each path's part from `working`, recording in `removed` the parts whose absence
    the checks must then accept; False when one may not be removed.

    A path names a part the answer has (it comes from validating or checking that part), so
    the list or object it sits in is there; anything else raises, which the parse's caller
    reads as an unusable answer (`script_assist._parsed`)."""
    drops: dict[str, set[int]] = {}
    this_pass: set[str] = set()
    for path in paths:
        parts = path.split(".")
        head = parts[0]
        if head in _DROPPABLE_ITEMS and len(parts) > 1 and parts[1].isdigit():
            drops.setdefault(head, set()).add(int(parts[1]))
        elif head in _DROPPABLE_PARTS:
            if head in this_pass:
                # A second refused field of a part this pass already took out.
                continue
            if head in removed:
                # Out since an earlier pass and still refused: another pass would remove
                # nothing, so the loop in `salvage` would never end.
                return False
            working[head] = None
            removed.add(head)
            this_pass.add(head)
        elif head == "placeholders" and len(parts) > 1 and parts[1] in _DROPPABLE_PLACEHOLDERS:
            working["placeholders"].pop(parts[1], None)
            removed.add(path)
        elif head == "starter_lines" and len(parts) > 1 and parts[1] in LINE_SETS:
            # One refused line spoils the set: lines are matched to steps by position.
            working["starter_lines"][parts[1]] = []
            removed.add(f"starter_lines.{parts[1]}")
        else:
            return False
    for head, indexes in drops.items():
        kept = [item for i, item in enumerate(working[head]) if i not in indexes]
        if len(kept) < _DROPPABLE_ITEMS[head]:
            return False
        working[head] = kept
    return True


#: Marks a model puts around a word ("Farmer.", '"customer"') that are not the word.
_NOUN_EDGE: Final = re.compile(r"^[\s\"'`.,;:!?]+|[\s\"'`.,;:!?]+$")


def _tidy_caller_noun(raw: dict[str, Any]) -> dict[str, Any]:
    """The caller noun without quotes or a closing mark around it, so a sound word is not
    refused for a stray full stop; anything else is still checked as the model wrote it."""
    noun = raw.get("caller_noun")
    if not isinstance(noun, str):
        return raw
    return {**raw, "caller_noun": _NOUN_EDGE.sub("", noun)}


def _without_empty_booking_job(raw: dict[str, Any]) -> dict[str, Any]:
    """The strict schema makes every key a string, so "no booking job" arrives as "". It is
    stored as absent, which is how every screen already reads a key with nothing in it."""
    placeholders = raw.get("placeholders")
    if not isinstance(placeholders, dict):
        return raw
    kept = {
        key: value
        for key, value in placeholders.items()
        if not (key in BOOKING_JOB_KEYS and isinstance(value, str) and not value.strip())
    }
    return {**raw, "placeholders": kept}


def _unusable(problems: list[str]) -> UnusableAnswerError:
    said = "; ".join(problems[:MAX_PROBLEMS])
    # Field paths and our rule names, never the answer's text (hard rule 6).
    log.warning("business_copy_answer_unusable", extra={"problems": said})
    return UnusableAnswerError(said)


@dataclass(slots=True)
class Attempts:
    """What the parse saw across one run's two answers (`ask_json`: the first, then its one
    repair), so the run can record why it stopped or what it left out."""

    answers: int = 0
    #: The last answer's problems, as `path: rule`.
    problems: list[str] = field(default_factory=list)
    #: The problems that took parts out of a stored copy (`salvage`).
    left_out: list[str] = field(default_factory=list)
    #: The last answer's verdicts kept as unknown for want of the owner's words
    #: (`ground_capabilities`).
    unsupported: list[str] = field(default_factory=list)

    def record(self, *, stored: bool = True) -> list[str]:
        """The problems to keep on the row: what was left out of the stored copy (verdicts
        kept unknown among it), or why the run stopped, naming a repair that came back with
        nothing (only one answer parsed)."""
        if stored and (self.left_out or self.unsupported):
            kept_out = (*self.unsupported, *self.left_out)
            return [f"{LEFT_OUT}{p}" for p in kept_out][:MAX_PROBLEMS]
        if self.answers == 1 and self.problems:
            return [EMPTY_REPAIR, *self.problems][:MAX_PROBLEMS]
        return self.problems[:MAX_PROBLEMS]


def _parser(inputs: Inputs, attempts: Attempts) -> Any:
    """The parse `ask_json` calls on each answer. The first answer's problems go back to the
    model; the repair is the last answer there will be, so the parts it still gets wrong are
    left out where the copy can do without them (`salvage`) rather than losing it whole."""

    def parse(answer: dict[str, Any]) -> GeneratedCopy:
        attempts.answers += 1
        raw, attempts.unsupported = ground_capabilities(answer, inputs.evidence)
        copy, problems = answer_problems(raw, inputs=inputs)
        if copy is not None and not problems:
            attempts.problems = []
            return copy
        attempts.problems = problems[:MAX_PROBLEMS]
        if attempts.answers > 1 and (kept := salvage(raw, problems, inputs=inputs)) is not None:
            attempts.left_out = kept[1]
            log.info(
                "business_copy_parts_left_out",
                extra={"problems": "; ".join(kept[1][:MAX_PROBLEMS])},
            )
            return kept[0]
        raise _unusable(problems)

    return parse


# --- the inputs -------------------------------------------------------------------------------


_MAIN_LANGUAGE: Final = (
    "SELECT language_primary FROM agents WHERE deleted_at IS NULL "
    "GROUP BY language_primary ORDER BY count(*) DESC, min(created_at), language_primary LIMIT 1"
)
#: Before any agent exists, the business's own first language rather than the platform's.
_PROFILE_LANGUAGE: Final = "SELECT languages[1] FROM business_profiles WHERE tenant_id = :tid"
_OVERVIEW: Final = "SELECT overview FROM company_trainings WHERE tenant_id = :tid"
_PINNED: Final = (
    "SELECT question, text FROM kb_facts WHERE pinned AND removed_at IS NULL "
    "ORDER BY position NULLS LAST, created_at, id LIMIT :limit"
)
_OPEN_GAPS: Final = (
    "SELECT topic_label, example_question_redacted FROM knowledge_gaps WHERE status = 'open' "
    "ORDER BY last_seen_at DESC, id LIMIT :limit"
)
_RECENT_QUESTIONS: Final = (
    "SELECT question_redacted FROM knowledge_gap_occurrences "
    "WHERE created_at > now() - make_interval(days => :days) "
    "ORDER BY created_at DESC, id LIMIT :limit"
)


def inputs_hash(*, description: str, language: str, vertical: str | None) -> str:
    """The fingerprint the scheduled check compares: what the model would be told."""
    payload = {
        "v": PROMPT_VERSION,
        "description": description,
        "language": language,
        "vertical": vertical,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


async def gather_inputs(tenant_id: UUID) -> Inputs:
    """Everything the copy is written from, redacted, with its fingerprint."""
    base, vertical = await business_context(tenant_id)
    # Without the type on file and the agents' names: on an account given a type by default
    # both were written from that default, and a default "clinic" must not license medical
    # words for a shop (D-722).
    owner_words, _ = await business_context(tenant_id, include_type=False)
    async with tenant_session(tenant_id) as session:
        language = (
            (await session.execute(text(_MAIN_LANGUAGE))).scalar()
            or (await session.execute(text(_PROFILE_LANGUAGE), {"tid": tenant_id})).scalar()
            or platform_default_language(tenant_id)
        )
        overview = (await session.execute(text(_OVERVIEW), {"tid": tenant_id})).scalar()
        pinned = (await session.execute(text(_PINNED), {"limit": MAX_PINNED_FACTS})).all()
        noted = await account_fields(session)
        gaps = (await session.execute(text(_OPEN_GAPS), {"limit": MAX_GAPS})).all()
        recent = (
            (
                await session.execute(
                    text(_RECENT_QUESTIONS),
                    {"days": RECENT_QUESTION_DAYS, "limit": MAX_RECENT_QUESTIONS},
                )
            )
            .scalars()
            .all()
        )
    lines: list[str] = []
    if overview and str(overview).strip():
        # The owner's "About the business" in their own words: evidence, and owner's words.
        said = redact(" ".join(str(overview).split())[:MAX_OVERVIEW_CHARS]).text
        lines.append(f"About the business, in the owner's words: {said}")
        owner_words = f"{owner_words}\n{lines[-1]}"
    for question, fact in pinned:
        lines.append(f"Pinned fact: {question} {fact}" if question else f"Pinned fact: {fact}")
    labels = sorted({f.label for f in noted})
    if labels:
        lines.append("Details its agents write down: " + ", ".join(labels))
    for topic, example in gaps:
        lines.append(f"Callers asked and the agent could not answer ({topic}): {example}")
    for question in recent:
        lines.append(f"A caller recently asked: {question}")
    extra = redact("\n".join(" ".join(str(line).split()) for line in lines)).text
    description = f"{base}\n{extra}".strip()[:MAX_INPUT_CHARS]
    starter_vertical = vertical_of(vertical)
    starter_steps: dict[str, tuple[tuple[str, str], ...]] = {
        job: tuple(
            (step.title, step.instruction) for step in CATALOGUE[(starter_vertical, job)].steps
        )
        for job in LINE_SETS
    }
    return Inputs(
        description=description,
        language=str(language),
        vertical=vertical,
        owner_words=owner_words,
        starter_steps=starter_steps,
        inputs_hash=inputs_hash(description=description, language=str(language), vertical=vertical),
        evidence=evidence_of(description),
    )


# --- the row ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Claim:
    at: datetime
    previous_hash: str | None
    #: True when the row holds a copy written under an older `PROMPT_VERSION`.
    behind: bool = False


async def _account_open(tenant_id: UUID) -> bool:
    async with tenant_session(tenant_id) as session:
        found = (
            await session.execute(
                text("SELECT 1 FROM organizations WHERE id = :tid AND deleted_at IS NULL"),
                {"tid": tenant_id},
            )
        ).first()
    return found is not None


#: Behind: the copy in use was written under an older prompt, or no copy was ever written
#: because OUR side failed (the checks refused the answer, or the model was unreachable).
#: Either is ours to rewrite daily (`_due`, `_absorbed`). A missing copy stopped by the
#: client's used-up allowance is not: that would hand them free daily generations.
_BEHIND_SQL: Final = (
    "(CASE WHEN generated IS NULL "
    "THEN stop_reason IN ('answer_unusable', 'provider_unavailable') "
    "ELSE prompt_version IS DISTINCT FROM :version END)"
)


async def claim(tenant_id: UUID, trigger: Trigger, *, now: datetime | None = None) -> Claim | None:
    """Take the account's row for one run, or None while another run holds it."""
    at = now or datetime.now(UTC)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO business_copies (id, tenant_id) VALUES (:id, :tid) "
                "ON CONFLICT (tenant_id) DO NOTHING"
            ),
            {"id": uuid7(), "tid": tenant_id},
        )
        row = (
            await session.execute(
                text(
                    "UPDATE business_copies SET running_since = :at, last_trigger = :trigger, "
                    "last_attempt_at = :at, updated_at = now() "
                    "WHERE running_since IS NULL OR running_since < :stale "
                    f"RETURNING inputs_hash, {_BEHIND_SQL}"
                ),
                {
                    "at": at,
                    "trigger": trigger,
                    "stale": at - CLAIM_TTL,
                    "version": PROMPT_VERSION,
                },
            )
        ).first()
    return None if row is None else Claim(at=at, previous_hash=row[0], behind=bool(row[1]))


async def _stop(
    tenant_id: UUID, held: Claim, reason: StopReason, problems: list[str] | None = None
) -> StopReason:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE business_copies SET stop_reason = :reason, running_since = NULL, "
                "last_problems = CAST(:problems AS jsonb), updated_at = now() "
                "WHERE running_since = :at"
            ),
            {
                "reason": reason,
                "problems": json.dumps(problems) if problems else None,
                "at": held.at,
            },
        )
    return reason


async def _release(tenant_id: UUID, held: Claim) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE business_copies SET running_since = NULL, updated_at = now() "
                "WHERE running_since = :at"
            ),
            {"at": held.at},
        )


#: What the operator is told per stop: an answer our checks refused is not a provider outage,
#: and sending the operator to the leg's health for it sent them to the wrong place.
_ALARM_DETAIL: Final[dict[str, str]] = {
    "answer_unusable": (
        "A client's business examples came back from the AI model but did not pass our checks "
        "after one repair, so the copy already in use was kept. The client's Business examples "
        "panel in the admin console lists what failed."
    ),
    "provider_unavailable": (
        "A client's business examples could not be written by the AI model, so the copy "
        "already in use was kept. Check the business_copy leg's health "
        "(ai_provider_degraded); the owner or an operator can refresh once it answers."
    ),
}


def _alarm(tenant_id: UUID, reason: str) -> None:
    alert(
        "WORKER_TERMINAL",
        "business_copy_unavailable",
        detail=_ALARM_DETAIL.get(reason, _ALARM_DETAIL["provider_unavailable"]),
        tenant_id=str(tenant_id),
        reason=reason,
    )


async def _may_spend(tenant_id: UUID, *, absorbed: bool) -> StopReason | None:
    """Why this run may not spend, or None. The allowance decides a client's run; only the
    platform AI brake stops one that is ours."""
    async with tenant_session(tenant_id) as session:
        if absorbed:
            return "ai_paused" if await platform_brake_tripped(session) else None
        try:
            await require_ai_assist(session, tenant_id=tenant_id)
        except ProblemError as refusal:
            return "ai_paused" if refusal.code == "ai_paused_platform_wide" else "allowance_used_up"
    return None


async def _absorbed(tenant_id: UUID, trigger: Trigger, *, behind: bool = False) -> bool:
    """Ours to pay for: an operator's refresh, a trial account's first generation and the
    one after its owner's first brief (D-855), and the check that rewrites a copy because
    OUR prompt changed or our side failed to write the first one (`behind`). Nobody on the
    account asked for that last one, and a used-up allowance would otherwise leave the
    account on an outdated copy."""
    if trigger == "operator" or (trigger == "scheduled" and behind):
        return True
    if trigger not in ("signup", "first_run"):
        return False
    async with tenant_session(tenant_id) as session:
        return await trial_billing_active(session, tenant_id=tenant_id)


async def _store(
    tenant_id: UUID,
    held: Claim,
    inputs: Inputs,
    answer: JsonAnswer[GeneratedCopy],
    *,
    feature: str,
    trigger: Trigger,
    left_out: list[str],
) -> bool:
    """Meter the answer and store the copy in ONE transaction: a copy the ledger does not
    know about, or a charge for a copy that was not stored, are both impossible."""
    async with tenant_session(tenant_id) as session:
        await crm_assist.meter_earlier(
            session, tenant_id=tenant_id, earlier=answer.earlier, feature=feature
        )
        metering = await crm_assist.meter_assist(
            session,
            tenant_id=tenant_id,
            ref=new_assist_ref(),
            result=answer,
            feature=feature,
            model=answer.model,
            service_tier=answer.service_tier,
        )
        # An operator's capability decisions are written over the fresh verdicts, so a
        # regeneration never reverts a correction (`admin/capability_overrides`).
        overrides = (
            await session.execute(
                text("SELECT capability_overrides FROM business_copies WHERE tenant_id = :tid"),
                {"tid": tenant_id},
            )
        ).scalar_one_or_none()
        generated, overrides = apply_overrides(answer.value.model_dump(mode="json"), overrides)
        stored = (
            await session.execute(
                text(
                    "UPDATE business_copies SET generated = CAST(:generated AS jsonb), "
                    "capability_overrides = CAST(:overrides AS jsonb), "
                    "language = :language, model = :model, inputs_hash = :hash, "
                    "prompt_version = :version, generated_at = now(), cost_inr = :cost, "
                    "absorbed = :absorbed, generated_trigger = :trigger, "
                    "last_problems = CAST(:left_out AS jsonb), "
                    "stop_reason = NULL, running_since = NULL, updated_at = now() "
                    "WHERE running_since = :at RETURNING id"
                ),
                {
                    "generated": json.dumps(generated),
                    "overrides": json.dumps(overrides),
                    "language": inputs.language,
                    "model": answer.model,
                    "hash": inputs.inputs_hash,
                    "version": PROMPT_VERSION,
                    "cost": metering.cost_inr,
                    "absorbed": feature == ASSIST_FEATURE_BUSINESS_COPY_ABSORBED,
                    "trigger": trigger,
                    "left_out": json.dumps(left_out) if left_out else None,
                    "at": held.at,
                },
            )
        ).first()
    return stored is not None


async def _run(tenant_id: UUID, trigger: Trigger, held: Claim) -> str:
    inputs = await gather_inputs(tenant_id)
    if trigger in ("scheduled", "changed") and inputs.inputs_hash == held.previous_hash:
        return await _stop(tenant_id, held, "inputs_unchanged")
    absorbed = await _absorbed(tenant_id, trigger, behind=held.behind)
    blocked = await _may_spend(tenant_id, absorbed=absorbed)
    if blocked is not None:
        return await _stop(tenant_id, held, blocked)
    feature = ASSIST_FEATURE_BUSINESS_COPY_ABSORBED if absorbed else ASSIST_FEATURE_BUSINESS_COPY
    leg = google_assist_leg()
    if not leg.serves_dashboard:
        _alarm(tenant_id, "provider_unavailable")
        return await _stop(tenant_id, held, "provider_unavailable")
    attempts = Attempts()
    try:
        answer: JsonAnswer[GeneratedCopy] = await ask_json(
            inputs.description,
            instruction_for(inputs),
            parse=_parser(inputs, attempts),
            azure_format=answer_schema(inputs.starter_counts),
            tenant_leg=leg,
            max_tokens=MAX_ANSWER_TOKENS,
            task="business_copy",
            timeout_s=REQUEST_TIMEOUT_S,
            health_leg="business_copy",
            gemini_only=True,
            flex=_flex_for(trigger),
        )
    except ProblemError as refused:
        async with tenant_session(tenant_id) as session:
            await crm_assist.meter_refusal(
                session, tenant_id=tenant_id, refusal=refused, feature=feature
            )
        reason: StopReason = (
            "answer_unusable" if refused.code == ANSWER_UNUSABLE_CODE else "provider_unavailable"
        )
        _alarm(tenant_id, reason)
        return await _stop(
            tenant_id,
            held,
            reason,
            attempts.record(stored=False) if reason == "answer_unusable" else None,
        )
    if not await _store(
        tenant_id,
        held,
        inputs,
        answer,
        feature=feature,
        trigger=trigger,
        left_out=attempts.record(),
    ):
        # The claim expired under a run that took longer than `CLAIM_TTL`, and another run
        # holds the row: that run's copy stands. The spend is on the ledger either way.
        return "claim_lost"
    return "stored"


#: How often a change's run waits again for a run that holds the row, before leaving the
#: change to the daily check.
MAX_CHANGE_WAITS: Final = 3


async def _wait_until(payload: dict[str, Any], due: datetime) -> None:
    """Deliver this change's run again at `due`. Keyed by the instant, so a repeated delivery
    is one job."""
    await enqueue(
        JOB_NAME,
        {**payload, "due_at": due.isoformat()},
        job_id=job_id_for(JOB_NAME, str(payload["tenant_id"]), due.isoformat()),
        _defer_until=due,
    )


def _due_at(payload: dict[str, Any]) -> datetime | None:
    raw = payload.get("due_at")
    try:
        return None if raw is None else datetime.fromisoformat(str(raw))
    except ValueError:
        return None


async def generate_business_copy(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """One run for one account; returns the outcome it logged."""
    del ctx
    tenant_id = UUID(str(payload["tenant_id"]))
    raw_trigger = str(payload.get("trigger", "refresh"))
    trigger = cast(Trigger, raw_trigger if raw_trigger in BUSINESS_COPY_TRIGGERS else "refresh")
    now = datetime.now(UTC)
    due = _due_at(payload) if trigger == "changed" else None
    if due is not None and due > now:
        # The outbox delivers at once; a change's run waits out its settle here.
        await _wait_until(payload, due)
        outcome = "waiting"
    elif not await _account_open(tenant_id):
        outcome = "account_closed"
    else:
        held = await claim(tenant_id, trigger)
        waits = int(payload.get("waits", 0) or 0)
        if held is None and trigger == "changed" and waits < MAX_CHANGE_WAITS:
            # The run holding the row may have read the inputs before this change.
            await _wait_until({**payload, "waits": waits + 1}, now + CLAIM_TTL)
            outcome = "busy_waiting"
        elif held is None:
            outcome = "busy"
        else:
            try:
                outcome = await _run(tenant_id, trigger, held)
            except Exception:
                await _release(tenant_id, held)
                raise
    log.info(
        "business_copy_run",
        extra={"tenant_id": str(tenant_id), "trigger": trigger, "outcome": outcome},
    )
    return outcome


# --- the 15-day check -------------------------------------------------------------------------

#: Accounts that may be using the platform: being set up, or live.
_DIRECTORY: Final = (
    "SELECT id FROM organizations WHERE deleted_at IS NULL "
    "AND status IN ('onboarding', 'active') ORDER BY id"
)


_ROW_STATE: Final = f"SELECT last_attempt_at, {_BEHIND_SQL}, generated IS NULL FROM business_copies"


async def _due(tenant_id: UUID, *, now: datetime) -> bool:
    """Due when the copy is behind (`_BEHIND_SQL`: an older prompt, or no copy because our
    side failed; any account, trials too: the rewrite is ours, `_absorbed`), or else when it
    is not a trial (founder: trials get no scheduled refresh) and was not looked at for 15
    days. Once an IST day at most, by the key:
    `now` is a UTC instant, whose own date would split an Indian day at 05:30 and let the
    upgrade walk queued by a deploy before then and the 10:44 walk both queue (D-709).

    A behind copy's key also names the prompt version: the key is spent for ever
    (`enqueue_outbox_once`), so without it a deploy that bumps the prompt after that day's
    10:44 walk had queued the old version's check found the key taken, and the account
    waited until the next day for its rewrite."""
    async with tenant_session(tenant_id) as session:
        row = (await session.execute(text(_ROW_STATE), {"version": PROMPT_VERSION})).first()
        behind = row is not None and bool(row[1])
        missing = row is not None and bool(row[2])
        # A refresh or a rewrite for a newer prompt is nobody asking, and its inputs include
        # callers' questions, so it waits for the owner to turn Pip on. A copy that is still
        # missing because signup's first run failed on our side finishes that run, which
        # the account's creation asked for, and is not gated.
        if not missing and not await account_content_may_reach_models(session, tenant_id=tenant_id):
            return False
        if not behind:
            if await trial_billing_active(session, tenant_id=tenant_id, at=now):
                return False
            if row is not None and row[0] is not None and row[0] > now - REFRESH_EVERY:
                return False
        await enqueue_outbox_once(
            session,
            job=JOB_NAME,
            payload={"tenant_id": str(tenant_id), "trigger": "scheduled"},
            dedupe_key=_day_key(tenant_id, now=now, behind=behind),
        )
    return True


def _day_key(tenant_id: UUID, *, now: datetime, behind: bool) -> str:
    day = f"business-copy:{tenant_id}:{ist_wall_clock(now).date().isoformat()}"
    return f"{day}:v{PROMPT_VERSION}" if behind else day


async def sweep_business_copies(ctx: dict[str, Any]) -> str:
    """Daily: queue the scheduled check for every account whose last look is 15 days old or
    whose copy is behind the prompt. The run itself decides whether anything changed."""
    del ctx
    return await _walk()


#: The outbox job worker start queues once per prompt version.
UPGRADE_JOB: Final = "upgrade_business_copies"


async def upgrade_business_copies(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """The daily walk, run once right after a deploy that changed `PROMPT_VERSION`, so every
    account's copy (and its capability profile) is rewritten that day rather than within 15.
    A pass cut short by its budget leaves the rest to the daily walk, which queues a copy
    that is behind just the same."""
    del ctx, payload
    return await _walk()


async def queue_upgrade_on_start() -> None:
    """Queue `upgrade_business_copies` once per prompt version, at worker start. Logged,
    never raised: the daily walk reaches every copy that is behind anyway."""
    try:
        async with untenanted_session() as session:
            queued = await enqueue_outbox_once(
                session,
                job=UPGRADE_JOB,
                payload={"prompt_version": PROMPT_VERSION},
                dedupe_key=f"business-copy-upgrade:v{PROMPT_VERSION}",
            )
    except Exception:
        log.exception("business_copy_upgrade_not_queued")
        return
    if queued is not None:
        log.info("business_copy_upgrade_queued", extra={"prompt_version": PROMPT_VERSION})


async def _walk() -> str:
    now = datetime.now(UTC)
    async with admin_session() as directory:
        tenant_ids = [UUID(str(r[0])) for r in (await directory.execute(text(_DIRECTORY))).all()]
    budget = WalkBudget()
    counts = {"probed": 0, "queued": 0, "failed": 0}
    async for tenant_id in resumed_walk("business_copies", tenant_ids, budget):
        counts["probed"] += 1
        try:
            if await _due(tenant_id, now=now):
                counts["queued"] += 1
        except Exception as exc:
            counts["failed"] += 1
            log.warning(
                "business_copy_sweep_tenant_failed",
                extra={"tenant_id": str(tenant_id), "error": type(exc).__name__},
            )
    unreached = len(tenant_ids) - counts["probed"]
    log.info("business_copy_sweep", extra={**counts, "unreached": unreached})
    if unreached:
        alert(
            "WORKER_DELIVERY",
            "business_copy_sweep_truncated",
            detail=(
                f"the business examples check reached {counts['probed']} of {len(tenant_ids)} "
                "client(s) inside its time budget; the rest are looked at tomorrow"
            ),
        )
    return json.dumps(counts)


__all__ = [
    "JOB_NAME",
    "MEDICAL_WORDS_RULE",
    "PLACEHOLDER_MEANINGS",
    "PROMPT_VERSION",
    "UNGROUNDED_RULE",
    "UPGRADE_JOB",
    "Attempts",
    "Inputs",
    "answer_problems",
    "answer_schema",
    "claim",
    "evidence_of",
    "gather_inputs",
    "generate_business_copy",
    "ground_capabilities",
    "inputs_hash",
    "instruction_for",
    "parse_answer",
    "queue_upgrade_on_start",
    "salvage",
    "sweep_business_copies",
    "upgrade_business_copies",
]
