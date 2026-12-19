"""The words of one step of a call, written by one small request (DESIGN §3.2).

The structure is the plan's (`agents/script_plan`); this module only writes words. Each step
gets its own request of a few thousand characters: the step's plan entry, the facts and
source passages that step needs, the call language's register note, the opening line already
said (so the step never says it again), and the steps either side of it. The answer is a
strict JSON object: an English instruction of one or two sentences, the actions one by one
with what shows each is done, and example turns in every call language (`MIN_TURNS` ordinary
turns, a turn for a confused caller, one for a caller stuck on the action, and on the first
step a busy one). Examples rather than rules: the in-call model copies what it is shown
(03 §5), so a turn that strays into another step's job is copied there too.

Why one request per step rather than one whole-script pass: the whole-script requests were
32-72k characters against a rulebook that contradicted itself (01 §4-5), and models follow
long instruction lists less reliably and favour what comes first (03 §2, IFScale, Lost in the
Middle). Each step is checked as soon as it is written (`script_writer.checked`) and only a
failing step is written again, told exactly what failed.

What code decides is not in these prompts: the step's ways out, its number, its place, the
details it collects, the opening and the notices (hard rule 5) are the plan's and the
platform's. A rule code enforces is never also stated here (01 §5's conflicts).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from whyb_shared import call_words
from whyb_shared.business_frame import BUSINESS_FRAME
from whyb_shared.call_script import (
    MAX_PROCEDURE_STEPS,
    MAX_SCENARIO_QA,
    MAX_SCRIPT_OBJECTIONS,
    PROCEDURE_STEP_MAX,
    PROCEDURE_WAIT_MAX,
    STAGE_DETAIL_MAX,
    STEP_EXAMPLE_MAX,
    Objection,
    ProcedureStep,
    ScenarioQa,
    StepExamples,
)
from whyb_shared.spoken_guard import (
    MARKDOWN_RULE,
    english_problem,
    has_indic_letters,
    honorific_once,
    said_as_read,
    spoken_swapped,
)
from whyb_shared.spoken_style import style_for

from apps.api.agents.call_rules import (
    ANSWERED_CALL_RULE,
    ANSWERED_OPENING_RULE,
    PLACED_FIRST_STAGE_RULE,
    fact_labels_rule,
)
from apps.api.agents.owner_plan_shapes import CHECK_KEY, CHECK_TURN_NOTE, REASON_FIRST
from apps.api.agents.owner_plan_text import OwnerAction, says_first
from apps.api.agents.script_lint import PLACED_LATER_RULE, names_caller_action, split_actions
from apps.api.agents.script_plan import EXAMPLE_LIMITS, PlanStep, ScriptPlan
from apps.api.agents.turn_checks import without_reaction
from apps.workers.script_assist import JsonAnswer, ScriptBrief, UnusableAnswerError, ask_json

if TYPE_CHECKING:
    from apps.workers.extraction import TenantModelLeg

#: Normal example turns a step is written with per language, asked for and kept (founder,
#: 27 Nov 2026): three is the fewest that still reads as a pattern to vary rather than a
#: line to repeat, and each turn more in every step of every language is what pushed
#: written scripts far past their target (Rytu Khata draft, 27 Nov 2026: 19,162 characters).
#: An owner may hold up to `EXAMPLE_LIMITS.turns_max` in the editor; the writer writes this.
MIN_TURNS: Final = EXAMPLE_LIMITS.turns_min
#: One step's answer, in tokens: a ceiling, not a target (billing follows use).
STEP_MAX_TOKENS: Final = 3_000
#: The source passages one step's request carries, in characters.
PASSAGES_BUDGET: Final = 1_500
#: The owner's facts one request carries, in characters.
FACTS_BUDGET: Final = 600
#: The main task as one step's request carries it, in characters.
TASK_BUDGET: Final = 1_200
REGISTER_BUDGET: Final = 500

#: What every writer of a line is told about offers (founder, 28 Nov 2026: a closing "the free
#: support available from our Hyderabad team" from the facts "free for farmers" and "based in
#: Hyderabad"). Checked by `script_lint.offer_problem`, which blocks.
OFFER_RULE: Final = (
    "Offer no support, help, team, service, guarantee or reassurance, and call nothing free, "
    "unless one fact says exactly that; never fuse two facts into a new claim."
)

STEP_INSTRUCTION: Final = (
    f"You write one step of the phone call script of an AI voice agent for {BUSINESS_FRAME}. "
    "You are given its plan, facts, sources, call language, the opening and the steps around "
    "it. Return JSON:\n"
    "instruction: one or two plain English sentences, under 200 characters: what the agent "
    "does here and when it is done; with a procedure, its aim only, never its actions listed "
    "again.\n"
    "procedure: when the step walks the person through doing something themselves, the "
    "actions in order, one action each, as short English instructions: one thing to do, "
    "never two joined by and or then; wait_for says what they see, have or say once that "
    "action is done, never that they confirm or tell you, never a question the agent asks. "
    "Empty when there is nothing to do but talk.\n"
    "examples: per call language, as people really say it on the phone, in its own letters, "
    f"English product words as the owner writes them. turns: exactly {MIN_TURNS} different "
    "ways to say the agent's turn in this step; "
    "each gives ONE action or asks ONE question, never two joined, then stops; in a step "
    "with actions every turn gives the first action only and asks nothing. confused: what "
    "the agent says when the person did not follow, the same action again in fewer, simpler "
    "words. stuck: one smaller hint for the same action when they cannot do it, never a call "
    "back, a later call or a hand over. busy: on the first step only, an offer to go on "
    "another time, naming no time and never asking them to call; otherwise empty. Turns are "
    "short, and no sentence is said in two parts of the step.\n"
    "Every line belongs to THIS STEP alone: it never names an action, place or thing of "
    "another step, and never does the job of the step after it. No word is said twice in a "
    "row.\n"
    "qa: up to 3 questions a person may ask at this step, each answered in plain English "
    "from the fact that answers it, and only where one does.\n"
    "Every turn starts with its own point and never asks them to say when they are done. "
    "Never tell them anything about them or the business that the step, facts or sources do "
    "not say, nor that records show something: the agent looks nothing up. Use only the "
    "facts, figures and names given. "
    f"{OFFER_RULE} No brackets, markdown, symbols, lists or emoji. Return ONLY JSON."
)

#: What a step that walks the person through a phone, an app or a website is told besides
#: (`screen_step`). Kept out of `STEP_INSTRUCTION` because every business's every step read
#: it: a booking or an enquiry step was told about buttons, browsers and stores it never
#: has, which pulls the writer towards a guided set-up the business does not do.
SCREEN_NOTE: Final = (
    "On their screen, one tap, entry or pick per action; each screen and button by its exact "
    "name from the facts or owner, in English in double quotes; name no other, guide in "
    "plain words."
)
#: Added to `SCREEN_NOTE` only where the business's words name a device, a browser or a
#: store: each device has its own path (`owner_plan_shapes.device_split`).
DEVICE_NOTE: Final = "One device's step names only its browser or store."

#: English words of a step done on a screen. The call languages' own action words come from
#: `script_lint.names_caller_action`, read only on text in their letters, where its English
#: verbs ("enter", "choose") cannot fire on a booking.
_SCREEN_WORDS: Final = call_words.LivePattern(
    lambda: call_words.say("step_writer._SCREEN_WORDS"), re.IGNORECASE
)
_DEVICE_WORDS: Final = call_words.LivePattern(
    lambda: call_words.say("step_writer._DEVICE_WORDS"), re.IGNORECASE
)


def _business_words(ask: StepAsk) -> str:
    """What the owner wrote for the call and this step, which decides how it is guided."""
    return " ".join((ask.main_task, ask.instruction, ask.owner_words, ask.step.intent))


def screen_step(ask: StepAsk) -> bool:
    """Whether a step walks the person through their own phone, app or website: the owner
    gave it actions, or what the call is for, the owner's words for it or its intent name a
    screen. Read from the business's own words, so a business whose calls never touch a
    screen is never written for one."""
    if ask.owner_actions:
        return True
    text = _business_words(ask)
    if _SCREEN_WORDS.search(text):
        return True
    return has_indic_letters(text) and names_caller_action(text)


def screen_note(ask: StepAsk) -> str:
    """`SCREEN_NOTE`, with `DEVICE_NOTE` where the business's words name a device; "" for a
    step that touches no screen."""
    if not screen_step(ask):
        return ""
    if _DEVICE_WORDS.search(_business_words(ask)):
        return f"{SCREEN_NOTE} {DEVICE_NOTE}"
    return SCREEN_NOTE


OPENING_NOTE: Final = (
    "The opening line has already greeted the person, said who is calling and why, and asked "
    "whether now is a good time; this step goes on from their answer and says none of that "
    "again, nor asks again whether to go ahead: their yes to the opening is the go-ahead."
)
CLOSE_NOTE: Final = (
    "This is the last step: one short turn that only thanks them and says goodbye. It offers "
    "nothing, promises no help, team or service, and asks nobody to call or contact the "
    "business. confused and stuck stay empty."
)
SIDE_NOTE: Final = "Only some callers reach this step, through a way out: write it for them alone."
#: Introduces the owner's own words for this step (`StepAsk.owner_words`).
OWNER_PART_NOTE: Final = (
    "The owner wrote this for this step; carry out every case, label and answer in it, in "
    "their meaning, each screen by the name they give:"
)
#: An owner's (or the shape's) "first say X, then ask": the turns, not only the instruction,
#: must say it, or the person is asked before they know why (Rytu Khata, 28 Nov 2026).
SAY_FIRST_NOTE: Final = (
    "The instruction and every language's first turn first say {said}, then ask; no turn "
    "asks before saying it."
)
#: Introduces the owner's actions as code read them (`StepAsk.owner_actions`).
OWNER_ACTIONS_NOTE: Final = (
    "The owner's actions for this step, in order; the procedure is exactly these, one entry "
    "each, in their words, and the turns give the first. Where an action leaves a choice to "
    "the person, never make it for them:"
)


def owner_actions_listed(actions: Sequence[OwnerAction]) -> str:
    """The owner's actions numbered, each checkpoint said after its action."""
    return " ".join(
        f"{n}. {a.action.rstrip('.')}"
        + (
            f" (then ask what they see; go on only when they describe {a.check})."
            if a.check
            else "."
        )
        for n, a in enumerate(actions, 1)
    )


