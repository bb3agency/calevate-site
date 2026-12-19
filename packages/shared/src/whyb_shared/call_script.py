"""The STRUCTURED call-script model and its compiler.

WHY THIS EXISTS. An agent's "script" used to be one thing: a freeform block of text a
human wrote, versioned in `prompt_versions.body`, wrapped by `compose_engine_prompt`
(this package's `engine.py`) with our opening line on top and the non-removable
`TRUTHFUL_ANSWER_DIRECTIVE` underneath. Freeform is the most expressive authoring model
and the worst one to hand a non-writer: there is no shape to guide "what should my agent
actually DO on a call", no place a merge field belongs, and no way for a UI to offer
drag-reorder or an FAQ editor over a wall of prose.

So this module adds the industry-standard STRUCTURED authoring model on top of the SAME
storage — an opening line, ordered natural-language steps, an FAQ with an explicit
"answer only from these" fence, end-call rules, and Liquid-style `{{variable}}` merge
fields — and COMPILES it to exactly the string `compose_engine_prompt` already consumes.
The structured model is the PRIMARY authoring surface; a raw escape hatch
(`raw_override`) keeps the full freeform expressiveness for anyone who needs it and is
also how a pre-existing freeform prompt is represented losslessly (a single freeform
step). There is one compiler and one storage; the two authoring modes are two shapes of
the same `prompt_versions` row, never two systems.

WHERE THE COMPLIANCE FLOOR LIVES, AND WHY IT IS NOT DUPLICATED HERE.
Hard rule 5's `TRUTHFUL_ANSWER_DIRECTIVE` (the one sentence no client may withdraw) is
APPENDED by `compose_engine_prompt`, last, after whatever this compiler produces — that
is the code-level guarantee and it holds for a raw override exactly as for a structured
script, because the compiled body is only ever the MIDDLE of the sandwich. This module
does NOT re-emit that directive (two copies of one rule is the drift this repo treats as
a defect); what it DOES emit, always, is a `[GUARDRAILS]` block restating PROMPT-GUIDE
§1's client-facing invariants and a built-in always-on end-call rule. Those are
structural: no field on `CallScript` can remove them, so "the structured builder can
never drop the disclosure guidance" is a property of `compile_call_script` and not of a
reviewer. `tests/call_script_compile_test.py` proves both halves — the guardrails block
survives any script, and the full engine prompt (compile + compose) always carries
`TRUTHFUL_ANSWER_MARKER` even when the script's own text tries to countermand it.

Pure and dependency-light on purpose: it imports only this package's `engine.py`
constants, so it can be unit-tested without a database, an app import, or a model call —
the same reason `compose_engine_prompt` lives beside it rather than in `apps/api`.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from whyb_shared.call_words import LivePattern, say
from whyb_shared.device_paths import depends_on_device
from whyb_shared.languages import built_languages
from whyb_shared.opening_notices import NONE_SAID, OpeningNotices, SaidNotices, said_in
from whyb_shared.spoken_marks import without_glosses

# ---------------------------------------------------------------------------
# The merge-field grammar.
# ---------------------------------------------------------------------------
# Liquid's output syntax is `{{ name }}` and it is what every comparable product
# (Bland, Vapi, Retell, Synthflow) exposes to non-technical authors, so it is the
# DEFAULT rather than an invention — a script author who has seen one of those tools
# already knows this. We accept ONLY the bare-variable form: no filters, no dotted
# paths, no logic. A call script is spoken aloud by a voice model in real time; a
# templating language with control flow is a second place for a caller to hear a
# stack trace, and none of the merge data (lead name, phone, product interest) needs
# more than substitution. The regex tolerates surrounding whitespace because a human
# typing `{{ lead_name }}` means the same thing as `{{lead_name}}`.
_VARIABLE_PATTERN: Final = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")

#: A variable KEY, as authored and as stored. Lower snake_case, starting with a letter —
#: the same shape a Liquid identifier and a Python/JSON key can both hold, so a key is
#: safe to interpolate into a prompt AND to use as a dict key in `CallContext` merge data
#: without a second escaping rule. Enforced on `ScriptVariable.key` so a malformed key
#: cannot reach the compiler and become a `{{ }}` that never resolves.
_VARIABLE_KEY_PATTERN: Final = re.compile(r"^[a-z][a-z0-9_]*$")

#: The merge fields every agent is offered: only what a call can actually fill (founder,
#: 18 Oct 2026). A call's variables are `lead_name` (an outbound lead's name, or an inbound
#: caller we already know, `crm/caller_lookup.ALWAYS_KEYS`) plus whatever the client's own
#: caller lookup returns, which the client declares as its own variables, plus the columns
#: of a campaign's list, which the script route offers per agent (D-905,
#: `campaigns/contact_details.list_columns`). The
#: dialled number reaches the agent on its THIS CALL lines, not as a merge field to speak.
#: Kept beside the grammar so the editor's menu and the dial-time substitution read one list.
STANDARD_VARIABLES: Final[tuple[tuple[str, str], ...]] = (("lead_name", "Caller's name"),)
_CALLER_NAME_VARIABLE: Final = STANDARD_VARIABLES[0][0]


def extract_variable_names(text: str) -> list[str]:
    """Every distinct `{{ name }}` used in `text`, in first-seen order.

    First-seen order rather than sorted, so a UI listing "variables this script uses"
    reads top-to-bottom the way the script does. Distinct, because a variable used twice
    is one merge field to define.
    """
    seen: dict[str, None] = {}
    for match in _VARIABLE_PATTERN.finditer(text):
        seen.setdefault(match.group(1), None)
    return list(seen)


def substitute_variables(
    text: str, values: dict[str, str | None], *, keep_unresolved: bool = False
) -> str:
    """Replace `{{ name }}` with `values[name]`. THE dial-time merge step (CallContext).

    `keep_unresolved` is the whole of the difference between the two callers, and it is a
    parameter rather than two functions because the substitution itself is identical:

    - **Dial time (`keep_unresolved=False`, the default).** An unresolved placeholder is
      REMOVED, not left in. `{{ lead_name }}` reaching a live call as those literal
      characters is the agent SPEAKING the template — the worst possible tell that a human
      did not write this — so a variable the lead row cannot fill collapses to nothing and
      the sentence around it still reads. A `None` value (the field exists but is empty for
      this lead) is treated the same as an absent key: both mean "we do not have it".
    - **Preview (`keep_unresolved=True`).** The builder's "view compiled prompt" shows the
      author their own `{{ }}` where a value has not been supplied, because the point of
      the preview is to see the template, not a dry run against one lead.

    Whitespace inside the braces is tolerated and normalised away by the match, so the
    output never depends on whether the author typed `{{lead_name}}` or `{{ lead_name }}`.
    """

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        value = values.get(key)
        if value is not None and value != "":
            return value
        return match.group(0) if keep_unresolved else ""

    return _VARIABLE_PATTERN.sub(_replace, text)


def mark_variables(text: str, mark: Callable[[str], str]) -> str:
    """`text` with each `{{ name }}` replaced by `mark(name)`."""
    return _VARIABLE_PATTERN.sub(lambda match: mark(match.group(1)), text)


#: A name field with the one word after it (its title, if the language puts one after a name)
#: when a break follows: the part of a spoken line that goes when the name is unknown.
_NAME_WITH_TITLE: Final = re.compile(
    r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}(?:[ \t]+[^\s,.!?।{}]+)?(?=[ \t]*[,.!?।])"
)
_BREAK: Final = "[,.!?।]"


def fill_spoken_line(text: str, values: dict[str, str | None]) -> str:
    """A line the agent says word for word, filled for one call (`substitute_variables`).

    A name field with no value goes with its title ("Hello {{lead_name}} ji, ..." becomes
    "Hello, ..."), because a title said with no name is the line a listener notices. The
    calling system has no "if known" of its own: an unfilled field is left out and the rest
    spoken (`substitute_variables`). The writers put the name right after the greeting with a
    break after it (`script_lint.name_segment_problem`), so what is left reads. Language-
    free: the title is the one word between the name and the break, whatever it is."""

    def _drop(match: re.Match[str]) -> str:
        key = match.group(1)
        value = values.get(key)
        if "name" not in key or (value is not None and value.strip()):
            return match.group(0)
        return ""

    filled = substitute_variables(_NAME_WITH_TITLE.sub(_drop, text), values)
    filled = re.sub(r"[ \t]{2,}", " ", filled)
    filled = re.sub(rf"[ \t]+({_BREAK})", r"\1", filled)
    # Two breaks left side by side where the name sat between them: the stronger one stays
    # ("ready, ." is "ready.", "Hello. , we" is "Hello. we").
    filled = re.sub(rf",[ \t]*({_BREAK})", r"\1", filled)
    filled = re.sub(rf"({_BREAK})[ \t]*,", r"\1", filled)
    return re.sub(r"^[\s,]+", "", filled).strip()


# ---------------------------------------------------------------------------
# The structured model.
# ---------------------------------------------------------------------------
#: An FAQ's don't-know line: empty unless the owner writes one. A v1 FAQ with none tells the
#: agent what to do (`_FAQ_DONT_KNOW`) rather than quoting a line, because a line written for
#: every business promised a call back on accounts where call backs are off (D-965, D-915).
DEFAULT_FAQ_FALLBACK: Final = ""

#: The Telugu line every v1 script was saved with as its default until D-965. A stored script
#: still holding it word for word never chose it, so it compiles as if empty.
RETIRED_FAQ_FALLBACK: Final = "నాకు ఆ వివరం ఖచ్చితంగా తెలియదు — మా టీమ్ మీకు తిరిగి కాల్ చేసి చెబుతుంది."

#: What a v1 FAQ with no don't-know line of the owner's says. WHAT YOU CAN DO, after the
#: script, says what follows a "don't know" on this account (a call back or not), so the
#: script names no promise of its own.
_FAQ_DONT_KNOW: Final = (
    "say you do not know that, then do what the PLATFORM RULES say for a question you cannot "
    "answer."
)

#: The always-on end-call rule. Present in EVERY compiled structured script regardless of
#: the client's extra rules, because "end the call cleanly" is not a preference — an agent
#: that never hangs up is a billed minute that runs to the cap on every call. Client extra
#: rules are ADDED to it, never instead of it.
BUILTIN_END_CALL_RULE: Final = (
    "When the caller's need is handled or they ask to stop, end the call politely: "
    "confirm the agreed next step, thank them by name if you have it, and hang up. "
    "Do not keep the caller on the line to fill time."
)

#: The guardrails block, restating PROMPT-GUIDE §1's client-facing invariants. Emitted by
#: the compiler on EVERY structured script, which is what makes it non-removable from the
#: structured surface — there is no `CallScript` field that omits it. It is guidance the
#: model reads in context; the HARD enforcement of the truthful-answer floor is
#: `compose_engine_prompt` appending `TRUTHFUL_ANSWER_DIRECTIVE` after this whole body, so
#: this block deliberately does NOT restate that directive (one rule, one place).
GUARDRAILS_BLOCK: Final = (
    "[GUARDRAILS]\n"
    "- Identify yourself as an AI assistant of the business when you are asked, in the "
    "caller's language, and never claim to be a human being.\n"
    "- Never invent prices, availability, or medical/legal/financial facts. If you do not "
    "know, say so and offer a callback rather than guessing.\n"
    "- If the caller asks you to stop calling, acknowledge it, add them to the do-not-call "
    "list, and confirm — never argue.\n"
    "- Announce any transfer honestly; if a transfer fails, say so and take a callback "
    "rather than pretending a person is coming."
)


#: The header the compiler puts above the opening line. A section runs from its header line
#: to the next line starting with `[` (PROMPT-GUIDE §2, `apps/api/agents/t0_block.py`).
OPENING_HEADER: Final = "[OPENING]"
#: The header above the line a "both" agent opens the calls it places with (D-920): the
#: [OPENING] line thanks a caller for calling, which is wrong on a call the agent made.
OUTBOUND_OPENING_HEADER: Final = "[OPENING ON CALLS YOU PLACE]"


#: The `CallScript` fields only the notice writer sets (D-971). A script writer's or a
#: model's copy of them is never taken: words it named could drop a stored notice.
NOTICE_RECORDS: Final = frozenset({"opening_notices", "outbound_opening_notices"})

#: The v1 fields a v2 script never compiles (`_compile_v2`). Shown to a model editing a v2
#: script, an empty `steps` list drew the new steps into it as bare strings, which failed
#: validation and left the real `stages` unchanged, so the edit changed nothing.
V1_ONLY_FIELDS: Final = frozenset({"steps", "faq_fallback", "end_call_extra_rules"})

#: The section naming the words of each opening line that say a notice (D-971). The composer
#: of the first words reads it back (`said_notices_of`), for `opening_line_of`'s reason; the
#: model reads it as what it already told the caller.
NOTICES_HEADER: Final = "[NOTICES IN YOUR OPENING]"
_SAID_LEADS: Final[dict[tuple[bool, str], str]] = {
    (False, "ai"): "Your opening line tells the caller you are an AI in these words: ",
    (False, "recording"): (
        "Your opening line tells the caller the call is recorded in these words: "
    ),
    (True, "ai"): "Your opening on calls you place says you are an AI in these words: ",
    (True, "recording"): (
        "Your opening on calls you place says the call is recorded in these words: "
    ),
}


def said_notices_of(body: str | None, *, placed: bool = False) -> SaidNotices:
    """The words of the body's opening line (`placed`: its opening on calls it places) that
    say each notice, or none. Only the compiler writes them, and only for the line they were
    woven into (`_notices_section`)."""
    lines = [ln.strip() for ln in _section_of(body, NOTICES_HEADER).splitlines()]

    def words(kind: str) -> str:
        lead = _SAID_LEADS[(placed, kind)].strip()
        return next((ln[len(lead) :].strip() for ln in lines if ln.startswith(lead)), "")

    said = SaidNotices(ai=words("ai"), recording=words("recording"))
    return said if (said.ai or said.recording) else NONE_SAID


def _notices_section(script: CallScript) -> str | None:
    rows: list[str] = []
    for placed, line, notices in (
        (False, script.opening_line, script.opening_notices),
        (True, script.outbound_opening_line, script.outbound_opening_notices),
    ):
        said = said_in(notices, line)
        if said.ai:
            rows.append(_SAID_LEADS[(placed, "ai")] + said.ai)
        if said.recording:
            rows.append(_SAID_LEADS[(placed, "recording")] + said.recording)
    return f"{NOTICES_HEADER}\n" + "\n".join(rows) if rows else None


def opening_line_of(body: str | None) -> str:
    """The opening line inside a compiled script body, or "" when it has none.

    The inverse of the compiler's first section, read from the body rather than from the
    stored `CallScript` because the body is what every publish path holds — the agent's
    applied version, an experiment arm's version, the builder's unsaved preview — so one
    reader serves all of them. A raw-mode script has an opening only if its author wrote
    the same section; otherwise the agent has no opening line of its own.
    """
    return _section_of(body, OPENING_HEADER)


def outbound_opening_of(body: str | None) -> str:
    """The line a "both" agent opens the calls it places with, or "" when it has none
    (D-920). Read from the compiled body for `opening_line_of`'s reason."""
    return _section_of(body, OUTBOUND_OPENING_HEADER)


def without_placed_opening(body: str) -> str:
    """`body` without its opening on calls it places and that opening's notice rows, for an
    agent that is not "both". Only a "both" agent's placed calls open with that line (D-920);
    any other engine agent opens with [OPENING] (`compose_first_utterance`), and a placed-call
    opening left in its script reads to the model as an opening still to say on the calls it
    places. A direction change keeps the script as it was, and a campaign holder speaks its
    voice's script as an outbound agent, so either can carry one. A body without the section
    is returned unchanged."""
    placed_rows = tuple(lead.strip() for (placed, _), lead in _SAID_LEADS.items() if placed)
    sections: list[list[str]] = []
    for line in body.split("\n"):
        if line.startswith("[") or not sections:
            sections.append([])
        sections[-1].append(line)
    kept: list[list[str]] = []
    for section in sections:
        header = section[0].strip()
        if header == OUTBOUND_OPENING_HEADER:
            continue
        if header == NOTICES_HEADER:
            rows = [ln for ln in section[1:] if not ln.strip().startswith(placed_rows)]
            section = [section[0], *rows]
            if not any(ln.strip() for ln in section[1:]):
                continue
        kept.append(section)
    if len(kept) == len(sections) and sum(map(len, kept)) == sum(map(len, sections)):
        return body
    out = "\n".join(line for section in kept for line in section).rstrip("\n")
    # A last section taken out leaves the blank line that separated it from the one before.
    return out + "\n" * (len(body) - len(body.rstrip("\n")))


def without_opening_sections(body: str) -> str:
    """`body` without its [OPENING] and placed-call opening sections, every other line kept.

    For the text the model reads, not for what the engine speaks: the engine says the
    opening itself, and START OF THE CALL quotes it as already said (`engine.
    _start_of_call_section`), so a second copy at the end of the script read as a greeting
    still to say, right after the example call."""
    lines = body.splitlines()
    kept: list[str] = []
    skipping = False
    for line in lines:
        if line.startswith("["):
            skipping = line.strip() in (OPENING_HEADER, OUTBOUND_OPENING_HEADER)
        if not skipping:
            kept.append(line)
    if len(kept) == len(lines):
        return body
    return "\n".join(kept).strip()


#: The style line that lists the names the owner taught the voice to say.
PRONOUNCE_LEAD: Final = "Say these names exactly like this: "


def pronunciations_of(body: str | None) -> list[tuple[str, str]]:
    """The compiled body's pronunciation line as `(word, say_as)` pairs, or [] (the
    compiler's `word as "say_as"` pairs, read back from the body for `opening_line_of`'s
    reason). `say_as` is "" when a pair carries none."""
    return _names_after(PRONOUNCE_LEAD, body)


#: What one business teaches every agent of its own (`company_training.with_said_names`). Its own
#: section and lead, and not more of the agent's line: that one is also said in the opening, whose
#: notices only the agent's own script may reach.
BUSINESS_NAMES_HEADER: Final = "[BUSINESS NAMES]"
BUSINESS_NAMES_LEAD: Final = "Say these names of the business exactly like this: "


def business_names_section(names: Iterable[tuple[str, str]], body: str | None) -> str:
    """The section for `names`, without those the agent's own script teaches, which win; empty when
    none is left."""
    own = {" ".join(word.split()).casefold() for word, _ in pronunciations_of(body)}
    taught = [
        f"{word} as {_quote(said)}"
        for word, said in names
        if " ".join(word.split()).casefold() not in own
    ]
    if not taught:
        return ""
    return f"{BUSINESS_NAMES_HEADER}\n{BUSINESS_NAMES_LEAD}{'; '.join(taught)}"


def business_names_of(body: str | None) -> list[tuple[str, str]]:
    """`business_names_section` read back, as `pronunciations_of` reads the agent's own."""
    return _names_after(BUSINESS_NAMES_LEAD, body)


def _names_after(lead: str, body: str | None) -> list[tuple[str, str]]:
    line = next(
        (ln.strip() for ln in (body or "").splitlines() if ln.strip().startswith(lead)),
        "",
    )
    pairs = line.removeprefix(lead).split("; ") if line else []
    out: list[tuple[str, str]] = []
    for pair in pairs:
        # `_quote` opens every way of saying one, so a name or its way may hold " as " itself.
        word, _sep, said = pair.partition(' as "')
        if not _sep:
            word, _sep, said = pair.rpartition(" as ")
        if not _sep:
            word, said = pair, ""
        if word.strip():
            out.append((word.strip(), said.strip().strip('"')))
    return out


def _section_of(body: str | None, header: str) -> str:
    if not body:
        return ""
    lines = body.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == header), None)
    if start is None:
        return ""
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("[")), len(lines))
    return "\n".join(lines[start + 1 : end]).strip()


#: Ceilings on the authored lists inside one `CallScript`. A script is a hand-curated config
#: document, not a data feed — but every list field here is still CALLER-CONTROLLED, and a
#: response that echoes the stored script (the builder's load/preview/assist reads) is
#: materialised in full, so the count needs a stated bound rather than "authors keep scripts
#: short" (`scripts/check_list_bounds.py`, D-302). These are generous relative to any real
#: script and enforced by `max_length` on the fields below, so the bound is a property of the
#: request model rather than of a reviewer.
MAX_SCRIPT_STEPS: Final = 100
MAX_SCRIPT_FAQS: Final = 200
MAX_SCRIPT_VARIABLES: Final = 100
MAX_END_CALL_RULES: Final = 100


class ScriptVariable(BaseModel):
    """One `{{ }}` merge field the author has declared, with the label the UI shows.

    `key` is what appears in the script text; `label` is the human name in the insert
    menu; `example` is an optional sample value the preview can substitute so an author
    sees a realistic sentence rather than `{{ }}`. Declaring a variable does not make it
    resolve at dial time — that depends on the lead/extraction data — it only makes it
    offerable in the editor and documentable in the preview.
    """

    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=120)
    example: str = Field(default="", max_length=200)

    @field_validator("key")
    @classmethod
    def _key_is_a_liquid_identifier(cls, value: str) -> str:
        if not _VARIABLE_KEY_PATTERN.match(value):
            raise ValueError(
                "a variable key must be lower snake_case starting with a letter "
                "(e.g. lead_name), so it is a valid merge field in both the script and the "
                "lead data"
            )
        return value


class ScriptStep(BaseModel):
    """One ordered instruction in the task flow — a natural-language sentence, not code.

    PROMPT-GUIDE §2/§4 are explicit that a task flow is a LOOSE outline of hints, not a
    rigid line-by-line script ("rigid scripts sound robotic and break on interruptions"),
    so a step is prose the model follows in spirit, and reordering steps reorders the
    outline. Supports `{{ variables }}` like every other authored field.
    """

    model_config = ConfigDict(extra="forbid")

    instruction: str = Field(min_length=1, max_length=1000)


class FaqEntry(BaseModel):
    """One question/answer pair the agent may answer from directly.

    The FAQ is fenced — the compiler tells the model to answer ONLY from these answers and
    to use the don't-know response otherwise — so an entry is a fact the client has
    authorised the agent to state, which is exactly the truth-boundary PROMPT-GUIDE §1.2
    draws. Both sides support `{{ variables }}`.
    """

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=500)
    answer: str = Field(min_length=1, max_length=2000)


# ---------------------------------------------------------------------------
# Script model v2 (first live call review, 10 Oct 2026, F-8).
# ---------------------------------------------------------------------------
# The v1 shape (opening, steps, FAQ, end-call rules) had no identity, no goal, no stages
# with exit conditions, no objections, no policies tied to what the account can do and no
# spoken samples. v2 adds those sections, following the published structure for voice
# agent prompts — OpenAI's Realtime prompting guide (role and objective, personality and
# tone, language, sample phrases, conversation flow as states with exit criteria,
# pronunciations), ElevenLabs' prompting guide (identity, goal, tone, guardrails, tools,
# character normalisation) and Vapi's (sections, one question at a time, explicit end
# conditions). v1 scripts keep `schema_version == 1` and compile exactly as before.

#: The version a new script is written in. A v1 script stays v1 until it is saved from the
#: v2 builder, so nothing already published changes without somebody saving it.
SCRIPT_SCHEMA_VERSION: Final = 2

#: The builder's limits on a script's sections, one shape on every engine. They were set to
#: the native step list of the engine before Bolna (twelve steps, a title of 80 and a detail
#: of 600 characters, D-1124 retired it) and are kept so every saved script stays valid; the
#: builder refuses longer rather than letting text vanish.
MAX_SCRIPT_STAGES: Final = 12
STAGE_TITLE_MAX: Final = 80
STAGE_DETAIL_MAX: Final = 600
MAX_STAGE_BRANCHES: Final = 6
#: A scenario's own questions and answers, and the most one script line in one language may
#: hold. They compile into `SCENARIO_HEADER`, outside the 600-character step detail.
MAX_SCENARIO_QA: Final = 10
SCENARIO_SCRIPT_MAX: Final = 1000
MAX_STAGE_COLLECT: Final = 10
#: A section's step-by-step list (D-908): the small actions a caller does one at a time, such as
#: tapping through an app install. Ours, not a vendor limit: the list is compiled into the
#: instructions text (`PROCEDURE_HEADER`), whose box is the engine's, not into the
#: 600-character step detail, so a guided call is not squeezed into
#: twelve sections of 600. Fifteen steps of 200 is a ceiling against a runaway list; the
#: prompt-size meter and the publish refusal (D-752) count what is actually there.
MAX_PROCEDURE_STEPS: Final = 15
PROCEDURE_STEP_MAX: Final = 200
PROCEDURE_WAIT_MAX: Final = 120
#: Branch targets that are not a section: end the call, hand the caller to a person, or
#: offer a call back. The last two become what the account can actually do at publish
#: (`native_steps`), so a trial agent's "call back" branch never promises one.
END_OF_CALL: Final = "end"
HAND_OVER: Final = "hand_over"
CALL_BACK: Final = "call_back"
SPECIAL_TARGETS: Final = frozenset({END_OF_CALL, HAND_OVER, CALL_BACK})
#: A section id: stable across edits and reorders, so branches and the canvas survive them.
SECTION_ID_PATTERN: Final = r"^[a-z0-9][a-z0-9_-]{0,39}$"
SOUNDS_LIKE_MAX: Final = 200
MAX_SCRIPT_OBJECTIONS: Final = 30
MAX_SAMPLE_PHRASES: Final = 20
MAX_PRONUNCIATIONS: Final = 50
MAX_EXAMPLE_TURNS: Final = 20

#: The section headers v2 compiles to.
BUSINESS_HEADER: Final = "[BUSINESS]"
STYLE_HEADER: Final = "[SPEAKING STYLE]"
EXAMPLE_HEADER: Final = "[EXAMPLE CALL]"
QUICK_FACTS_HEADER: Final = "[QUICK FACTS]"
#: The business's own questions, from the agent's extraction schema (`CollectField`).
COLLECT_HEADER: Final = "[WHAT TO COLLECT]"
QUICK_FACTS_LEAD: Final = f"{QUICK_FACTS_HEADER} These win over anything in your knowledge."
#: The section a v1 script compiled its FAQ under. Splicing pinned facts drops it, so a v1
#: agent never carries the old FAQ beside the business's quick facts.
V1_FAQ_HEADER: Final = "[FAQ]"


def quick_fact_lines(facts: Sequence[tuple[str, str]]) -> str:
    """Quick facts as lines: `Q:`/`A:` for a question and answer, `- ` for a statement."""
    lines: list[str] = []
    for question, answer in facts:
        if not answer.strip():
            continue
        lines.append(
            f"Q: {question.strip()}\nA: {answer.strip()}"
            if question.strip()
            else f"- {answer.strip()}"
        )
    return "\n".join(lines)