#: Introduces the actions of the owner's current script for the same step (`StepAsk.kept`):
#: a whole rewrite is written from no base, and without them a 30 Nov 2026 draft chose the
#: language under "Settings" for an app whose script the owner kept chose it under "Profile".
KEPT_NOTE: Final = (
    'The owner\'s current script, in its step "{name}", has these actions; its screens and '
    "buttons are the app's real ones, so where this step does the same, name those and no "
    "others:"
)

OWNERS_NOTE: Final = (
    "The owner wrote what this step does; their words are its instruction, kept word for "
    "word. Write the actions and turns that carry out every case and detail they name."
)


def _object(properties: dict[str, object]) -> dict[str, object]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


_EXAMPLES: Final = _object(
    {
        "turns": {"type": "array", "items": {"type": "string"}},
        "confused": {"type": "string"},
        "stuck": {"type": "string"},
        "busy": {"type": "string"},
    }
)


def step_format(languages: Sequence[str]) -> dict[str, object]:
    """The step's answer under a strict schema, one examples object per call language."""
    schema = _object(
        {
            "instruction": {"type": "string"},
            "procedure": {
                "type": "array",
                "items": _object({"action": {"type": "string"}, "wait_for": {"type": "string"}}),
            },
            "examples": _object(dict.fromkeys(languages, _EXAMPLES)),
            "qa": {
                "type": "array",
                "items": _object({"question": {"type": "string"}, "answer": {"type": "string"}}),
            },
        }
    )
    return {
        "type": "json_schema",
        "json_schema": {"name": "whyb_script_step", "strict": True, "schema": schema},
    }