def splice_quick_facts(
    body: str | None, facts: Sequence[tuple[str, str]], *, before: str = "[T0 FACTS]"
) -> str:
    """`body` carrying exactly `facts` as its quick-facts section.

    Pinned facts belong to the client, not to one script (founder decision 9), so they are
    spliced into every agent's compiled body rather than authored in it. Any quick-facts or
    v1 FAQ section already there is removed; the new one goes where the old one was, else
    before `before` (the platform's facts block), else at the end, and in every case no later
    than the first section holding a `{{ variable }}` (`per_call_sections_last`). A section
    runs to the next line starting with `[`, the rule the T0 splicer follows. Pure, so the
    save, the preview and the recompile produce the same text.
    """
    headers = (QUICK_FACTS_HEADER, V1_FAQ_HEADER)
    kept: list[str] = []
    at: int | None = None
    skipping = False
    for line in (body or "").splitlines():
        if line.startswith("["):
            skipping = line.startswith(headers)
            if skipping and at is None:
                at = len(kept)
        if not skipping:
            kept.append(line)
    if at is None:
        at = next((i for i, line in enumerate(kept) if line.startswith(before)), None)
    # Never after a section holding a per-call value, wherever the old one sat.
    per_call = _first_per_call_section(kept)
    at = per_call if at is None else min(at, per_call)
    head, tail = kept[:at], kept[at:]
    while head and not head[-1].strip():
        head.pop()
    while tail and not tail[0].strip():
        tail.pop(0)
    lines = quick_fact_lines(facts)
    middle = [QUICK_FACTS_LEAD, *lines.splitlines()] if lines else []
    parts: list[list[str]] = [part for part in (head, middle, tail) if part]
    return "\n\n".join("\n".join(part) for part in parts)


#: The client's published knowledge, as much as fits (`apps/api/agents/hot_facts.py`, D-1142), so
#: the commonest answers need no search mid-call. Never authored: spliced in at publish, after
#: the quick facts.
KNOWN_FACTS_HEADER: Final = "[KNOWN FACTS]"
KNOWN_FACTS_LEAD: Final = (
    f"{KNOWN_FACTS_HEADER} From the business's knowledge: answer from these at once, no search."
)


def splice_known_facts(body: str | None, lines: Sequence[str]) -> str:
    """`body` carrying exactly `lines` as its known-facts section, one `- ` line each.

    Any known-facts section already there is removed. The new one goes right after the quick
    facts when there are some, else where the quick facts would go (`splice_quick_facts`):
    before the platform's facts block, and never after a section holding a `{{ variable }}`,
    so the engine's cached prefix still ends at the first per-call value. Every line is
    collapsed to one line, so none can start with `[` and end the section early. Pure.
    """
    kept: list[str] = []
    skipping = removed = False
    for line in (body or "").splitlines():
        if line.startswith("["):
            skipping = line.startswith(KNOWN_FACTS_HEADER)
            removed = removed or skipping
        if not skipping:
            kept.append(line)
    items = [" ".join(line.split()) for line in lines]
    items = [item for item in items if item]
    if not items and not removed:
        return body or ""
    if not items:
        return "\n".join(kept).strip("\n")
    starts = [i for i, line in enumerate(kept) if line.startswith("[")]
    quick = next((i for i in starts if kept[i].startswith(QUICK_FACTS_HEADER)), None)
    if quick is not None:
        at = next((i for i in starts if i > quick), len(kept))
    else:
        at = next((i for i in starts if kept[i].startswith("[T0 FACTS]")), len(kept))
    at = min(at, _first_per_call_section(kept))
    head, tail = kept[:at], kept[at:]
    while head and not head[-1].strip():
        head.pop()
    while tail and not tail[0].strip():
        tail.pop(0)
    middle = [KNOWN_FACTS_LEAD, *(f"- {item}" for item in items)]
    parts: list[list[str]] = [part for part in (head, middle, tail) if part]
    return "\n\n".join("\n".join(part) for part in parts)


def _first_per_call_section(lines: Sequence[str]) -> int:
    """The index of the first section header (a line starting with `[`) whose section holds
    a per-call field (`_holds_per_call_value`), or `len(lines)` when none does."""
    starts = [i for i, line in enumerate(lines) if line.startswith("[")]
    for n, start in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(lines)
        if any(_holds_per_call_value(line) for line in lines[start:end]):
            return start
    return len(lines)


#: The policy line that withholds call backs. `engine.compose_engine_prompt`'s account
#: block offers a call back only when the account can keep it AND the script does not carry
#: this line (`call_backs_withheld`), so the two can never contradict each other.
NO_CALL_BACKS_POLICY: Final = "Do not offer call backs."

CodeMix = Literal["light", "natural", "heavy"]
CODE_MIX_SENTENCES: Final[dict[str, str]] = {
    "light": "Use mostly the caller's language, with an English word only where people "
    "would not know another one.",
    "natural": "Mix in the English words your callers use every day, the way callers here talk.",
    "heavy": "Mix English freely into every sentence, the way young city callers talk.",
}


class Pronunciation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    word: str = Field(min_length=1, max_length=80)
    say_as: str = Field(min_length=1, max_length=120)


class SpeakingStyle(BaseModel):
    """How the agent sounds: tone, how it addresses callers, how much English it mixes in,
    phrases it may use and how to say difficult words."""

    model_config = ConfigDict(extra="forbid")

    tone: str = Field(default="", max_length=300)
    address_form: str = Field(default="", max_length=200)
    code_mix: CodeMix = "natural"
    sample_phrases: list[str] = Field(default_factory=list, max_length=MAX_SAMPLE_PHRASES)
    pronunciations: list[Pronunciation] = Field(default_factory=list, max_length=MAX_PRONUNCIATIONS)

    @field_validator("sample_phrases")
    @classmethod
    def _phrases_are_short_lines(cls, value: list[str]) -> list[str]:
        out = [" ".join(p.split())[:200] for p in value if p.strip()]
        return out


#: An order to end every sentence or reply the same way ("end sentences with andi", "add ji at
#: the end of every reply"), in a style's tone or address form. How to address the person is
#: a word to use with their name, not a fixed ending: an ending ordered on every sentence
#: contradicts HOW TO SPEAK's "no two replies start or end alike", and on the 28 Nov 2026
#: call "Use {{lead_name}} garu for the name and end sentences with andi." ended nearly every
#: reply alike. English, since both fields are instructions to the agent.
def _every_reply() -> str:
    """ "every sentence", "each reply", "lines"."""
    return rf"(?:(?:{say('call_script._EVERY')})\s+)?(?:{say('call_script._ENDING_UNIT')})"


_FIXED_ENDING: Final = LivePattern(
    lambda: (
        r"(?:\s*[,;]\s*|\s+)?(?:\b(?:and|then)\s+)?(?:\balways\s+)?(?:"
        rf"\b(?:{say('call_script._ENDS')})s?\s+{_every_reply()}\s+with\b[^.;,]*"
        rf"|\b(?:{say('call_script._ADDS')})\s+[^.;,]*?\s+at\s+the\s+end\s+of\s+{_every_reply()}\b"
        r")"
    ),
    re.IGNORECASE,
)


def fixed_ending(text: str) -> bool:
    """Whether a style instruction orders one ending for every sentence or reply."""
    return bool(_FIXED_ENDING.search(text))


def without_fixed_ending(text: str) -> str:
    """`text` without any order to end every sentence or reply alike (`fixed_ending`), the
    rest kept; "" when nothing else was said."""
    if not fixed_ending(text):
        return text.strip()
    out = _FIXED_ENDING.sub("", text.strip())
    out = re.sub(r"\s+([.,;!?])", r"\1", " ".join(out.split()))
    out = re.sub(r"^[\s.,;:!?]+", "", out)
    return "" if not re.search(r"\w", out) else out


class CanvasPosition(BaseModel):
    """Where a section sits on the builder's canvas. Layout only: never compiled."""

    model_config = ConfigDict(extra="forbid")

    x: float
    y: float


class StageBranch(BaseModel):
    """ "When <condition>, go to <target>": a section id, or one of `SPECIAL_TARGETS`."""

    model_config = ConfigDict(extra="forbid")

    when: str = Field(min_length=1, max_length=300)
    target: str = Field(min_length=1, max_length=40)
    #: Where the owner dragged this arrow's bend on the canvas. Layout only: never compiled.
    via: CanvasPosition | None = None


class ScenarioQaText(BaseModel):
    """A caller and agent response in one other language; either may still be blank."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(default="", max_length=300)
    answer: str = Field(default="", max_length=1000)


class ScenarioQa(BaseModel):
    """What the caller may say in this scenario and what the agent answers, in English, with
    the same pair in the campaign's languages (`translations`, by language tag)."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=300)
    answer: str = Field(min_length=1, max_length=1000)
    translations: dict[str, ScenarioQaText] = Field(default_factory=dict)

    @field_validator("translations")
    @classmethod
    def _by_language(cls, value: dict[str, ScenarioQaText]) -> dict[str, ScenarioQaText]:
        known = {lang.bcp47 for lang in built_languages()}
        for tag in value:
            if tag not in known:
                raise ValueError(f"{tag!r} is not a language an agent speaks")
        return {
            tag: said for tag, said in value.items() if said.question.strip() or said.answer.strip()
        }


class ScenarioCoaching(BaseModel):
    """How the owner, having heard it, wants a scenario's line said: slower, warmer, a word
    said another way. `language` is the line's tag, or empty for every language."""

    model_config = ConfigDict(extra="forbid")

    language: str = Field(default="", max_length=10)
    note: str = Field(min_length=1, max_length=300)


class ProcedureStep(BaseModel):
    """One small step of a section's step-by-step list: what the agent asks the caller to do,
    and what tells it the caller has done it (empty: the caller says so)."""

    model_config = ConfigDict(extra="forbid")

    action: str = Field(min_length=1, max_length=PROCEDURE_STEP_MAX)
    wait_for: str = Field(default="", max_length=PROCEDURE_WAIT_MAX)

    @field_validator("action", "wait_for")
    @classmethod
    def _one_line(cls, value: str) -> str:
        return " ".join(value.split())


#: A step's example turns in one language (DESIGN §3.2, script rebuild 26 Nov 2026). Three to
#: five because one example is copied word for word and several varied ones are what the
#: prompting guides ask for ("3-5", Anthropic's "Use examples effectively"; "at least three",
#: Vapi; docs/evidence/script-rebuild-2026-11-26/03-external-research.md §5). A turn is one
#: spoken reply, so it shares the old `sounds_like` line's limit.
MAX_STEP_EXAMPLE_TURNS: Final = 5
STEP_EXAMPLE_MAX: Final = SOUNDS_LIKE_MAX


class StepExamples(BaseModel):
    """How one step sounds in one language, shown to the in-call model as examples.

    `turns` are ordinary agent turns for the step: each one action, with no reaction at the
    start and no request to say when it is done. `confused` answers "what? after what?" with
    the same step again, shorter; `stuck` gives one smaller action when they cannot do it;
    `busy` (first step only) offers a later time. Every field may be blank while a draft is
    being written; the compiler leaves blank ones out."""

    model_config = ConfigDict(extra="forbid")

    turns: list[str] = Field(default_factory=list, max_length=MAX_STEP_EXAMPLE_TURNS)
    confused: str = Field(default="", max_length=STEP_EXAMPLE_MAX)
    stuck: str = Field(default="", max_length=STEP_EXAMPLE_MAX)
    busy: str = Field(default="", max_length=STEP_EXAMPLE_MAX)

    @field_validator("turns")
    @classmethod
    def _turns_are_short_lines(cls, value: list[str]) -> list[str]:
        out = [" ".join(turn.split()) for turn in value if turn.strip()]
        for turn in out:
            if len(turn) > STEP_EXAMPLE_MAX:
                raise ValueError(f"an example turn holds at most {STEP_EXAMPLE_MAX} characters")
        return out

    @field_validator("confused", "stuck", "busy")
    @classmethod
    def _one_line(cls, value: str) -> str:
        return " ".join(value.split())

    @property
    def is_empty(self) -> bool:
        return not (self.turns or self.confused or self.stuck or self.busy)


class ConversationStage(BaseModel):
    """One section of the call, a node of the script's section graph.

    The list order is the call order. `mode` "say" asks for a line to be said as written
    (best effort: only the opening line is guaranteed verbatim): a scenario's script line
    (`says_scenario_line`), or the instruction of a section drawn before scenarios
    (`says_instruction`). `examples` show how the step sounds, per language; `sounds_like`
    is the single line scripts held before examples existed. `branches` are the ways out
    on a condition, `otherwise` where to go when none holds (empty: the next section), and
    `collect` what must be in hand first. `position` is the canvas layout and is never
    compiled. Instruction and sounds-like share the 600-character step detail.
    `procedure` is an ordered list of small steps compiled into the instructions text under
    the section's name (D-908); the step detail only points at it.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=40, pattern=SECTION_ID_PATTERN)
    name: str = Field(min_length=1, max_length=STAGE_TITLE_MAX)
    mode: Literal["guide", "say"] = "guide"
    instruction: str = Field(min_length=1, max_length=STAGE_DETAIL_MAX)
    sounds_like: str = Field(default="", max_length=SOUNDS_LIKE_MAX)
    branches: list[StageBranch] = Field(default_factory=list, max_length=MAX_STAGE_BRANCHES)
    otherwise: str = Field(default="", max_length=40)
    collect: list[str] = Field(default_factory=list, max_length=MAX_STAGE_COLLECT)
    procedure: list[ProcedureStep] = Field(default_factory=list, max_length=MAX_PROCEDURE_STEPS)
    position: CanvasPosition | None = None
    #: The bend of the arrow to `otherwise` (or the next section). Layout only.
    otherwise_via: CanvasPosition | None = None
    #: The step (column) of the call flow this section is a scenario of, 1-based; None for a
    #: script drawn before scenarios, where each section is its own step. It never orders the
    #: call (the list order does, which the builder keeps sorted by step); a set step marks
    #: a scenario, whose instruction is never said (`says_instruction`).
    step: int | None = Field(default=None, ge=1, le=MAX_SCRIPT_STAGES)
    #: What to say in this scenario, by language tag (`en-IN`, `te-IN`, ...).
    scripts: dict[str, str] = Field(default_factory=dict)
    qa: list[ScenarioQa] = Field(default_factory=list, max_length=MAX_SCENARIO_QA)
    #: Delivery notes a scenario once held (17 Nov 2026), kept as stored and never compiled:
    #: the Call flow only plays a line in the agent's voice (founder, 18 Nov 2026).
    coaching: list[ScenarioCoaching] = Field(default_factory=list, max_length=MAX_SCENARIO_QA)
    #: How the step sounds, by language tag (`StepExamples`). It supersedes `sounds_like`,
    #: which is kept so a script saved before examples existed loads and compiles; the
    #: compiler reads `sounds_like` only for a stage with no examples (`has_examples`).
    examples: dict[str, StepExamples] = Field(default_factory=dict)

    @field_validator("examples")
    @classmethod
    def _examples_by_language(cls, value: dict[str, StepExamples]) -> dict[str, StepExamples]:
        known = {lang.bcp47 for lang in built_languages()}
        for tag in value:
            if tag not in known:
                raise ValueError(f"{tag!r} is not a language an agent speaks")
        return {tag: said for tag, said in value.items() if not said.is_empty}

    @property
    def has_examples(self) -> bool:
        return bool(self.examples)

    @field_validator("scripts")
    @classmethod
    def _scripts_by_language(cls, value: dict[str, str]) -> dict[str, str]:
        known = {lang.bcp47 for lang in built_languages()}
        out: dict[str, str] = {}
        for tag, text in value.items():
            if tag not in known:
                raise ValueError(f"{tag!r} is not a language an agent speaks")
            line = text.strip()
            if len(line) > SCENARIO_SCRIPT_MAX:
                raise ValueError(f"a script line holds at most {SCENARIO_SCRIPT_MAX} characters")
            if line:
                out[tag] = line
        return out

    @field_validator("collect")
    @classmethod
    def _collect_is_short_labels(cls, value: list[str]) -> list[str]:
        return [" ".join(v.split())[:80] for v in value if v.strip()]

    @model_validator(mode="after")
    def _detail_fits_a_step(self) -> ConversationStage:
        if len(_stage_detail(self)) > STAGE_DETAIL_MAX:
            raise ValueError(
                f"section {self.name!r}: the instruction and how it sounds together must fit "
                f"in {STAGE_DETAIL_MAX} characters"
            )
        return self


#: One step's outcome, in characters: one checkable sentence, not a paragraph.
STEP_OUTCOME_MAX: Final = 300


class StepOutcome(BaseModel):
    """What step `step` of the call must reach, however the call goes (founder, 23 Nov 2026):
    a state of the conversation that shows the step is done ("The person says the app is
    installed and has opened it"). A step is the `step` its scenarios share; the scenarios are
    examples of how the call may reach it, not the only ways."""

    model_config = ConfigDict(extra="forbid")

    step: int = Field(ge=1, le=MAX_SCRIPT_STAGES)
    outcome: str = Field(min_length=1, max_length=STEP_OUTCOME_MAX)

    @field_validator("outcome")
    @classmethod
    def _one_line(cls, value: str) -> str:
        return " ".join(value.split())


def stage_steps(stages: Sequence[ConversationStage]) -> list[int]:
    """The step each stage is a scenario of, in list order. A script drawn before scenarios
    (any stage without a step) has each stage as its own step."""
    if not stages or any(stage.step is None for stage in stages):
        return list(range(1, len(stages) + 1))
    return [stage.step or 0 for stage in stages]


class Objection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objection: str = Field(min_length=1, max_length=300)
    response: str = Field(min_length=1, max_length=1000)


class ScriptPolicies(BaseModel):
    """What the business allows its agent to do. Call backs are also bounded by what the
    account can do (a trial cannot, D-697), which the platform enforces after the script."""

    model_config = ConfigDict(extra="forbid")

    offer_call_backs: bool = True
    share_prices: bool = True
    take_bookings: bool = True


class ExampleLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    speaker: Literal["caller", "agent"]
    text: str = Field(min_length=1, max_length=500)


class CallScript(BaseModel):
    """A whole agent script, structured — or a raw escape hatch, never both at once.

    ONE MODEL, TWO SHAPES. `raw_override` is the escape hatch AND the lossless
    representation of a legacy freeform prompt: when it is set, the compiler returns it
    verbatim and the structured fields are ignored, so nothing an author wrote in raw mode
    is reinterpreted, and a pre-structured `prompt_versions.body` round-trips exactly (see
    `from_freeform`). When it is None, the structured fields compile. A model validator
    forbids the ambiguous middle — structured content AND a raw override — because a row
    that is half one and half the other has no single answer to "what does this compile
    to".

    The `opening_line` here is the agent's GREETING, the client's own words, and it is a
    separate thing from the two notices (D-163, D-708). The notices are composed by
    `compose_opening_line` from the agent's two switches; a notice that is switched on is
    said before this line, and with both off this line is the first thing a caller hears.
    No switch adds, removes or replaces it. `engine.compose_first_utterance` joins the two
    for an engine that speaks one greeting field.
    """

    model_config = ConfigDict(extra="forbid")

    opening_line: str = Field(default="", max_length=1000)
    #: A "both" agent's opening on the calls it places (D-920): who it is, from which
    #: business and why it calls, in the main language; the notices are said with it as with
    #: `opening_line`. Empty: a composed line is said (`engine.placed_call_line`). Unread for
    #: an agent of one direction.
    outbound_opening_line: str = Field(default="", max_length=1000)
    #: The words of `opening_line` that say the AI and recording notices, as the notice writer
    #: wove them in (D-971); they count only while the line is the one they were written for.
    opening_notices: OpeningNotices = Field(default_factory=OpeningNotices)
    outbound_opening_notices: OpeningNotices = Field(default_factory=OpeningNotices)
    steps: list[ScriptStep] = Field(default_factory=list, max_length=MAX_SCRIPT_STEPS)
    faqs: list[FaqEntry] = Field(default_factory=list, max_length=MAX_SCRIPT_FAQS)
    faq_fallback: str = Field(default=DEFAULT_FAQ_FALLBACK, max_length=500)
    end_call_extra_rules: list[str] = Field(default_factory=list, max_length=MAX_END_CALL_RULES)
    variables: list[ScriptVariable] = Field(default_factory=list, max_length=MAX_SCRIPT_VARIABLES)
    #: The raw escape hatch. `None` = structured mode. A string (including "") = raw mode:
    #: the compiler returns it unchanged. Legacy freeform prompts live here.
    raw_override: str | None = Field(default=None, max_length=20000)
    #: 1 for every script saved before 10 Oct 2026; such a script compiles exactly as it
    #: always did. 2 adds the sections below.
    schema_version: Literal[1, 2] = 1
    #: One line on what the business is.
    business_line: str = Field(default="", max_length=200)
    #: Who the agent is and its role.
    identity: str = Field(default="", max_length=1000)
    goal: str = Field(default="", max_length=1000)
    #: Outbound only: why we are calling, said early in the call.
    outbound_purpose: str = Field(default="", max_length=300)
    style: SpeakingStyle = Field(default_factory=SpeakingStyle)
    stages: list[ConversationStage] = Field(default_factory=list, max_length=MAX_SCRIPT_STAGES)
    #: What each step must reach, at most one per step (`StepOutcome`). Empty: the steps are
    #: followed as their scenarios say, as before outcomes existed.
    step_outcomes: list[StepOutcome] = Field(default_factory=list, max_length=MAX_SCRIPT_STAGES)
    #: Where each end point (`SPECIAL_TARGETS`) sits on the canvas. Layout only.
    end_positions: dict[str, CanvasPosition] = Field(default_factory=dict)
    objections: list[Objection] = Field(default_factory=list, max_length=MAX_SCRIPT_OBJECTIONS)
    policies: ScriptPolicies = Field(default_factory=ScriptPolicies)
    ending: str = Field(default="", max_length=1000)
    example_exchange: list[ExampleLine] = Field(default_factory=list, max_length=MAX_EXAMPLE_TURNS)
    #: The example was drafted by AI (a starter or the script assistant) and no native
    #: speaker has read it yet. The builder says so; editing the example clears it.
    example_needs_review: bool = False
    #: How closely the agent follows the sections (founder: two options only).
    adherence: Literal["flexible", "strict"] = "flexible"

    @field_validator("end_call_extra_rules")
    @classmethod
    def _rules_are_one_per_line(cls, value: list[str]) -> list[str]:
        # Each entry is one rule. A newline inside an entry would compile to a bullet that
        # spans lines and reads as two rules under one dash — the client authored "one per
        # line", so a stray newline is split rather than smuggled through.
        out: list[str] = []
        for rule in value:
            out.extend(part.strip() for part in rule.splitlines() if part.strip())
        return out

    @model_validator(mode="after")
    def _one_mode_at_a_time(self) -> CallScript:
        """Raw mode OR structured content, never both — the ambiguous middle is refused.

        A row carrying a `raw_override` AND authored steps/faqs/opening has no single
        answer to "what does this compile to" (the compiler would silently drop the
        structured half), so it is a shape a client cannot save rather than one that
        quietly loses their work. Switching modes in the UI clears the other side; this
        validator is what makes that a guarantee instead of a convention.
        """
        if self.raw_override is not None and (
            self.opening_line.strip()
            or self.outbound_opening_line.strip()
            or self.steps
            or self.faqs
            or self.end_call_extra_rules
            or self.variables
            or self.has_v2_content
        ):
            raise ValueError(
                "a script is either raw (raw_override set) or structured (steps/faqs/etc.), "
                "not both — clear one side before saving"
            )
        ids = [stage.id for stage in self.stages]
        if len(ids) != len(set(ids)):
            raise ValueError("each section needs its own id, so a branch can point at it")
        targets = set(ids) | SPECIAL_TARGETS
        for stage in self.stages:
            for target in [stage.otherwise, *(b.target for b in stage.branches)]:
                if target and target not in targets:
                    raise ValueError(
                        f"section {stage.name!r} goes to {target!r}, which is not a section"
                    )
        steps = [outcome.step for outcome in self.step_outcomes]
        if len(steps) != len(set(steps)):
            raise ValueError("each step has at most one outcome")
        stray = set(self.end_positions) - SPECIAL_TARGETS
        if stray:
            raise ValueError(f"end_positions names {sorted(stray)!r}, which are not end points")
        if self.schema_version == 1 and self.has_v2_content:
            # A v1 script compiles without these sections, so accepting them would store
            # content the agent never receives.
            raise ValueError(
                "the identity, goal, stages and other new sections need schema_version 2"
            )
        return self

    @property
    def is_raw(self) -> bool:
        return self.raw_override is not None

    @property
    def has_v2_content(self) -> bool:
        return bool(
            self.business_line.strip()
            or self.identity.strip()
            or self.goal.strip()
            or self.outbound_purpose.strip()
            or self.style != SpeakingStyle()
            or self.stages
            or self.step_outcomes
            or self.objections
            or self.policies != ScriptPolicies()
            or self.ending.strip()
            or self.example_exchange
            or self.adherence != "flexible"
        )

    @classmethod
    def from_freeform(cls, body: str) -> CallScript:
        """Represent an existing freeform prompt losslessly, as a raw-mode script.

        THE MIGRATION PATH for every `prompt_versions` row written before the structured
        model existed: they carry a `body` and no `structured_script`, and this is how the
        builder loads one without rewriting it. It compiles back to exactly `body`, so
        opening the builder on a legacy agent and saving without edits is a no-op on the
        engine prompt — nothing a human wrote is lost or reinterpreted.
        """
        return cls(raw_override=body)


@dataclass(frozen=True, slots=True)
class CollectField:
    """One detail the agent asks for, from the agent's extraction schema (PROMPT-GUIDE §4).
    Read-only in the builder: the schema is edited on its own screen."""

    label: str
    reason: str = ""
    required: bool = False


CONVERSATION_HEADER: Final = "[CONVERSATION]"
#: The sections' step-by-step lists (D-908). Not an `OUTLINE_HEADERS` entry: an engine that
#: takes the sections as its own steps still reads the lists here, in the instructions.
PROCEDURE_HEADER: Final = "[STEP BY STEP]"
#: How the agent walks a list. The caller is doing something on their own phone, so the
#: agent gives one step and waits for it to be done rather than reading the list out.
#: A step is done only when the person's own words say so: on the founder's Rytu Khata call
#: of 23 Nov 2026 the recogniser heard "Friday" after "open the browser and tell me", and the
#: agent took it as done and gave the next step. Waiting for the reply that meets the step's
#: exit condition, and asking when it does not, is how the voice guides write a state's exit
#: ("Exit when: ...", developers.openai.com/api/docs/guides/realtime-models-prompting; "Collect,
#: confirm, move on", docs.vapi.ai/prompting-guide; both read 23 Nov 2026).
#: A step's "Done when" is what the agent listens for, never a question it adds to the step:
#: on the Telugu campaign call of 24 Nov 2026 (12:15) six steps were said as "do X. Is X
#: done?" in one turn, so the person had no time to do X.
#: The turn ends on the action itself, not on an invitation to say when it is done: on the
#: Varsha call of 26 Nov 2026 (16:03) every step ended "tell me when done", so the person was
#: asked before they could act, and their "after what should I tell you?" was taken as an
#: answer and the next step given. A "what do I do?" gets the same action again, shorter, never
#: the next one.
#: "The same action", not "the same step": a step holds several actions, and on the founder's
#: call of 28 Nov 2026 (00:48) a "what did you say?" was answered with the action and the one
#: after it joined. Joining is named outright, examples included, because the model joined
#: actions the list keeps apart. A bare "OK" acknowledges, it does not report: the same call
#: moved on at four of them. No sentence here says what DOES move on: "only their done moves
#: you on" read as any word doing so, against the outcome lead's 'a bare "done" is not it'.
PROCEDURE_LEAD: Final = (
    "One action a turn, never two together, even where an example joins them; then stop. "
    'Never ask them to tell you when it is done or whether it worked. Waits on a sight? "OK" '
    "is not it. Asked what to do? That action again, shorter. Stuck? Help."
)
#: Opens a step's actions where the step itself lists them (`_with_actions`): the engine step
#: is the text the model is following at that moment, so the rule it broke on the 28 Nov 2026
#: call (two actions joined) sits on the list itself. A bare "OK" is refused only on an action
#: that waits for what the caller sees, which says so on its own line (`check_wait`): refused
#: on every tap, the agent questioned a farmer after each one (founder, 29 Nov 2026).
ACTIONS_LEAD: Final = "One a turn, never two, then stop:"
#: Said once above every step's example turns, in an example-led script (any stage with
#: `examples`, DESIGN §3.5). Under `PROCEDURE_HEADER` each step keeps only its name, the
#: actions its engine step could not hold, and its turns: the step's intent, actions and
#: outcome are said in the step itself (`_step_text`), since a step prompt says only that step
#: and each instruction is said once (docs.retellai.com/build/prompt-engineering-guide and its
#: conversation-flow best practices; read for the founder-approved brief of 27 Nov 2026, not
#: re-read here). The turns are labelled as how a step sounds, not lines to say, because a
#: model copies sample phrases closely unless told they are inspiration (OpenAI Realtime
#: prompting guide, same brief; Anthropic "relevant and diverse";
#: docs/evidence/script-rebuild-2026-11-26/03-external-research.md §5).
#: `engine._how_to_speak` reads this lead to know the script is example-led.
STEP_EXAMPLES_LEAD: Final = (
    "Each step's example turns show how it sounds, not words to copy: vary your words; never "
    "repeat a turn."
)
#: The objections section's lead, worded as the example turns are: an answer is what to say,
#: not a line to recite.
OBJECTIONS_LEAD: Final = "[OBJECTIONS] What to answer, not words to copy."
#: How each kind of example turn is labelled after the language's name.
_MOMENT_LABELS: Final = (
    ("confused", "if confused"),
    ("stuck", "if stuck"),
    ("busy", "if busy"),
)
#: Where a stage with examples points from its engine step, naming its actions when it has a
#: list. Shorter than `PROCEDURE_POINTER`, so a stage that had a list fits its 600 characters
#: as before.
EXAMPLES_POINTER: Final = "Its examples are under {name} in {header}."
ACTIONS_POINTER: Final = "Its actions and examples are under {name} in {header}."
#: Introduces a step's `wait_for` in the list. A criterion the agent listens for, phrased so
#: it does not read as a line to say: "Wait for:" invited "wait until you have done it, then
#: tell me" as the end of the step's turn.
DONE_WHEN_LEAD: Final = "Done when:"
#: Leads the script's example call. Not "copy the style": the model copies an example's turns
#: whole, and an example written before the step rules (a reaction to open each turn, "tell me
#: when" to end it) brought those back; the rules win over it.
EXAMPLE_LEAD: Final = "The style only, never its facts, lines or how turns open or end."
ADHERENCE_SENTENCES: Final[dict[str, str]] = {
    "flexible": "Sections in order as a guide. Follow the caller if they jump ahead; do not "
    "repeat a section that is done.",
    "strict": "Go through the sections in this order and say the quoted lines as written.",
}


#: Where a section's step detail points at its step-by-step list (D-908). Counted inside the
#: 600 characters, so the pointer is never the part an engine cuts.
PROCEDURE_POINTER: Final = "Then go through its steps under {name} in {header}, one at a time."


#: A "say" scenario's step detail ends its description with this (D-1035). The words to say
#: are the scenario's script line in the caller's language, held under `SCENARIO_HEADER`;
#: the description stays an instruction in English and is never spoken. Best effort: an
#: engine with a fixed-text node speaks it without the model (Retell's "static sentence",
#: docs.retellai.com/build/conversation-flow/conversation-node, 23 Nov 2026); ours have no
#: such node, so the model is told, as for a v1 "Say:" step.
SAY_EXACT_STEP: Final = "Say its line exactly as written, word for word."
#: Opens a "say" scenario's lines under `SCENARIO_HEADER`, overriding `SCENARIO_LEAD`'s "in
#: your own natural words" for that scenario only, so a script with no "say" scenario
#: compiles exactly as it did before D-1035.
SAY_EXACT_LINES: Final = "Say this line exactly as written, word for word, not in your own words."


def says_scenario_line(stage: ConversationStage) -> bool:
    """A scenario switched to "Say this line exactly" that has a line to say (D-1035)."""
    return stage.mode == "say" and bool(stage.scripts)


def says_instruction(stage: ConversationStage) -> bool:
    """A section drawn before scenarios (no `step`, no script lines) in "say" mode, whose
    instruction IS the spoken line. A scenario's instruction is its English description,
    so a scenario in "say" mode with no line yet is followed in the agent's own words rather
    than having its description read to the caller."""
    return stage.mode == "say" and stage.step is None and not stage.scripts


#: How a section's sounds-like line is introduced. With a step-by-step list the line is the
#: owner's summary of every action in it, and quoted as "It sounds like" it was said whole as
#: one turn (Varsha call of 26 Nov 2026: several actions bundled, a step line repeated word for
#: word), so there it is offered for its tone only and the list says what each turn holds.
#: Quoting only its first action was rejected: the line is free text in the call's language,
#: with no reliable place to cut it. Not dropped, so the owner's line still sets the register.
#: No longer than "It sounds like:", so no stored section passes the 600-character cap.
SOUNDS_LIKE_LEAD: Final = "It sounds like:"
SOUNDS_LIKE_TONE_LEAD: Final = "Its tone only:"


def _stage_detail(stage: ConversationStage) -> str:
    text = " ".join(stage.instruction.split())
    detail = f"Say: {_quote(text)}" if says_instruction(stage) else text
    if says_scenario_line(stage):
        detail += f" {SAY_EXACT_STEP}"
    if stage.has_examples:
        # The examples supersede the stage's one legacy line, which is not quoted at all.
        detail += f" {examples_pointer(stage.name, actions=bool(stage.procedure))}"
    else:
        if stage.sounds_like.strip():
            lead = SOUNDS_LIKE_TONE_LEAD if stage.procedure else SOUNDS_LIKE_LEAD
            detail += f" {lead} {_quote(stage.sounds_like)}"
        if stage.procedure:
            detail += f" {procedure_pointer(stage.name)}"
    if stage.scripts or stage.qa:
        detail += f" {scenario_pointer(stage.name)}"
    return detail


#: Each scenario's script lines by language and its own questions and answers. An answer is
#: given only to its own question, so none is volunteered: on the founder's call of 23 Nov
#: 2026 the agent answered a question the caller had not asked.
SCENARIO_HEADER: Final = "[SCENARIO SCRIPTS]"
SCENARIO_LEAD: Final = (
    "What to say in each scenario. Use the line in the caller's language, in your own natural "
    "words; give an answer only when they ask its question."
)
SCENARIO_POINTER: Final = "Its script and answers are under {name} in {header}."


def scenario_pointer(name: str) -> str:
    """The sentence a scenario with script lines or answers ends its step detail with."""
    return SCENARIO_POINTER.format(name=_quote(name), header=SCENARIO_HEADER)


def _scenario_blocks(stages: Sequence[ConversationStage]) -> str:
    names = {lang.bcp47: lang.english_name for lang in built_languages()}
    blocks: list[str] = []
    for stage in stages:
        lines = [f"{stage.name.strip()}:"]
        if says_scenario_line(stage):
            lines.append(SAY_EXACT_LINES)
        lines += [f"{names.get(tag, tag)}: {_quote(text)}" for tag, text in stage.scripts.items()]
        for qa in stage.qa:
            lines.append(f"Caller: {qa.question.strip()}\nYou: {qa.answer.strip()}")
            for tag, said in qa.translations.items():
                name = names.get(tag, tag)
                if said.question.strip():
                    lines.append(f"Caller ({name}): {said.question.strip()}")
                if said.answer.strip():
                    lines.append(f"You ({name}): {_quote(said.answer)}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def procedure_pointer(name: str) -> str:
    """The sentence a section with a step-by-step list ends its step detail with."""
    return PROCEDURE_POINTER.format(name=_quote(name), header=PROCEDURE_HEADER)


def examples_pointer(name: str, *, actions: bool = False) -> str:
    """The sentence a section with examples ends its step detail with; `actions` when the
    section also has a step-by-step list there."""
    pointer = ACTIONS_POINTER if actions else EXAMPLES_POINTER
    return pointer.format(name=_quote(name), header=PROCEDURE_HEADER)


#: Added to an engine step that collects more than one detail. A step's `collect` list reads
#: to the model as a checklist for one turn, and a production call (D-739) asked which
#: product and how much in one breath; the instructions say the same, but the step is what
#: the model is following at that moment.
ONE_DETAIL_PER_TURN: Final = "Ask for one of these details per turn."


#: "The user confirms ..." at the head of a small step's "Done when". Written that way the
#: criterion reads as a confirmation to ask for ("User confirms the expense is saved" stood
#: before the Save action whose turn asked "will you tell me whether it saved?", 28 Nov 2026).
#: What is left says what is true once it is done, which is what the agent listens for. An
#: "if" or "whether" clause keeps its verb: without it, it no longer says what is listened for.
_CONFIRMS: Final = re.compile(r"^(?:the\s+)?\w+\s+confirms\s+(?:that\s+)?(?!if\b|whether\b)", re.I)


def done_when(wait_for: str) -> str:
    """A small step's "Done when" as compiled: without a leading "The user confirms"."""
    text = wait_for.strip()
    rest = _CONFIRMS.sub("", text, count=1)
    if not rest or rest == text:
        return text
    return rest[:1].upper() + rest[1:]


#: A small step's `wait_for` that is a checkpoint the owner set ("ask what they see; go on
#: only when they say the page is open"): what follows the lead is what the person must
#: describe. Held in the wait text rather than a new field, so a stored script, the editor
#: and the API keep one shape; only an action the owner marked carries it, because asking
#: what they see after every tap is what the owner of 29 Nov 2026 asked us not to do.
CHECK_WAIT_LEAD: Final = "They describe: "
_CHECK_WAIT: Final = re.compile(r"^\s*they\s+describe\s*:\s*(?P<what>.+)$", re.IGNORECASE)
#: How a checkpoint is said where its action is listed.
CHECK_LINE: Final = (
    'Ask what they see; go on only when they describe {what}, never on a bare "ok" or "done".'
)
#: `ACTIONS_LEAD` for a step whose own checkpoints say where a bare "OK" is not enough.
CHECKED_ACTIONS_LEAD: Final = "One a turn, never two:"


def check_wait(what: str) -> str:
    """The `wait_for` of a checkpoint on which the person must describe `what`."""
    said = " ".join(what.split()).rstrip(".")
    return f"{CHECK_WAIT_LEAD}{said}"[:PROCEDURE_WAIT_MAX]


def checked_for(wait_for: str) -> str:
    """What a checkpoint's `wait_for` has the person describe, or "" when it is no checkpoint."""
    found = _CHECK_WAIT.match(wait_for or "")
    return found.group("what").strip().rstrip(".") if found else ""


def _action_line(i: int, step: ProcedureStep, *, waits: bool = True) -> str:
    action = step.action.rstrip(".")
    what = checked_for(step.wait_for)
    if what:
        return f"{i}. {action}. {CHECK_LINE.format(what=what)}"
    wait = done_when(step.wait_for).rstrip(".") if waits else ""
    return f"{i}. {action}." + (f" {DONE_WHEN_LEAD} {wait}." if wait else "")


def has_checkpoints(stage: ConversationStage) -> bool:
    """Whether any of the stage's actions is a checkpoint (`check_wait`)."""
    return any(checked_for(s.wait_for) for s in stage.procedure)


def _with_actions(stage: ConversationStage, detail: str) -> str:
    """`detail` with a stage's actions in place of its pointer, while the step still fits.

    The engine step is the part of the prompt the model is following at that moment, so an
    example-led step carries its intent and its actions there (DESIGN §3.5). A list too long
    for 600 characters is tried once more without the "Done when" of its ordinary actions,
    which keeps every action and checkpoint where the model reads them; still too long, it
    stays only under `PROCEDURE_HEADER`, which the pointer names."""
    if not (stage.has_examples and stage.procedure):
        return detail
    pointer = examples_pointer(stage.name, actions=True)
    lead = CHECKED_ACTIONS_LEAD if has_checkpoints(stage) else ACTIONS_LEAD
    for waits in (True, False):
        actions = " ".join(
            _action_line(i, s, waits=waits) for i, s in enumerate(stage.procedure, 1)
        )
        inline = detail.replace(pointer, f"{lead} {actions} {examples_pointer(stage.name)}")
        if len(inline) <= STAGE_DETAIL_MAX:
            return inline
    return detail


@dataclass(frozen=True, slots=True)
class _StepText:
    """A stage's step detail, and which of its actions and outcome the detail holds. What it
    does not hold is said once elsewhere in the instructions: the actions under
    `PROCEDURE_HEADER`, the outcome under `OUTCOMES_HEADER`."""

    detail: str
    actions_inline: bool
    outcome_inline: bool


def _step_text(stage: ConversationStage, outcome: str = "") -> _StepText:
    """`_stage_detail`, plus `ONE_DETAIL_PER_TURN` when the step collects several details,
    and its step's outcome (`OUTCOME_IN_STEP`), each while it still fits the engine's step.
    The editor's 600 counter reads `_stage_detail`, so the owner's budget is not spent on
    these. A stage with examples carries its actions here too, when they fit (`_with_actions`).

    The same text is the engine step and the stage's line in the text outline, so an engine
    that takes the stages as its own steps and one that reads the outline see one wording."""
    base = _stage_detail(stage)
    detail = _with_actions(stage, base)
    actions_inline = detail != base
    if len(stage.collect) > 1 and len(detail) + 1 + len(ONE_DETAIL_PER_TURN) <= STAGE_DETAIL_MAX:
        detail = f"{detail} {ONE_DETAIL_PER_TURN}"
    outcome_inline = False
    if outcome:
        said = OUTCOME_IN_STEP.format(outcome=outcome.rstrip("."))
        if len(detail) + 1 + len(said) <= STAGE_DETAIL_MAX:
            detail = f"{detail} {said}"
            outcome_inline = True
    return _StepText(detail, actions_inline, outcome_inline)


def _step_detail(stage: ConversationStage, outcome: str = "") -> str:
    return _step_text(stage, outcome).detail


def actions_in_step(stage: ConversationStage) -> bool:
    """Whether the stage's engine step holds its actions itself (`_with_actions`), rather than
    pointing at them under `PROCEDURE_HEADER`; the writer keeps a step's own words short
    enough for this where it can."""
    return _step_text(stage).actions_inline


#: The section saying what each step must reach. Phrased as a state the conversation is in,
#: the way an LLM-judged transition is written ("The support request has been resolved.",
#: elevenlabs.io/docs/eleven-agents/customization/agent-workflows, read 23 Nov 2026), and
#: kept apart from the scenarios because the model copies sample lines closely ("Guide with
#: examples", developers.openai.com/cookbook/examples/realtime_prompting_guide, read 23 Nov
#: 2026): the scenarios show one way there, the outcome is what must be true. Not an
#: `OUTLINE_HEADERS` entry, so an engine that takes the sections as its own steps still reads
#: it in the instructions.
#: An outcome is reached by what the person says, not by what the agent says for them: on the
#: founder's Rytu Khata call of 23 Nov 2026 the agent closed a "they have seen the dashboard"
#: step with "everything is right, isn't it?" instead of asking them to look. Confirming with
#: the person before the step that depends on it is the guides' rule ("Confirm ... with the
#: caller before booking", docs.retellai.com/build/prompt-engineering-guide, read 23 Nov 2026).
#: Each outcome is said in its own step (`OUTCOME_IN_STEP`); this section holds the rule that
#: is the same for every step, once, and only the outcomes a full step had no room for.
#: A bare "done" is not an outcome: the person may say it to keep up, as on the founder's call
#: of 27 Nov 2026, where "done" at the expense step was followed by "I said it, I had not
#: done it". Asking what they see is the check HOW TO SPEAK already names, here tied to the
#: step it guards rather than to every action, which would ask after each tap.
#: A call the person ends early is not a finished task: on that call the agent closed with
#: "you have finished the app set-up" two steps short. What is left is said and handled as a
#: "later", which the call-back rule (or, on an account without call backs, the opening's
#: "later" rule) already answers, so no second call-back rule is written here.
OUTCOMES_HEADER: Final = "[STEP OUTCOMES]"
#: How a step's outcome is checked, in both leads. The check is a question about what they
#: see, asked once they have answered; "ask them to and wait, then ask what they see" was
#: said on the 28 Nov 2026 call as one turn ending "will you tell me whether it saved?", a
#: request to report back that the step-by-step lead forbids.
CHECK_WHAT_THEY_SEE: Final = (
    "once they answer, ask what they see now, never whether it worked or to tell you; "
    'a bare "done" is not it.'
)
STOPPED_EARLY_RULE: Final = (
    "They stop before the last step? Never say it is all done: say what is left, and take it "
    "as a later."
)
OUTCOMES_LEAD: Final = (
    'A step\'s "Go on only when" is the one outcome it must reach. Its scenarios are examples '
    "of how the call may go, not the only ways: reach the outcome however the person answers, "
    "then go on to the next step, and never before. It is reached only when what they say "
    "shows it, never assumed or said for them: if it needs them to look or do something, "
    f"say that and stop; {CHECK_WHAT_THEY_SEE} "
    "If it clearly cannot be reached (they refuse, cannot do it now, or are not "
    "the right person), take the step's way out for that, else its Otherwise. " + STOPPED_EARLY_RULE
)
#: The same two checks for a script whose steps carry no outcome (an account with Pip off
#: gets none filled in, `campaigns/step_outcomes`): said after the step list, since there is
#: no outcome section to hold them, and only there, so a script never reads them twice.
#: Only for a script that `walks_through`: a booking or receptionist script has no step the
#: person looks at or does.
STEPS_LEAD: Final = (
    f"A step that needs them to look or do something: {CHECK_WHAT_THEY_SEE} " + STOPPED_EARLY_RULE
)
#: The outcome as a step carries it, when there is room.
OUTCOME_IN_STEP: Final = "Go on only when: {outcome}."


def walks_through(script: CallScript) -> bool:
    """Whether a step of `script` has the person do something themselves while the agent
    waits: a stage with a step-by-step list, or one whose own words have them act on their
    device (`device_paths.depends_on_device`). Only such a script gets the walk-through leads
    (`PROCEDURE_LEAD`, `STEPS_LEAD`); a receptionist's or a booking script's stages are things
    the agent says and asks, and a rule about waiting for a tap is noise to them."""
    return any(
        stage.procedure
        or depends_on_device(f"{stage.name} {stage.instruction} {stage.sounds_like}")
        for stage in script.stages
        if stage.instruction.strip()
    )


def outcomes_by_stage(script: CallScript) -> list[str]:
    """Each stage's step outcome, in list order, or "" where its step has none.

    A scenario shares its step's outcome, except a side stage that leads INTO the first stage
    of its own step (its Otherwise is that stage): it runs before the step's outcome can be
    reached, so it takes the outcome of the step that branches into it. Rytu Khata, 27 Nov
    2026: "Not registered", reached from "Why we called" and going on to "App on the home
    screen", was told to go on only once the app icon was on the home screen.
    """
    by_step = {o.step: o.outcome for o in script.step_outcomes}
    steps = stage_steps(script.stages)
    first_of: dict[int, str] = {}
    for stage, step in zip(script.stages, steps, strict=True):
        first_of.setdefault(step, stage.id)
    step_of = {stage.id: step for stage, step in zip(script.stages, steps, strict=True)}
    reached_from = {
        branch.target: step_of[stage.id]
        for stage in reversed(script.stages)
        for branch in stage.branches
    }
    outcomes = []
    for stage, step in zip(script.stages, steps, strict=True):
        leads_in = stage.id != first_of[step] and stage.otherwise == first_of[step]
        reacher = reached_from.get(stage.id)
        own = reacher if leads_in and reacher is not None and reacher != step else step
        outcomes.append(by_step.get(own, ""))
    return outcomes


def _unplaced_outcome_lines(script: CallScript) -> str:
    """`Scenario, scenario: outcome` for each outcome some step had no room to carry, in step
    order; "" when every step carries its own. Paired as `native_steps` pairs them, so the
    two agree on which step holds what. Named, never numbered: the engine's step list numbers
    by position, so a side step makes a script's step number disagree with it ("Step 6 (My
    Farms)" beside a list showing "7. My Farms")."""
    missing: dict[str, list[str]] = {}
    for stage, outcome in zip(script.stages, outcomes_by_stage(script), strict=True):
        if stage.instruction.strip() and outcome and not _step_text(stage, outcome).outcome_inline:
            missing.setdefault(outcome, []).append(stage.name.strip())
    return "\n".join(f"{', '.join(names)}: {outcome}" for outcome, names in missing.items())


@dataclass(frozen=True, slots=True)
class Capabilities:
    """What the account can do when the script is compiled for a call. Unknown at save
    time (text compile), known at publish (`native_steps`)."""

    call_backs: bool | None = None
    hand_over: bool | None = None


def _target_action(target: str, names: dict[str, str], can: Capabilities) -> str:
    if target == END_OF_CALL:
        return "End the call politely"
    if target == HAND_OVER:
        if can.hand_over is False:
            return "Say nobody can take the call right now"
        return "Hand the caller to a person"
    if target == CALL_BACK:
        if can.call_backs is False:
            return "Say the business will get back to them"
        return "Offer a call back"
    return f"Go to '{names.get(target, target)}'"


def _stage_exits(
    stage: ConversationStage, names: dict[str, str], can: Capabilities
) -> list[tuple[str, str]]:
    """(when, action) pairs: the branches, then "Otherwise" when it is set."""

    def condition(text: str) -> str:
        return text.strip().rstrip(".").strip()

    exits = [(condition(b.when), _target_action(b.target, names, can)) for b in stage.branches]
    if stage.otherwise:
        exits.append(("Otherwise", _target_action(stage.otherwise, names, can)))
    return exits


def _stage_line(stage: ConversationStage, names: dict[str, str], outcome: str = "") -> str:
    """The stage as the text outline holds it: what its engine step would hold, in words."""
    line = f"{stage.name.strip()}: {_step_detail(stage, outcome)}"
    if stage.collect:
        line += f" Have in hand first: {', '.join(stage.collect)}."
    for when, action in _stage_exits(stage, names, Capabilities()):
        line += f" {when}: {action}." if when == "Otherwise" else f" When {when}: {action}."
    return line


@dataclass(frozen=True, slots=True)
class NativeStep:
    """One section as a step: its title, the detail the compiled outline words it with, its
    exits and what it collects. Read by the live-apply revision (`render_steps`)."""

    title: str
    detail: str
    branches: tuple[tuple[str, str], ...] = ()
    collect: tuple[str, ...] = ()


def _stage_unglossed(stage: ConversationStage) -> ConversationStage:
    examples = {
        tag: said.model_copy(
            update={
                "turns": [without_glosses(turn) for turn in said.turns],
                "confused": without_glosses(said.confused),
                "stuck": without_glosses(said.stuck),
                "busy": without_glosses(said.busy),
            }
        )
        for tag, said in stage.examples.items()
    }
    qa = [
        pair.model_copy(
            update={
                "answer": without_glosses(pair.answer),
                "translations": {
                    tag: said.model_copy(update={"answer": without_glosses(said.answer)})
                    for tag, said in pair.translations.items()
                },
            }
        )
        for pair in stage.qa
    ]
    procedure = [
        step.model_copy(
            update={
                "action": without_glosses(step.action),
                "wait_for": without_glosses(step.wait_for),
            }
        )
        for step in stage.procedure
    ]
    return stage.model_copy(
        update={
            "instruction": without_glosses(stage.instruction),
            "sounds_like": without_glosses(stage.sounds_like),
            "procedure": procedure,
            "examples": examples,
            "scripts": {tag: without_glosses(line) for tag, line in stage.scripts.items()},
            "qa": qa,
        }
    )


def without_script_glosses(script: CallScript) -> CallScript:
    """`script` with every word glossed again in brackets said once (D-1088,
    `spoken_marks.without_glosses`), in each line the in-call model follows or copies: a
    step's instruction, line, small steps, example turns, scenario lines and answers, the
    push-back answers, the agent's side of the example call and the ending.

    The opening lines and the notices are left exactly as stored: the engine speaks them
    verbatim and they are checked where they are written. The stored script is never
    changed; only what is compiled from it."""
    return script.model_copy(
        update={
            "stages": [_stage_unglossed(stage) for stage in script.stages],
            "objections": [
                o.model_copy(update={"response": without_glosses(o.response)})
                for o in script.objections
            ],
            "example_exchange": [
                line
                if line.speaker == "caller"
                else line.model_copy(update={"text": without_glosses(line.text)})
                for line in script.example_exchange
            ],
            "ending": without_glosses(script.ending),
        }
    )


def shown_in_call(script: CallScript, languages: Sequence[str]) -> CallScript:
    """`script` as the call shows it: without glossing brackets (`without_script_glosses`),
    and with each stage's examples cut to the ones the call shows (`_example_tags`), so a
    step whose only examples are left out (English turns in a Telugu call) does not point
    the model at examples that are not there. Empty `languages`: every example kept."""
    script = without_script_glosses(script)
    if not languages:
        return script
    stages = [
        _examples_shown(stage, languages) if stage.examples else stage for stage in script.stages
    ]
    return script.model_copy(update={"stages": stages})


def _examples_shown(stage: ConversationStage, languages: Sequence[str]) -> ConversationStage:
    """`stage` with only the examples the call shows. A stage left with none speaks its
    "sounds like" line again, which its save measured nowhere (the examples supersede it);
    where that line would push the detail past the engine's 600 characters it is left out,
    because the cut falls at the end, on the pointers to the step's actions and answers."""
    shown = stage.model_copy(
        update={"examples": {t: stage.examples[t] for t in _example_tags(stage, languages)}}
    )
    if not shown.examples and len(_stage_detail(shown)) > STAGE_DETAIL_MAX:
        shown = shown.model_copy(update={"sounds_like": ""})
    return shown


def native_steps(
    script: CallScript, *, can: Capabilities | None = None, languages: Sequence[str] = ()
) -> tuple[NativeStep, ...]:
    """The script's sections as steps, or () when it has none.

    `can` turns a "hand over" or "call back" branch into what the account can do now. v2
    sections map one to one. A v1 script's steps map as untitled steps. A raw script, or a v1
    script with more steps than an engine step list holds, has none: its outline stays in the
    instructions text. `languages`: the call's, so a step points at examples only when the
    compiled script shows some (`shown_in_call`); pass what `compile_call_script` was given.
    """
    if script.is_raw:
        return ()
    script = shown_in_call(script, languages)
    can = can or Capabilities()
    if script.schema_version == SCRIPT_SCHEMA_VERSION:
        names = {stage.id: stage.name.strip() for stage in script.stages}
        return tuple(
            NativeStep(
                title=stage.name.strip(),
                detail=_step_detail(stage, outcome),
                branches=tuple(_stage_exits(stage, names, can)),
                collect=tuple(stage.collect),
            )
            for stage, outcome in zip(script.stages, outcomes_by_stage(script), strict=True)
            if stage.instruction.strip()
        )
    steps = [s.instruction.strip() for s in script.steps if s.instruction.strip()]
    if not steps or len(steps) > MAX_SCRIPT_STAGES:
        return ()
    return tuple(
        NativeStep(title=f"Step {i}", detail=text[:STAGE_DETAIL_MAX])
        for i, text in enumerate(steps, 1)
    )


def render_steps(steps: Sequence[NativeStep]) -> str:
    """The steps as text."""
    lines = ["--- STEPS ---"]
    for i, step in enumerate(steps, 1):
        lines.append(f"{i}. {step.title}: {step.detail}")
        lines += [f"   When {when}: {action}." for when, action in step.branches]
        if step.collect:
            lines.append(f"   Have in hand: {', '.join(step.collect)}.")
    return "\n".join(lines)


#: The headers whose section an engine with native steps takes out of the instructions,
#: because the same outline goes as steps (v2 and v1 respectively).
OUTLINE_HEADERS: Final = (CONVERSATION_HEADER, "[TASK FLOW]")


def without_outline(body: str) -> str:
    """`body` without its stage outline section, every other line kept."""
    lines = body.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith(OUTLINE_HEADERS)), None)
    if start is None:
        return body
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("[")), len(lines))
    return "\n".join([*lines[:start], *lines[end:]]).strip()