@dataclass(frozen=True, slots=True)
class StepWords:
    """One step's words as the writer returned them, read and shaped by code."""

    instruction: str
    procedure: tuple[ProcedureStep, ...] = ()
    examples: dict[str, StepExamples] = field(default_factory=dict)
    qa: tuple[ScenarioQa, ...] = ()


_WORD: Final = re.compile(r"[^\W_]{3,}", re.UNICODE)
_PARAGRAPH: Final = re.compile(r"\n\s*\n|(?<=[.!?])\s+(?=[A-Z])")


def _words(text: str) -> set[str]:
    return {w.casefold() for w in _WORD.findall(text)}


def passages(text: str, about: str, *, budget: int = PASSAGES_BUDGET) -> str:
    """The parts of `text` (the sources) that share the most words with `about` (the step),
    in their own order, within `budget` characters. Picked by word overlap rather than by a
    second model call: deterministic, free, and a step about logging in gets the passage
    that names the login screen."""
    wanted = _words(about)
    if not text.strip() or not wanted:
        return ""
    parts = [" ".join(p.split()) for p in _PARAGRAPH.split(text) if p.strip()]
    scored = sorted(
        ((len(_words(p) & wanted), i) for i, p in enumerate(parts)), key=lambda s: (-s[0], s[1])
    )
    chosen: list[int] = []
    used = 0
    for score, i in scored:
        if score == 0:
            break
        size = min(len(parts[i]), 600)
        if used + size > budget:
            continue
        chosen.append(i)
        used += size
    return "\n".join(f"- {parts[i][:600]}" for i in sorted(chosen))