def _quote(text: str) -> str:
    return '"' + " ".join(text.split()).replace('"', "'") + '"'


def _compile_v2(
    script: CallScript, collect: Sequence[CollectField], languages: Sequence[str] = ()
) -> str:
    """The v2 sections, each said once, empty ones omitted. Platform rules (how to speak,
    where facts are, what to do when the agent cannot help, confidentiality, the truthful
    answers) are composed around this by `engine.compose_engine_prompt` and are not
    repeated here. `languages` limits step examples to the call's; empty, all of them."""
    script = shown_in_call(script, languages)
    sections: list[str] = []

    def add(header: str, body: str) -> None:
        body = body.strip()
        if body:
            sections.append(f"{header}\n{body}")

    add(BUSINESS_HEADER, script.business_line)
    add("[IDENTITY]", script.identity)
    goal = script.goal.strip()
    purpose = script.outbound_purpose.strip()
    if purpose:
        goal = (
            f"{goal}\n" if goal else ""
        ) + f"On calls you place, say early why you call: {purpose}"
    add("[GOAL]", goal)
    add(OPENING_HEADER, script.opening_line)
    add(OUTBOUND_OPENING_HEADER, script.outbound_opening_line)
    if (said := _notices_section(script)) is not None:
        sections.append(said)

    style = script.style
    style_lines: list[str] = []
    if tone := without_fixed_ending(style.tone):
        style_lines.append(f"Tone: {tone}")
    if address := without_fixed_ending(style.address_form):
        style_lines.append(f"Address callers as: {address}")
    # "natural" is what the platform's register section already says, so only a departure
    # from it is written here. `sample_phrases` is not compiled: a list of phrases to use
    # beside HOW TO SPEAK's "no two replies start or end alike" is two rules about the same
    # words, and a phrase named in a prompt comes back reply after reply, which is why the
    # register's own filler list is no longer quoted either (`spoken_style.register_guidance`).
    # How a step sounds is what its example turns show.
    if style.code_mix != "natural":
        style_lines.append(CODE_MIX_SENTENCES[style.code_mix])
    if style.pronunciations:
        said = "; ".join(f"{p.word.strip()} as {_quote(p.say_as)}" for p in style.pronunciations)
        style_lines.append(f"{PRONOUNCE_LEAD}{said}")
    add(STYLE_HEADER, "\n".join(style_lines))

    paired = [
        (stage, outcome)
        for stage, outcome in zip(script.stages, outcomes_by_stage(script), strict=True)
        if stage.instruction.strip()
    ]
    stages = [stage for stage, _ in paired]
    if stages:
        names = {st.id: st.name for st in stages}
        add(
            f"{CONVERSATION_HEADER} {ADHERENCE_SENTENCES[script.adherence]}",
            "\n".join(
                f"{i}. {_stage_line(stage, names, outcome)}"
                for i, (stage, outcome) in enumerate(paired, 1)
            ),
        )

    if script.step_outcomes and stages:
        # The lead is the one rule for every step; each outcome is in its own step.
        outcomes = [f"{OUTCOMES_HEADER} {OUTCOMES_LEAD}", _unplaced_outcome_lines(script)]
        sections.append("\n".join(part for part in outcomes if part))
    elif len(stages) > 1 and walks_through(script):
        sections.append(f"{OUTCOMES_HEADER} {STEPS_LEAD}")

    seed = script_seed(script)
    example_led = is_example_led(script)
    if example_led and (blocks := _step_blocks(stages, languages, seed)):
        # Example turns alone are how a step sounds; the action rules are for a walk-through.
        lead = f" {PROCEDURE_LEAD}" if walks_through(script) else ""
        add(f"{PROCEDURE_HEADER}{lead}", blocks)
    elif not example_led and (with_steps := [s for s in stages if s.procedure]):
        add(f"{PROCEDURE_HEADER} {PROCEDURE_LEAD}", _procedures(with_steps))

    scenarios = [s for s in stages if s.scripts or s.qa]
    if scenarios:
        add(f"{SCENARIO_HEADER} {SCENARIO_LEAD}", _scenario_blocks(scenarios))

    asks = [f for f in collect if f.label.strip()]
    if asks:
        lines = []
        for field in asks:
            line = f"- {field.label.strip()}"
            if field.reason.strip():
                line += f" ({field.reason.strip()})"
            if field.required:
                line += " — needed"
            lines.append(line)
        add(
            # "Ask them" rather than "only these, when it fits" (D-969): on the Rytu Khata calls
            # of 4 Nov 2026 the business's own questions were never asked, because "when it
            # fits" read as optional. When and how they are asked is WHAT YOU CAN DO's rule
            # (`engine.COLLECT_RULE`), which also reaches scripts compiled before this line.
            f"{COLLECT_HEADER} Ask these.",
            "\n".join(lines),
        )

    objections = [o for o in script.objections if o.response.strip()]
    if objections:
        add(
            OBJECTIONS_LEAD,
            "\n".join(f"Q: {o.objection.strip()}\nA: {o.response.strip()}" for o in objections),
        )

    policies: list[str] = []
    if not script.policies.offer_call_backs:
        policies.append(NO_CALL_BACKS_POLICY)
    if not script.policies.share_prices:
        policies.append("Do not quote prices. Say the team will share the price with them.")
    if not script.policies.take_bookings:
        policies.append(
            "Do not make a booking yourself. Note what they want and when it suits them."
        )
    add("[POLICIES]", "\n".join(f"- {p}" for p in policies))
    # One closing: a closing step that shows how the call ends (its example turns or its
    # script line) is the close, and a separate ending beside it was a second, different one.
    if not any(_shows_its_words(s, languages) for s in _closing_stages(stages)):
        add(ENDING_HEADER, script.ending)

    facts = [
        (faq.question.strip(), faq.answer.strip())
        for faq in script.faqs
        if faq.question.strip() and faq.answer.strip()
    ]
    add(QUICK_FACTS_LEAD, quick_fact_lines(facts))

    # An example-led script shows each step's turns where the step is; a whole example call
    # beside them would be a second, older set of turns to copy.
    example = [line for line in script.example_exchange if line.text.strip()]
    if example and not example_led:
        add(
            f"{EXAMPLE_HEADER} {EXAMPLE_LEAD}",
            "\n".join(
                f"{'Caller' if line.speaker == 'caller' else 'You'}: {line.text.strip()}"
                for line in example
            ),
        )
    marked = [
        section if section.startswith(_SPOKEN_HEADERS) else _marked_caller_name(section)
        for section in sections
    ]
    return "\n\n".join(per_call_sections_last(marked))