#: Words that tie no fact to a step: every fact and step says them.
_COMMON: Final = call_words.Live(lambda: frozenset(call_words.words("step_writer._COMMON")))


def facts_for(facts: Sequence[str], about: str, *, budget: int = FACTS_BUDGET) -> tuple[str, ...]:
    """The owner's facts one request carries, each whole: those sharing the most words with
    `about` (the step, or the call and its steps) first, then the rest in the owner's order,
    as many as fit in `budget` characters, given back in the owner's order.

    Whole facts, picked for the step, rather than the first `budget` characters of them
    all: the profile's hours, branches and offers come first, so a cut there left the
    business's own facts (D-1071) out of every step, and a fact cut mid-figure ("Fee: Rs 5"
    of "Rs 500") handed the writer a figure the business never gave."""
    common = _COMMON()
    wanted = _words(about) - common
    lines = [" ".join(f.split()) for f in facts if f.strip()]
    ranked = sorted(
        range(len(lines)), key=lambda i: (-len((_words(lines[i]) - common) & wanted), i)
    )
    chosen: list[int] = []
    used = 0
    for i in ranked:
        size = len(lines[i]) + (2 if chosen else 0)
        if used + size > budget:
            continue
        chosen.append(i)
        used += size
    return tuple(lines[i] for i in sorted(chosen))


def register_note(language: str) -> str:
    """How the call language is spoken, in a few sentences (the reviewed style file's own
    register text, never edited here)."""
    style = style_for(language)
    if style is None:
        return ""
    return f"{style.register_name}. {style.register}"[:REGISTER_BUDGET]


@dataclass(frozen=True, slots=True)
class StepAsk:
    """What one step's request is written from."""

    brief: ScriptBrief
    plan: ScriptPlan
    step: PlanStep
    languages: tuple[str, ...]
    opening: str
    main_task: str = ""
    sources: str = ""
    instruction: str = ""
    tone: str = ""
    #: The step as it stands, when it is written again.
    current: str = ""
    #: What failed the checks last time, exactly as the checks said it.
    problems: tuple[str, ...] = ()
    #: The part of the owner's laid-out request about this step, in their words
    #: (`script_writer.owner_section`).
    owner_words: str = ""
    #: The actions code read from that part (`owner_plan_text.owner_steps`), which become
    #: the step's procedure as they are; the turns are written for them.
    owner_actions: tuple[OwnerAction, ...] = ()
    #: The step of the owner's current script that does what this one does, by name, with its
    #: actions (`script_lint.kept_step`); None when there is none.
    kept: tuple[str, tuple[str, ...]] | None = None


def _after(plan: ScriptPlan, step: PlanStep) -> PlanStep | None:
    """The numbered step the call goes on to from `step`; None for a side step, which is
    reached through a way out and leaves by its own."""
    if step.side:
        return None
    at = plan.index(step.key)
    return next((s for s in plan.steps[at + 1 :] if not s.side), None)