def is_example_led(script: CallScript) -> bool:
    """Does any stage carry examples? Such a script compiles its steps with them
    (`_step_blocks`), and the platform's speaking rules leave to them what they show."""
    return any(stage.has_examples for stage in script.stages)


def script_seed(script: CallScript) -> str:
    """A digest of the whole script: the same script orders its examples the same way on
    every publish, and a changed one is shuffled anew."""
    return hashlib.sha256(script.model_dump_json().encode()).hexdigest()


def _rotated(turns: Sequence[str], seed: str) -> list[str]:
    """`turns` in an order fixed by `seed`. The order of examples moves what a model copies
    (Zhao et al. 2021; Lu et al. 2022, 03-external-research.md §5), so no turn is always
    first; a hash rather than `random` so the order cannot change between Python versions."""
    return sorted(turns, key=lambda turn: hashlib.sha256(f"{seed}\n{turn}".encode()).digest())


def _is_english(tag: str) -> bool:
    return tag.split("-", 1)[0].casefold() == "en"


def _example_tags(stage: ConversationStage, languages: Sequence[str]) -> list[str]:
    """The languages `stage`'s examples are compiled in: the call's (`languages`, main
    first), or all of them when the call's are not known. In a call whose main language is
    not English the English turns are left out: the model speaks English without being shown
    how (founder, 27 Nov 2026), and every turn shown is read on every reply. Other Indian
    languages' turns stay, because the register of those is what the turns are there for."""
    if not languages:
        return list(stage.examples)
    tags = [tag for tag in languages if tag in stage.examples]
    if _is_english(languages[0]):
        return tags
    return [tag for tag in tags if not _is_english(tag)]


def _example_lines(
    stage: ConversationStage, languages: Sequence[str], seed: str, *, first_step: bool
) -> list[str]:
    """`stage`'s example turns in the call's languages (`_example_tags`), each labelled with
    its language and, for the hard moments, the moment. A busy turn is the first step's only:
    later in the call the person has already given their time, and the platform's own way-out
    rules answer a "later"."""
    names = {lang.bcp47: lang.english_name for lang in built_languages()}
    tags = _example_tags(stage, languages)
    lines: list[str] = []
    for tag in tags:
        said, name = stage.examples[tag], names.get(tag, tag)
        turns = _spoken_turns(said.turns, tag)
        lines += [f"{name}: {_quote(t)}" for t in _rotated(turns, f"{seed}{stage.id}")]
        for field, label in _MOMENT_LABELS:
            text = getattr(said, field)
            if text and (field != "busy" or first_step) and not _textbook(text, tag):
                lines.append(f"{name}, {label}: {_quote(text)}")
    return lines


def _textbook(text: str, tag: str) -> bool:
    # Imported here: `spoken_guard` imports this module.
    from whyb_shared.spoken_guard import textbook_words

    return bool(textbook_words(text, tag))


def _spoken_turns(turns: Sequence[str], tag: str) -> list[str]:
    """`turns` without those using a word the language's spoken-style list calls textbook,
    while one without remains. A turn is copied more closely than the register line beside
    it is followed: on the 28 Nov 2026 call a word that line names was said in the same
    phrase as an earlier version of that campaign's turns held it. The script check names
    such a turn to the owner (`formal_words`)."""
    clean = [turn for turn in turns if not _textbook(turn, tag)]
    return clean or list(turns)


def _step_blocks(stages: Sequence[ConversationStage], languages: Sequence[str], seed: str) -> str:
    """Under each stage's name, what its step points here for and nothing it says itself:
    the actions its step had no room for (`_with_actions`), then its example turns.
    `STEP_EXAMPLES_LEAD` is said once, above the blocks, when any turns are shown."""
    blocks: list[str] = []
    shown = False
    for stage, step in zip(stages, stage_steps(stages), strict=True):
        lines: list[str] = []
        if stage.procedure and not _step_text(stage).actions_inline:
            lines += [_action_line(i, action) for i, action in enumerate(stage.procedure, 1)]
        examples = _example_lines(stage, languages, seed, first_step=step == 1)
        shown = shown or bool(examples)
        lines += examples
        if lines:
            blocks.append("\n".join([f"{stage.name.strip()}:", *lines]))
    return "\n\n".join([STEP_EXAMPLES_LEAD, *blocks] if shown else blocks)


def _procedures(stages: Sequence[ConversationStage]) -> str:
    """Each section's list under its name, numbered in call order."""
    blocks: list[str] = []
    for stage in stages:
        lines = [f"{stage.name.strip()}:"]
        for i, step in enumerate(stage.procedure, 1):
            if checked_for(step.wait_for):
                lines.append(_action_line(i, step))
                continue
            line = f"{i}. {step.action}"
            if step.wait_for:
                line += f" {DONE_WHEN_LEAD} {done_when(step.wait_for)}"
            lines.append(line)
        blocks.append("\n".join(lines))
    return "\n".join(blocks)


#: Where an action of a compiled list begins, as `_action_line` and `_procedures` number it.
_COMPILED_ACTION: Final = re.compile(r"(?:^|(?<=\s))\d{1,2}\.\s")


def compiled_waits(prompt: str) -> list[tuple[str, str]]:
    """Each small step of the script inside `prompt` that waits for something, as (action, what it
    waits for), in the order the script walks them. Read back from the compiled text because that
    is what a call runs on, whichever of the agent's, a line's or a campaign's scripts it holds."""
    sight_lead, sight_end = CHECK_LINE.split("{what}")
    found: dict[str, str] = {}
    for piece in _COMPILED_ACTION.split(prompt):
        for lead, end in ((f" {DONE_WHEN_LEAD} ", ". "), (f" {sight_lead}", sight_end)):
            action, waits, rest = piece.partition(lead)
            if waits and "\n" not in action:
                wait = rest.split("\n", 1)[0].split(end, 1)[0].strip().rstrip(".")
                found.setdefault(action.strip().rstrip("."), wait)
    return list(found.items())


ENDING_HEADER: Final = "[ENDING]"


def _closing_stages(stages: Sequence[ConversationStage]) -> list[ConversationStage]:
    """The stages every way out of which ends the call: each branch and the Otherwise go to
    `END_OF_CALL`, an empty Otherwise counting as the next stage (none, after the last)."""
    out: list[ConversationStage] = []
    for i, stage in enumerate(stages):
        after = stage.otherwise or (stages[i + 1].id if i + 1 < len(stages) else END_OF_CALL)
        if all(target == END_OF_CALL for target in (after, *(b.target for b in stage.branches))):
            out.append(stage)
    return out