def step_request(ask: StepAsk) -> str:
    """One step's request text."""
    brief, plan, step = ask.brief, ask.plan, ask.step
    first = plan.first is not None and step.key == plan.first.key
    close = plan.close is not None and step.key == plan.close.key
    about = " ".join((step.name, step.intent, step.outcome, *step.collect))
    shown = facts_for(brief.facts, f"{about} {ask.owner_words}")
    lines = [
        f"Business: {brief.business_name or 'not given'}",
        *([kind] if (kind := brief.business_type_line()) else []),
        *([does] if (does := brief.fit.does_text()) else []),
        *([f"Agent name: {brief.agent_name}"] if brief.agent_name else []),
        ("The agent places this call." if brief.places_calls() else "The agent answers this call."),
        f"Call languages: {', '.join(ask.languages)}",
    ]
    register = register_note(brief.language)
    if register:
        lines.append(f"How {brief.language} is spoken on these calls: {register}")
    if ask.tone:
        lines.append(f"Tone: {ask.tone}")
    if ask.main_task.strip():
        lines.append(f"What the call is for: {' '.join(ask.main_task.split())[:TASK_BUDGET]}")
    if ask.instruction.strip():
        lines.append(f"The owner asks: {' '.join(ask.instruction.split())[:TASK_BUDGET]}")
    if shown:
        lines.append(f"The owner's facts: {'; '.join(shown)}")
        if labels := fact_labels_rule(shown):
            lines.append(labels)
    found = passages(ask.sources, about)
    if found:
        lines.append(f"From the business's sources:\n{found}")
    if ask.opening.strip():
        lines.append(f"The opening line, already said: {ask.opening.strip()}")
    previous = plan.before(step.key)
    if previous is not None and not first:
        lines.append(f'The step before: "{previous.name}": {previous.intent}')
    after = _after(plan, step)
    if after is not None:
        # Shown so the step can leave it alone: the Introduction of 27 Nov 2026 pitched what
        # its next step ("Why we called") was there to say.
        lines.append(
            f'The step after, which does its own job (leave it to that step): "{after.name}": '
            f"{after.intent}"
        )
    lines.append(f'THIS STEP: "{step.name}"')
    lines.append(f"What it does: {step.intent}")
    if ask.owner_words.strip():
        lines.append(f"{OWNER_PART_NOTE} {' '.join(ask.owner_words.split())}")
    if ask.owner_actions:
        lines.append(OWNER_ACTIONS_NOTE + " " + owner_actions_listed(ask.owner_actions))
    if ask.kept is not None and not ask.owner_actions:
        name, actions = ask.kept
        lines.append(KEPT_NOTE.format(name=name) + " " + "; ".join(actions))
    if guided := screen_note(ask):
        lines.append(guided)
    if step.outcome:
        lines.append(f"Done when: {step.outcome}")
    if step.collect:
        lines.append("Details it asks, one a turn: " + "; ".join(step.collect))
    if first:
        lines.append(f"This is the first step. {OPENING_NOTE}")
        if brief.places_calls():
            lines.append(f"{PLACED_FIRST_STAGE_RULE}.")
    if brief.answers_calls():
        lines.append(f"{ANSWERED_CALL_RULE}.")
    if close:
        lines.append(CLOSE_NOTE)
    said_first = says_first(step.intent) or says_first(ask.owner_words)
    if step.key == CHECK_KEY:
        lines.append(CHECK_TURN_NOTE)
    elif said_first or (first and step.intent.startswith(REASON_FIRST)):
        lines.append(SAY_FIRST_NOTE.format(said=said_first or "why this call is made"))
    if step.owners and plan.source == "owner":
        lines.append(OWNERS_NOTE)
    if step.side:
        lines.append(SIDE_NOTE)
    if ask.current.strip():
        lines.append(f"The step as it is now (JSON): {ask.current}")
    if ask.problems:
        lines.append(
            "Write the step again. The last answer failed these checks; fix each and keep "
            "everything else:\n" + "\n".join(f"- {p}" for p in ask.problems)
        )
    return "\n".join(lines)


#: The `call_words.json` entry of the particles a written line has said twice in a row,
#: collapsed to one by code. A word said twice in general is not a defect, since Telugu and
#: Hindi double words on purpose (reduplication), so the list holds only particles a native
#: reviewer has named; the words are data, never typed here.
DOUBLED_PARTICLES_KEY: Final = "step_writer.DOUBLED_PARTICLES"


def doubled_particles() -> tuple[str, ...]:
    return call_words.words(DOUBLED_PARTICLES_KEY)


def _doubled_source() -> str:
    particles = doubled_particles()
    if not particles:
        return call_words.NEVER
    return r"(?<!\S)(" + "|".join(map(re.escape, particles)) + r")(?:\s+\1)+(?=[\s,.!?।]|$)"


_DOUBLED: Final = call_words.LivePattern(_doubled_source)


def undoubled(line: str) -> str:
    """`line` with a particle said twice in a row (`doubled_particles`) said once, and with
    the honorific after a word that already has it joined dropped
    (`spoken_guard.honorific_once`)."""
    return honorific_once(_DOUBLED.sub(r"\1", line))


def _text(value: Any, limit: int) -> str:
    """A field of a writer's answer as it is stored: on one line, cut to `limit`, and without
    the markdown a chat model adds (`spoken_guard.said_as_read`), whatever the field: the
    voice reads a mark out, and an instruction's link is copied into what the agent says."""
    return " ".join(said_as_read(value).split())[:limit] if isinstance(value, str) else ""