def _shows_its_words(stage: ConversationStage, languages: Sequence[str]) -> bool:
    """Does the compile show how `stage` is said: example turns in this call, or a script
    line?"""
    return bool(stage.scripts) or bool(_example_tags(stage, languages))


#: The sections that hold words the engine speaks or reads back as written: their per-call
#: fields stay fields (`opening_line_of`, `said_notices_of`, `fill_spoken_line`).
_SPOKEN_HEADERS: Final = (OPENING_HEADER, OUTBOUND_OPENING_HEADER, NOTICES_HEADER)

#: The caller's name in the script's own sections. THIS CALL's `Name:` line carries the value,
#: so the field itself need not be in the script, where the first field the engine fills ends
#: the part of the prompt a new call can reuse (D-835). The words of
#: `engine.CALLER_NAME_ONLY_MARK`, in round brackets rather than square: a line of the body
#: that starts with "[" reads as a section header to every reader of the body
#: (`_section_of`, `without_outline`), and an owner's line can start with the name.
CALLER_NAME_SLOT: Final = "(name if known)"
#: The caller's name field followed by its title and a break, which `engine.mark_caller_name`
#: marks as one slot with its title, so it is left for that. Any other caller's-name field is
#: marked here.
_CALLER_NAME_FIELD: Final = re.compile(
    rf"(?P<titled>\{{\{{\s*{_CALLER_NAME_VARIABLE}\s*\}}\}}[ \t]+[^\s,.!?।{{}}]+"
    rf"(?=[ \t]*[,.!?।]))|\{{\{{\s*{_CALLER_NAME_VARIABLE}\s*\}}\}}"
)


def _marked_caller_name(text: str) -> str:
    return _CALLER_NAME_FIELD.sub(
        lambda m: m.group(0) if m.group("titled") else CALLER_NAME_SLOT, text
    )


def _holds_per_call_value(text: str) -> bool:
    """Does `text` hold a field the engine fills per call, once the caller's name with its
    title is marked (`engine.mark_caller_name`)?"""
    left = _CALLER_NAME_FIELD.sub(lambda m: "" if m.group("titled") else m.group(0), text)
    return bool(_VARIABLE_PATTERN.search(left))


def per_call_sections_last(sections: Sequence[str]) -> list[str]:
    """`sections` with every one that holds a per-call field moved to the end, each group in
    its own order.

    The engine fills a variable per call, and its model-side cache runs from the start of the
    prompt to the first part that differs, so a
    section with a variable ahead of the quick facts or the example call would leave them,
    and every later section, outside the part a new call can reuse (D-835). A moved section
    keeps its header, so it still says what it is; within each group the order is kept. The
    caller's name with its title is not such a field: the composer marks it."""
    fixed = [s for s in sections if not _holds_per_call_value(s)]
    return fixed + [s for s in sections if _holds_per_call_value(s)]


def upgrade_to_v2(script: CallScript) -> CallScript:
    """A v1 script in the v2 sections, for the builder to open. Nothing is stored until the
    author saves, so a v1 agent's prompt does not change by being looked at.

    Steps become stages, the FAQ becomes quick facts and the extra end-call rules become the
    ending. The v1 "don't know" sentence and the built-in end-call and guardrail lines are
    dropped: the platform now says each of those once (`engine.compose_engine_prompt`).
    A raw script stays raw, and a v2 script is returned as it is.
    """
    if script.is_raw or script.schema_version == SCRIPT_SCHEMA_VERSION:
        return script
    if len(script.steps) > MAX_SCRIPT_STAGES or any(
        len(step.instruction) > STAGE_DETAIL_MAX for step in script.steps
    ):
        # More or longer steps than a stage holds: converting would drop words the author
        # wrote, so the script stays in its own format.
        return script
    return CallScript(
        schema_version=SCRIPT_SCHEMA_VERSION,
        opening_line=script.opening_line,
        stages=[
            ConversationStage(id=f"s{i}", name=f"Step {i}", instruction=step.instruction)
            for i, step in enumerate(script.steps[:MAX_SCRIPT_STAGES], 1)
            if step.instruction.strip()
        ],
        faqs=script.faqs,
        variables=script.variables,
        ending=" ".join(script.end_call_extra_rules)[:1000],
    )


def _normalised(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.casefold()).split())


def script_text(script: CallScript) -> str:
    """Every word an owner can write into a structured script, as one string."""
    parts = [
        script.business_line,
        script.identity,
        script.goal,
        script.outbound_purpose,
        script.opening_line,
        script.outbound_opening_line,
        script.style.tone,
        script.style.address_form,
        *script.style.sample_phrases,
        *(f"{st.name} {st.instruction} {st.sounds_like}" for st in script.stages),
        *(o.outcome for o in script.step_outcomes),
        *(f"{p.action} {p.wait_for}" for st in script.stages for p in st.procedure),
        *(text for st in script.stages for text in st.scripts.values()),
        *(
            line
            for st in script.stages
            for said in st.examples.values()
            for line in (*said.turns, said.confused, said.stuck, said.busy)
        ),
        *(f"{qa.question} {qa.answer}" for st in script.stages for qa in st.qa),
        *(
            f"{t.question} {t.answer}"
            for st in script.stages
            for qa in st.qa
            for t in qa.translations.values()
        ),
        *(f"{b.when}" for st in script.stages for b in st.branches),
        *(f"{o.objection} {o.response}" for o in script.objections),
        script.ending,
        *(f"{f.question} {f.answer}" for f in script.faqs),
        *(line.text for line in script.example_exchange),
        *(step.instruction for step in script.steps),
        *script.end_call_extra_rules,
    ]
    return "\n".join(parts)


def unplaced_lines(raw: str, script: CallScript) -> list[str]:
    """The lines of a hand-written prompt that appear nowhere in `script`: the round-trip
    check a conversion is shown with, so nothing is lost silently. A line counts as placed
    when its words, punctuation aside, appear in order somewhere in the sections."""
    placed = _normalised(script_text(script))
    out: list[str] = []
    for line in raw.splitlines():
        words = _normalised(line.strip().lstrip("-*0123456789.) ").strip())
        if len(words.split()) >= 3 and words not in placed:
            out.append(line.strip())
    return out


def call_backs_withheld(body: str | None) -> bool:
    """Does the script's own policy say not to offer call backs?"""
    return body is not None and f"- {NO_CALL_BACKS_POLICY}" in body


def compile_call_script(
    script: CallScript,
    *,
    collect: Sequence[CollectField] = (),
    languages: Sequence[str] = (),
) -> str:
    """THE pure function: a structured script (or raw override) to a system-prompt string.

    Consumed by `compose_engine_prompt`, which wraps this with the opening line on top and
    `TRUTHFUL_ANSWER_DIRECTIVE` underneath — so this returns the MIDDLE of that sandwich,
    the client body, never the whole engine prompt. That separation is what lets a raw
    override be returned verbatim while the compliance floor still rides every call: the
    floor is appended by the composer, not by this function, on both modes alike.

    Section order follows PROMPT-GUIDE §2 (the template order that helps TTFT and
    adherence): opening, task flow, FAQ, end-call, guardrails. Empty sections are omitted
    so an agent with no FAQ does not carry an empty `[FAQ]` header — a difference in the
    compiled string that has nothing to do with what was authored is exactly what makes a
    read-back containment check harder to reason about (`compose_engine_prompt`'s own
    argument for dropping empty limbs).
    """
    if script.raw_override is not None:
        # Raw mode: the author's text is the body, untouched. The compliance floor is still
        # appended by `compose_engine_prompt`, so even a raw script cannot drop it.
        return script.raw_override
    if script.schema_version == SCRIPT_SCHEMA_VERSION:
        return _compile_v2(script, collect, languages)

    # v1, as it compiled before v2 existed but for the FAQ's don't-know line (D-965).
    sections: list[str] = []

    opening = script.opening_line.strip()
    if opening:
        sections.append(f"{OPENING_HEADER}\n{opening}")
    placed = script.outbound_opening_line.strip()
    if placed:
        sections.append(f"{OUTBOUND_OPENING_HEADER}\n{placed}")
    if (said := _notices_section(script)) is not None:
        sections.append(said)

    steps = [step.instruction.strip() for step in script.steps if step.instruction.strip()]
    if steps:
        numbered = "\n".join(f"{i}. {instruction}" for i, instruction in enumerate(steps, 1))
        sections.append(
            "[TASK FLOW] Follow these as a loose outline, one thing at a time. They are "
            "hints, not a rigid script — adapt to what the caller actually says.\n" + numbered
        )

    faqs = [
        (faq.question.strip(), faq.answer.strip())
        for faq in script.faqs
        if faq.question.strip() and faq.answer.strip()
    ]
    if faqs:
        pairs = "\n".join(f"Q: {question}\nA: {answer}" for question, answer in faqs)
        own = script.faq_fallback.strip()
        dont_know = f'say: "{own}"' if own and own != RETIRED_FAQ_FALLBACK else _FAQ_DONT_KNOW
        sections.append(
            "[FAQ] Answer these questions ONLY from the answers written here. If the caller "
            f"asks something these do not cover, do not guess: {dont_know}\n{pairs}"
        )

    # The built-in rule is always first; client extra rules follow. `_rules_are_one_per_line`
    # has already split and trimmed, so every entry is a single clean rule.
    end_rules = [BUILTIN_END_CALL_RULE, *script.end_call_extra_rules]
    sections.append("[END CALL]\n" + "\n".join(f"- {rule}" for rule in end_rules))

    # Always last, always present — the non-removable client-facing guardrails.
    sections.append(GUARDRAILS_BLOCK)

    return "\n\n".join(sections)


__all__ = [
    "ACTIONS_LEAD",
    "ACTIONS_POINTER",
    "BUILTIN_END_CALL_RULE",
    "BUSINESS_HEADER",
    "BUSINESS_NAMES_HEADER",
    "BUSINESS_NAMES_LEAD",
    "CALLER_NAME_SLOT",
    "CALL_BACK",
    "CHECKED_ACTIONS_LEAD",
    "CHECK_LINE",
    "CHECK_WAIT_LEAD",
    "CHECK_WHAT_THEY_SEE",
    "CODE_MIX_SENTENCES",
    "COLLECT_HEADER",
    "DEFAULT_FAQ_FALLBACK",
    "DONE_WHEN_LEAD",
    "ENDING_HEADER",
    "END_OF_CALL",
    "EXAMPLES_POINTER",
    "EXAMPLE_HEADER",
    "EXAMPLE_LEAD",
    "GUARDRAILS_BLOCK",
    "HAND_OVER",
    "KNOWN_FACTS_HEADER",
    "KNOWN_FACTS_LEAD",
    "MAX_PROCEDURE_STEPS",
    "MAX_SCRIPT_STAGES",
    "MAX_STEP_EXAMPLE_TURNS",
    "NOTICES_HEADER",
    "NOTICE_RECORDS",
    "NO_CALL_BACKS_POLICY",
    "OBJECTIONS_LEAD",
    "OPENING_HEADER",
    "OUTBOUND_OPENING_HEADER",
    "OUTCOMES_HEADER",
    "OUTCOMES_LEAD",
    "OUTCOME_IN_STEP",
    "PROCEDURE_HEADER",
    "PROCEDURE_LEAD",
    "PROCEDURE_POINTER",
    "PROCEDURE_STEP_MAX",
    "PROCEDURE_WAIT_MAX",
    "PRONOUNCE_LEAD",
    "QUICK_FACTS_HEADER",
    "QUICK_FACTS_LEAD",
    "RETIRED_FAQ_FALLBACK",
    "SAY_EXACT_LINES",
    "SAY_EXACT_STEP",
    "SCRIPT_SCHEMA_VERSION",
    "SOUNDS_LIKE_LEAD",
    "SOUNDS_LIKE_TONE_LEAD",
    "SPECIAL_TARGETS",
    "STAGE_DETAIL_MAX",
    "STAGE_TITLE_MAX",
    "STANDARD_VARIABLES",
    "STEPS_LEAD",
    "STEP_EXAMPLES_LEAD",
    "STEP_EXAMPLE_MAX",
    "STEP_OUTCOME_MAX",
    "STOPPED_EARLY_RULE",
    "STYLE_HEADER",
    "V1_FAQ_HEADER",
    "V1_ONLY_FIELDS",
    "CallScript",
    "CanvasPosition",
    "Capabilities",
    "CodeMix",
    "CollectField",
    "ConversationStage",
    "ExampleLine",
    "FaqEntry",
    "NativeStep",
    "Objection",
    "ProcedureStep",
    "Pronunciation",
    "ScenarioCoaching",
    "ScenarioQa",
    "ScenarioQaText",
    "ScriptPolicies",
    "ScriptStep",
    "ScriptVariable",
    "SpeakingStyle",
    "StageBranch",
    "StepExamples",
    "StepOutcome",
    "actions_in_step",
    "business_names_of",
    "business_names_section",
    "call_backs_withheld",
    "check_wait",
    "checked_for",
    "compile_call_script",
    "compiled_waits",
    "done_when",
    "examples_pointer",
    "extract_variable_names",
    "fill_spoken_line",
    "fixed_ending",
    "has_checkpoints",
    "is_example_led",
    "mark_variables",
    "native_steps",
    "opening_line_of",
    "outbound_opening_of",
    "outcomes_by_stage",
    "per_call_sections_last",
    "procedure_pointer",
    "pronunciations_of",
    "quick_fact_lines",
    "render_steps",
    "said_notices_of",
    "says_instruction",
    "says_scenario_line",
    "script_seed",
    "script_text",
    "splice_known_facts",
    "splice_quick_facts",
    "stage_steps",
    "substitute_variables",
    "unplaced_lines",
    "upgrade_to_v2",
    "walks_through",
    "without_fixed_ending",
    "without_opening_sections",
    "without_outline",
    "without_placed_opening",
]