def parsed_step(
    raw: dict[str, Any], *, languages: Sequence[str], first: bool, close: bool, allowed: str = ""
) -> StepWords:
    """The answer read into a step's words, with the textbook words in every turn swapped for
    their spoken forms by code (`spoken_guard.spoken_swapped`). Refused with what is wrong
    when it has no English instruction or too few turns in a call language."""
    problems: list[str] = []
    instruction = _text(raw.get("instruction"), STAGE_DETAIL_MAX)
    if not instruction:
        problems.append("instruction: is empty; say what the agent does in this step")
    elif (wrong := english_problem("instruction", instruction)) is not None:
        problems.append(wrong)
    procedure = []
    for row in raw.get("procedure") or []:
        if not isinstance(row, dict):
            continue
        action = without_reaction(_text(row.get("action"), PROCEDURE_STEP_MAX))
        if not action:
            continue
        if has_indic_letters(action):
            problems.append("procedure: write each action in plain English")
            break
        # An action that joins two is split by code, the last part keeping what shows it is
        # done: the example turns are written from this list, and a joined entry came back
        # joined in every turn after every repair (28 Nov 2026: "open the menu and tap Add to
        # Home screen"). Only here, where the writer writes the list, never on a kept script.
        parts = split_actions(action)
        wait_for = _text(row.get("wait_for"), PROCEDURE_WAIT_MAX)
        procedure += [
            ProcedureStep(
                action=part[:PROCEDURE_STEP_MAX], wait_for=wait_for if n == len(parts) - 1 else ""
            )
            for n, part in enumerate(parts)
        ]
    examples: dict[str, StepExamples] = {}
    given = raw.get("examples") if isinstance(raw.get("examples"), dict) else {}
    for tag in languages:
        block = given.get(tag) if isinstance(given, dict) else None
        block = block if isinstance(block, dict) else {}

        def said(value: Any, *, tag: str = tag) -> str:
            line = undoubled(spoken_swapped(_text(value, STEP_EXAMPLE_MAX), tag, allowed=allowed))
            # The close thanks before its goodbye, which is its point (`reacted_line`).
            return line if close else without_reaction(line)

        turns = [t for t in (said(v) for v in block.get("turns") or []) if t]
        lines = [*turns, *(said(block.get(k)) for k in ("confused", "stuck", "busy"))]
        # A turn in an Indian-language call with none of that language's letters is an
        # English line (26 Nov 2026: "Yes, please feel free to reach out to us…" as the
        # Telugu close). English words inside a Telugu line stay: the reviewed spoken style
        # keeps some ("details", "thanks").
        if not tag.casefold().startswith("en") and any(
            line and not has_indic_letters(line) for line in lines
        ):
            problems.append(f"examples.{tag}: write every line in {tag}'s own script, not English")
        wanted = 1 if close else MIN_TURNS
        if len(turns) < wanted:
            problems.append(
                f"examples.{tag}.turns: "
                + ("give one turn" if close else f"give {MIN_TURNS} different turns")
            )
        examples[tag] = StepExamples(
            turns=turns[:MIN_TURNS],
            confused="" if close else said(block.get("confused")),
            stuck="" if close else said(block.get("stuck")),
            busy=said(block.get("busy")) if first else "",
        )
    qa = [
        ScenarioQa(question=q, answer=a)
        for row in (raw.get("qa") or [])[:3]
        if isinstance(row, dict)
        and (q := _text(row.get("question"), 300))
        and (a := _text(row.get("answer"), 1000))
        and not has_indic_letters(a)
    ]
    if problems:
        raise UnusableAnswerError("; ".join(problems))
    return StepWords(
        instruction=instruction,
        procedure=tuple(procedure[:MAX_PROCEDURE_STEPS]),
        examples={tag: ex for tag, ex in examples.items() if not ex.is_empty},
        qa=tuple(qa[:MAX_SCENARIO_QA]),
    )


async def write_step(
    ask: StepAsk,
    *,
    tenant_leg: TenantModelLeg | None,
    quota_exhausted: bool,
    timeout_s: float,
    allowed: str = "",
) -> JsonAnswer[StepWords]:
    """One step's words, or the ladder's refusal (metered by the caller). A shape problem
    gets the ladder's one repair round; what the checks find is the caller's to send back."""
    plan, step = ask.plan, ask.step
    first = plan.first is not None and step.key == plan.first.key
    close = plan.close is not None and step.key == plan.close.key

    def parse(raw: dict[str, Any]) -> StepWords:
        return parsed_step(raw, languages=ask.languages, first=first, close=close, allowed=allowed)

    return await ask_json(
        step_request(ask),
        STEP_INSTRUCTION,
        parse=parse,
        azure_format=step_format(ask.languages),
        tenant_leg=tenant_leg,
        quota_exhausted=quota_exhausted,
        max_tokens=STEP_MAX_TOKENS,
        task="step_words",
        timeout_s=timeout_s,
        repair_rounds=1,
        # A step is short enough for the standby's ceiling, so it may answer.
        standby_after_answer=True,
    )


# --- the parts outside the steps -------------------------------------------------------

FRAME_INSTRUCTION: Final = (
    f"You write the frame of the phone call script of an AI voice agent for {BUSINESS_FRAME}, "
    "in plain English, from the business, what the call is for and its steps. Return JSON: "
    "identity: one sentence on the agent's job in this business's own terms; goal: one "
    "sentence on what a good call reaches; business_line: under 200 characters on what the "
    "business is, never a street address or PIN code; outbound_purpose: for a call the agent "
    "places, one sentence on why this person is called (what they did, or that it checks how "
    "they are getting on), never the task it will do, else empty; ending: one sentence on "
    "how the agent closes the call; objections: 2 to 5 "
    "things this business's callers really say against it, each with how the agent answers, "
    "only from the facts given; where the facts say nothing, the agent says plainly that it "
    "does not have that detail, and where a fact answers it the answer says that fact; each "
    "response in the call language given, as the agent says it. The ending only thanks and "
    "says goodbye, offering nothing and asking nobody to call. Never a discount or figure the "
    f"facts do not give. {OFFER_RULE} A place fact says only where the business is, never "
    "that a team there helps. Where the owner gives an answer, that answer is the response, "
    "in its meaning. Return ONLY JSON."
)

_FRAME_FORMAT: Final[dict[str, object]] = {
    "type": "json_schema",
    "json_schema": {
        "name": "whyb_script_frame",
        "strict": True,
        "schema": _object(
            {
                "identity": {"type": "string"},
                "goal": {"type": "string"},
                "business_line": {"type": "string"},
                "outbound_purpose": {"type": "string"},
                "ending": {"type": "string"},
                "objections": {
                    "type": "array",
                    "items": _object(
                        {"objection": {"type": "string"}, "response": {"type": "string"}}
                    ),
                },
            }
        ),
    },
}


@dataclass(frozen=True, slots=True)
class Frame:
    identity: str = ""
    goal: str = ""
    business_line: str = ""
    outbound_purpose: str = ""
    ending: str = ""
    objections: tuple[Objection, ...] = ()

    def fields(self) -> dict[str, Any]:
        return {
            "identity": self.identity,
            "goal": self.goal,
            "business_line": self.business_line,
            "outbound_purpose": self.outbound_purpose,
            "ending": self.ending,
            "objections": list(self.objections),
        }


def frame_request(
    brief: ScriptBrief,
    plan: ScriptPlan,
    main_task: str,
    sources: str,
    answers: Sequence[tuple[str, str]] = (),
) -> str:
    steps = "\n".join(f"{i}. {s.name}: {s.intent}" for i, s in enumerate(plan.steps, 1))
    owners = "; ".join(f'"{asked}": {said}' for asked, said in answers)
    shown = facts_for(brief.facts, f"{main_task} {steps} {owners}")
    found = passages(sources, f"{main_task} {steps}")
    return "\n".join(
        line
        for line in (
            f"Business: {brief.business_name or 'not given'}",
            brief.business_type_line(),
            "The agent places the calls." if brief.places_calls() else "The agent answers calls.",
            f"Call language: {brief.language}",
            brief.fit.brief_text(),
            f"What the call is for: {' '.join(main_task.split())[:TASK_BUDGET]}"
            if main_task.strip()
            else "",
            f"The owner's facts: {'; '.join(shown)}" if shown else "",
            fact_labels_rule(shown),
            f"From the business's sources:\n{found}" if found else "",
            f"The steps:\n{steps}",
            f"The owner's answers to callers' questions, each an objection: {owners}"
            if owners
            else "",
            f"{PLACED_LATER_RULE}." if brief.places_calls() else "",
            f"{ANSWERED_CALL_RULE}." if brief.answers_calls() else "",
        )
        if line
    )


def parsed_frame(raw: dict[str, Any], *, placed: bool) -> Frame:
    texts = {
        key: _text(raw.get(key), 200 if key == "business_line" else 1000)
        for key in ("identity", "goal", "business_line", "outbound_purpose", "ending")
    }
    wrong = [p for key, value in texts.items() if (p := english_problem(key, value))]
    if wrong:
        raise UnusableAnswerError("; ".join(wrong))
    objections = tuple(
        Objection(objection=o, response=r)
        for row in (raw.get("objections") or [])[:MAX_SCRIPT_OBJECTIONS]
        if isinstance(row, dict)
        and (o := _text(row.get("objection"), 300))
        and (r := _text(row.get("response"), 1000))
    )
    return Frame(
        identity=texts["identity"],
        goal=texts["goal"],
        business_line=texts["business_line"],
        outbound_purpose=texts["outbound_purpose"][:300] if placed else "",
        ending=texts["ending"],
        objections=objections[:5],
    )


async def write_frame(
    brief: ScriptBrief,
    plan: ScriptPlan,
    *,
    main_task: str,
    sources: str,
    tenant_leg: TenantModelLeg | None,
    quota_exhausted: bool,
    timeout_s: float,
    answers: Sequence[tuple[str, str]] = (),
) -> JsonAnswer[Frame]:
    placed = brief.places_calls()
    return await ask_json(
        frame_request(brief, plan, main_task, sources, answers),
        FRAME_INSTRUCTION,
        parse=lambda raw: parsed_frame(raw, placed=placed),
        azure_format=_FRAME_FORMAT,
        tenant_leg=tenant_leg,
        quota_exhausted=quota_exhausted,
        max_tokens=2_000,
        task="step_frame",
        timeout_s=timeout_s,
    )


PARTS_INSTRUCTION: Final = (
    "You fix single lines of an AI phone agent's call script that failed a check. You are "
    "given each line with where it is and what failed. Return JSON: parts, one per line "
    "given, each with its path and the fixed text, changing only what the check named. A "
    "line in plain English stays in plain English; a line the agent says stays in the call "
    f"language as people speak it, starting with its point; {MARKDOWN_RULE}. Return ONLY JSON."
)

_PARTS_FORMAT: Final[dict[str, object]] = {
    "type": "json_schema",
    "json_schema": {
        "name": "whyb_script_parts",
        "strict": True,
        "schema": _object(
            {
                "parts": {
                    "type": "array",
                    "items": _object({"path": {"type": "string"}, "text": {"type": "string"}}),
                }
            }
        ),
    },
}


def parts_request(
    lines: Sequence[tuple[str, str, Sequence[str]]], language: str, *, answered: bool = False
) -> str:
    out = [f"Call language: {language}"]
    if answered:
        out.append(f"{ANSWERED_CALL_RULE}.")
        if any(path == "opening_line" for path, _said, _problems in lines):
            out.append(f"The opening_line {ANSWERED_OPENING_RULE}.")
    for path, said, problems in lines:
        out.append(f"{path}: {said}\n  failed: {'; '.join(problems)}")
    return "\n".join(out)


def parsed_parts(raw: dict[str, Any], paths: Sequence[str]) -> dict[str, str]:
    wanted = set(paths)
    out = {
        str(row.get("path")): _text(row.get("text"), 1000)
        for row in raw.get("parts") or []
        if isinstance(row, dict) and row.get("path") in wanted and _text(row.get("text"), 1000)
    }
    if not out:
        raise UnusableAnswerError("parts: give each line given, fixed, under its path")
    return out


async def write_parts(
    lines: Sequence[tuple[str, str, Sequence[str]]],
    *,
    language: str,
    tenant_leg: TenantModelLeg | None,
    quota_exhausted: bool,
    timeout_s: float,
    answered: bool = False,
) -> JsonAnswer[dict[str, str]]:
    """Lines outside the steps (a quick fact's answer, an objection's, the goal) fixed one by
    one, in one small request. `answered`: an Inbound line's, told what its calls are."""
    paths = [path for path, _said, _problems in lines]
    return await ask_json(
        parts_request(lines, language, answered=answered),
        PARTS_INSTRUCTION,
        parse=lambda raw: parsed_parts(raw, paths),
        azure_format=_PARTS_FORMAT,
        tenant_leg=tenant_leg,
        quota_exhausted=quota_exhausted,
        max_tokens=1_500,
        task="step_parts",
        timeout_s=timeout_s,
    )


__all__ = [
    "CLOSE_NOTE",
    "DEVICE_NOTE",
    "DOUBLED_PARTICLES_KEY",
    "FRAME_INSTRUCTION",
    "MIN_TURNS",
    "OFFER_RULE",
    "OPENING_NOTE",
    "PARTS_INSTRUCTION",
    "SCREEN_NOTE",
    "STEP_INSTRUCTION",
    "Frame",
    "StepAsk",
    "StepWords",
    "doubled_particles",
    "facts_for",
    "parsed_frame",
    "parsed_parts",
    "parsed_step",
    "passages",
    "register_note",
    "screen_note",
    "screen_step",
    "step_format",
    "step_request",
    "undoubled",
    "write_frame",
    "write_parts",
    "write_step",
]
