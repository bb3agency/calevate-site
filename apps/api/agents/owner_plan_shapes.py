"""Call shapes code lays over a plan before a word is written (D-1059, founder, 28 Nov 2026).

Two shapes, each chosen from what the call is for and never from one business's name:

* **Adoption / check-in.** A call whose job is getting people to start, or keep, using what the
  business offers (an app, a portal, a service, a card) does not open on the set-up. Its first
  step asks, as the reason for the call, whether they have started using it, and their answer
  picks the way: already using goes to "how it is going" and skips set-up; not yet goes to one
  open question about why, then the one benefit the owner's facts give for that reason, then the
  set-up the plan already holds; set up but unused skips to the first real use. Why people do
  not start is noted as a typed detail (`ADOPTION_REASON_FIELD`), which the job gets as a lead
  suggestion the owner accepts (`workers/field_suggestions.shape_suggestions`), so a campaign's
  results show why people do not adopt.
* **One path per device.** A step whose actions differ by device (installing an app, adding a
  website to the home screen, opening a portal) asks which device they use and goes to a side
  step written for that device alone, for each device the call's task or the owner's facts
  name (`calevate_shared.device_paths`). The device is asked once: every later step goes by
  that answer (`device_split`), and steps an outline laid out one per device are regrouped
  under the one question (`device_grouped`).

Why structure by code rather than a rule in the outline's prompt: the outline already plans
the set-up steps well, and what it got wrong (a "check interest" first step that pitched the
app, one step for both phones) is structure, which code can lay exactly and the checks then
read like any other plan. The owner's own steps are never reshaped: their words and order are
theirs (`owner_plan.with_owner_plan`).
"""

from __future__ import annotations

import re
import sys
from dataclasses import replace
from itertools import pairwise
from typing import Final

from calevate_shared.call_script import (
    MAX_PROCEDURE_STEPS,
    MAX_SCRIPT_STAGES,
    MAX_STAGE_BRANCHES,
    SPECIAL_TARGETS,
    STAGE_TITLE_MAX,
)
from calevate_shared.call_words import LivePattern, say
from calevate_shared.device_paths import (
    Platform,
    depends_on_device,
    named_platforms,
    task_in,
    way_for,
)
from calevate_shared.extraction import ExtractionField

from apps.api.agents.owner_plan import numbered_items
from apps.api.agents.owner_plan_text import (
    PART_JOIN,
    OwnerSection,
    bare_step_number,
    device_ways,
    owner_cases,
    owner_routes,
    owner_sections,
    owner_steps,
    part_for,
    routes_only,
    says_first,
    section_for,
    whole_part,
)
from apps.api.agents.script_plan import (
    BUSY_WAY_OUT,
    NOT_FOR_THEM_WAY_OUT,
    PlanStep,
    ScriptPlan,
    WayOut,
)

#: A call whose job is getting people to start or keep using something. English, because
#: what a call is for is written in English (the owner's brief or Pip's main task).
_ADOPTION: Final = re.compile(
    r"\b(?:start(?:ed|s)?|begin|began|keep|kept|stop(?:ped|s)?|still|are|is|not|been)\s+"
    r"using\b"
    r"|\b(?:check|see|find\s+out|know)\w*\s+(?:if|whether)\b[^.]{0,80}"
    r"\b(?:us(?:e|es|ing)|install\w*|set\s*up|activated?)\b"
    r"|\badopt(?:ion|ing|s)?\b|\bonboard(?:ing)?\b"
    r"|\bactivat\w+\b[^.]{0,30}\b(?:account|app|card|service|plan|membership)\b"
    r"|\bguid\w+\b[^.]{0,40}\b(?:install|set\s*(?:it\s+)?up|download)\w*\b",
    re.IGNORECASE,
)

CHECK_KEY: Final = "where-they-are"
GOING_KEY: Final = "how-it-is-going"
WHY_KEY: Final = "why-not-yet"
ADOPTION_KEYS: Final = frozenset({CHECK_KEY, GOING_KEY, WHY_KEY})

CHECK_INTENT: Final = (
    "First say warmly, in one sentence, that this call is to check whether they have started "
    "using "
    "what the business offers, by the name the brief gives it; then ask whether it is set up "
    "and whether they use it. One question; their answer chooses the way on."
)
#: What the step writer is told of the check step, so its first turn says the reason too: on
#: 28 Nov 2026 the step only asked "have you installed it?", and the person never heard why
#: they were called.
CHECK_TURN_NOTE: Final = (
    "Every language's first turn says that this call is to check whether they have started "
    "using it, then asks."
)
CHECK_OUTCOME: Final = "They have said whether it is set up and whether they use it."
ALREADY_USING_WAY: Final = "They already use it"
GOING_INTENT: Final = (
    "They already use it: ask how it is going, and help with the one trouble they name, from "
    "the facts, one action a turn. Set-up is skipped."
)
WHY_INTENT: Final = (
    "Ask gently, without blame, one open question about what got in the way of starting "
    '(never "why haven\'t you"), and wait for their answer. '
    "Then say, in one sentence, the one benefit of using it that the call's task or the "
    "owner's facts state and that answers that reason; where they state none, say none."
)
#: The WHY step's text when the owner listed why people do not start: each reason with the
#: one answer it gets, written only from the owner's words.
WHY_REASONS_INTENT: Final = (
    "Ask gently, without blame, one open question about what got in the way of starting "
    '(never "why haven\'t you"), and wait for their answer. '
    "The owner's reasons and the answer each gets:"
)
WHY_REASONS_CLOSE: Final = (
    "Any other reason: one benefit the call's task or the facts state, or nothing. Never an "
    "answer or benefit the owner's words do not give."
)
WHY_OUTCOME: Final = (
    "They have said what kept them from starting and heard the one benefit that answers it."
)
SET_UP_UNUSED_WAY: Final = "It is set up already, but they have not used it yet"

#: The typed detail of why a person has not started: choices any business's callers give, and
#: their own words where none fits (`call_extractions.unlisted`, which a choice field keeps
#: instead of the nearest wrong choice), so results can count the reasons.
ADOPTION_REASON_FIELD: Final = ExtractionField(
    key="why_not_using",
    label="Why not using yet",
    type="enum",
    enum_values=[
        "Did not know how to start",
        "No time yet",
        "Phone or internet trouble",
        "Does not see the use",
        "Worried about cost or data",
        "Uses something else",
        "Other",
    ],
    reason=(
        "What the person said has kept them from starting to use it; their own words when no "
        "choice fits."
    ),
)

#: The sentence that introduces the owner's list of why people do not start ("the reasons
#: farmers are not using it:", "why they have not started yet"). English: the main task is.
_REASONS_LEAD: Final = re.compile(
    r"\breasons?\b|\bwhy\b|\b(?:not|n't|never)\s+(?:\w+\s+){0,2}(?:us(?:e|ing)|start\w*)\b",
    re.IGNORECASE,
)
_SENTENCE_END: Final = re.compile(r"(?<=[.!?])\s+")
#: Where a numbered list starts, as `owner_plan.numbered_items` reads one.
_FIRST_ITEM: Final = re.compile(r"(?:^|(?<=\s))1[.)]\s+", re.MULTILINE)
#: How far before the list its lead may sit, in characters.
_LEAD_WINDOW: Final = 240
#: The longest choice of a typed detail (`agents/extraction_routes.MAX_ENUM_VALUE_LEN`).
REASON_CHOICE_MAX: Final = 80

#: Each kind of reason an owner may list, and the one answer it gets (founder, 28 Nov 2026).
#: Matched on the owner's own words for the reason; what the answer says comes from the
#: owner's facts and task, so no business's reasons are written here. First match wins: a
#: store reason often also says "cannot start".
_REASON_ANSWERS: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    (
        re.compile(
            r"\b(?:stores?|play\s*store|app\s*store)\b|\bcan(?:not|'t)\s+find\b|\bsearch",
            re.IGNORECASE,
        ),
        "say what the owner says about where it is found (not in a store where they say so), "
        "then go on to the set-up for their device",
    ),
    (
        re.compile(r"\bforg[eo]t\w*|\bremember", re.IGNORECASE),
        "remind them in one sentence what it does, from the facts",
    ),
    (
        re.compile(
            r"\b(?:understand|unclear|confus\w*)|\bnot\s+clear\b|\bwhat\s+(?:it|the\s+\w+)\s+does\b",
            re.IGNORECASE,
        ),
        "say in one line what it does, from the facts",
    ),
    (
        re.compile(
            r"\bstart\w*|\bbegin\w*|\bhow\s+to\b|\bset\s*up\b|\bdifficult|\bstuck", re.IGNORECASE
        ),
        "offer to do it together now, then go on to the set-up",
    ),
)
_REASON_OTHER: Final = "answer only from what the owner says about it"


def owner_reason_answers(text: str) -> tuple[tuple[str, str], ...]:
    """The reasons the owner writes inside their own "why" part of a laid-out request ("WHY
    NOT YET: ... forgot -> remind in one sentence what it does"), each with the answer they
    gave it, in order; () when no such part lists two. A catch-all ("other") is the close of
    the list, not a reason (`WHY_REASONS_CLOSE`)."""
    for section in owner_sections(text):
        if not _REASONS_LEAD.search(section.name):
            continue
        # A part whose cases only move the call on ("Already using it -> go to ...") is a
        # step's ways out, not reasons, though its heading may say "the reason for the call".
        cases = tuple(
            c
            for c in owner_cases(section.body)
            if not _CATCH_ALL.match(c[0]) and not routes_only(c[1])
        )
        if len(cases) >= 2:
            return cases
    return ()


#: The case an owner's list ends with for every other answer.
_CATCH_ALL: Final = re.compile(r"^\s*(?:any\s+)?(?:other|anything\s+else|else)\b", re.IGNORECASE)


def owner_reasons(text: str) -> tuple[str, ...]:
    """The reasons the owner lists for people not starting: those of their own "why" part
    (`owner_reason_answers`), else a numbered list just after a sentence about why
    (`_REASONS_LEAD`), each item's first sentence, in order; () when the text lists none. A
    numbered list with no such lead is the owner's steps (`owner_plan.numbered_items`), never
    reasons."""
    laid = owner_reason_answers(text)
    if laid:
        return tuple(reason for reason, _answer in laid)
    first = _FIRST_ITEM.search(text)
    if first is None:
        return ()
    lead = text[max(0, first.start() - _LEAD_WINDOW) : first.start()]
    if not _REASONS_LEAD.search(lead):
        return ()
    reasons = tuple(
        head
        for item in numbered_items(text[first.start() :])
        if (head := _SENTENCE_END.split(item.strip(), maxsplit=1)[0].strip(" ;,"))
    )
    return reasons if len(reasons) >= 2 else ()


def reason_answer(reason: str) -> str:
    """The one answer the owner's reason `reason` gets (`_REASON_ANSWERS`)."""
    return next((said for words, said in _REASON_ANSWERS if words.search(reason)), _REASON_OTHER)


#: Who the owner's reason is about, which a choice leaves out ("They forgot" is "Forgot").
_REASON_SUBJECT: Final = re.compile(
    r"^(?:they|he|she|i|we|the\s+(?:person|customer|caller|user)s?)\s+", re.IGNORECASE
)
#: "looked for it in the store and could not find it": the clause after the join says the
#: reason when it is the one with the "not" in it, or follows a "but".
_REASON_JOIN: Final = re.compile(r"\s+(and|but)\s+", re.IGNORECASE)
_NEGATION: Final = re.compile(r"\b(?:not|never|no)\b|n't\b|\bcannot\b", re.IGNORECASE)
_CONTRACTIONS: Final = (
    (re.compile(r"\bcould not\b", re.I), "couldn't"),
    (re.compile(r"\bdid not\b", re.I), "didn't"),
    (re.compile(r"\bdo not\b", re.I), "don't"),
    (re.compile(r"\bdoes not\b", re.I), "doesn't"),
    (re.compile(r"\bcannot\b", re.I), "can't"),
)
#: The most words a choice keeps: a label a results table shows, not the owner's sentence,
#: which the step carries with its answer (`why_intent`, `owner_reason_answers`).
REASON_CHOICE_WORDS: Final = 5
_CHOICE_TAIL: Final = re.compile(
    r"(?:\s+(?:the|a|an|to|of|in|on|for|or|and|what|how|which|where|why|about\s+it))+$",
    re.IGNORECASE,
)


def reason_choice(reason: str) -> str:
    """The owner's reason as a choice of the typed detail: a short label from its main
    clause, without its subject, aside or object ("They looked for it in the Play Store and
    could not find it" is "Couldn't find it"; "They forgot about it" is "Forgot"),
    capitalised, at most `REASON_CHOICE_WORDS` words. A whole sentence as a choice read as
    one on the 29 Nov 2026 results page."""
    main = re.split(r",|;|\s+because\b|\s+as\s+it\b", reason.strip(), maxsplit=1)[0]
    main = _REASON_SUBJECT.sub("", " ".join(main.rstrip(".").split()))
    parts = _REASON_JOIN.split(main)
    if len(parts) == 3:
        first, join, then = parts
        if join.casefold() == "but" or (_NEGATION.search(then) and not _NEGATION.search(first)):
            main = then
        else:
            main = first
    main = _REASON_SUBJECT.sub("", main)
    for written, said in _CONTRACTIONS:
        main = written.sub(said, main)
    words = main.split()
    short = " ".join(words[:REASON_CHOICE_WORDS])
    main = _CHOICE_TAIL.sub("", short).strip() or short
    if len(main) > REASON_CHOICE_MAX:
        main = main[:REASON_CHOICE_MAX].rsplit(" ", 1)[0]
    return main[:1].upper() + main[1:]


def why_intent(reasons: tuple[str, ...], answers: tuple[tuple[str, str], ...] = ()) -> str:
    """The WHY step's text: `WHY_INTENT`, or the owner's reasons, each with its answer: the
    one the owner wrote for it (`owner_reason_answers`), else the kind's (`reason_answer`)."""
    if not reasons:
        return WHY_INTENT
    given = {reason.casefold(): answer for reason, answer in answers}
    listed = " ".join(
        f'"{reason.rstrip(".")}": {given.get(reason.casefold()) or reason_answer(reason)}.'
        for reason in reasons
    )
    return f"{WHY_REASONS_INTENT} {listed} {WHY_REASONS_CLOSE}"


def adoption_reason_field(text: str) -> ExtractionField:
    """`ADOPTION_REASON_FIELD`, its choices the owner's own reasons where `text` (the call's
    task) lists them (`owner_reasons`), and "Other" for the rest."""
    reasons = owner_reasons(text)
    if not reasons:
        return ADOPTION_REASON_FIELD
    choices = list(dict.fromkeys(c for r in reasons if (c := reason_choice(r))))
    return ADOPTION_REASON_FIELD.model_copy(update={"enum_values": [*choices, "Other"]})


#: A step that asks whether it is set up or used, which the check step already asks (Rytu
#: Khata, 28 Nov 2026: "Check Installation" as step 3 after "Where they are").
_STATUS_STEP: Final = re.compile(
    r"\b(?:check|confirm|verify|ask|see)\w*\b[^.]{0,40}\b(?:install\w*|using|uses?|set\s*up|"
    r"registered|status|started)\b",
    re.IGNORECASE,
)
#: What a set-up step does beyond asking.
_GUIDES: Final = re.compile(
    r"\b(?:guid|help|walk|show|tap|open|type|download|add|enter|log)\w*\b|\bstep\s+by\s+step\b",
    re.IGNORECASE,
)


def _asks_status_only(step: PlanStep) -> bool:
    return bool(_STATUS_STEP.search(f"{step.name} {step.intent}")) and not _GUIDES.search(
        step.intent
    )


def _without_status_steps(steps: list[PlanStep]) -> list[PlanStep]:
    """`steps` without a numbered step that only asks again whether it is set up or used, nor
    its side steps; every way to it goes on to the numbered step after it. The close stays."""
    numbered = [s for s in steps if not s.side]
    onward_of = {
        step.key: numbered[at + 1].key
        for at, step in enumerate(numbered[:-1])
        if _asks_status_only(step)
    }
    if not onward_of:
        return steps
    gone_numbers = {s.number for s in numbered if s.key in onward_of}

    def onward(key: str) -> str:
        while key in onward_of:
            key = onward_of[key]
        return key

    return [
        replace(
            s,
            ways_out=tuple(replace(w, to=onward(w.to)) for w in s.ways_out),
            otherwise=onward(s.otherwise) if s.otherwise else "",
        )
        for s in steps
        if s.key not in onward_of and not (s.side and s.number in gone_numbers)
    ]


#: An outline's first step that pitches or checks interest, which the adoption steps replace
#: (28 Nov 2026 first run: "Check interest: explain the app ... ask if they want to proceed").
_PITCH_STEP: Final = re.compile(
    r"\b(?:check|confirm|gauge|ask about)\s+(?:their\s+)?interest\b|\bexplain\w*\s+(?:the\s+)?"
    r"(?:benefits?|app|service|what)\b|\bwhy we called\b|\bintroduc\w+\b",
    re.IGNORECASE,
)
#: A step that sets something up rather than uses it.
_SET_UP: Final = re.compile(
    r"\b(?:install|download|activat\w*|home\s*screen|log\s*(?:s\s+)?in|sign\s*(?:s\s+)?(?:in|up)|register|"
    r"create\s+(?:an?\s+|their\s+)?account|set\s*(?:it\s+)?up|verify|otp|open\s+(?:the\s+)?"
    r"(?:website|link|site|portal|app)|select\s+(?:the\s+|their\s+)?language)\b",
    re.IGNORECASE,
)


def adoption_call(text: str) -> bool:
    """Whether what the call is for (`text`) is getting people to start or keep using
    something (`_ADOPTION`)."""
    return bool(_ADOPTION.search(text))


def _required(way: WayOut) -> bool:
    return way.when in (BUSY_WAY_OUT, NOT_FOR_THEM_WAY_OUT)


def adoption_framed(
    plan: ScriptPlan,
    *,
    reason_label: str | None = None,
    reasons: tuple[str, ...] = (),
    answers: tuple[tuple[str, str], ...] = (),
    owners_parts: bool = False,
) -> ScriptPlan:
    """`plan` with the adoption steps laid before its own (see the module). The plan's own
    steps keep their order and words, renumbered after the two new numbered steps; a first
    step that only pitches or checks interest is dropped, since the new steps do its job. The
    first step's "busy" and "not for me" ways out move to the new first step
    (`script_plan.with_required_ways` adds them there). `reason_label`: the job's own name for
    `ADOPTION_REASON_FIELD` where it notes it, which the "why" step collects; `reasons`: the
    owner's own reasons for not starting (`owner_reasons`), each given its answer there. A
    later step that only asks again whether it is set up or used is dropped, since the first
    step asks it. A plan that already starts with the shape, or has no room for it, is
    returned as it is. A plan that already holds steps of its own for the shape (an outline
    that followed an owner's laid-out request) is shaped in place (`adoption_in_place`), and
    so is one whose steps follow the owner's parts (`owners_parts`) and include a step named
    for why: the owner's "Why they haven't started" keeps no key of the shape, and new steps
    laid before it asked why twice."""
    if not plan.steps or plan.steps[0].key == CHECK_KEY:
        return plan
    owners_why = owners_parts and any(_WHY_STEP.search(s.name) for s in plan.steps if not s.side)
    if {s.key for s in plan.steps} & ADOPTION_KEYS or owners_why:
        return adoption_in_place(plan, reason_label=reason_label, reasons=reasons, answers=answers)
    own = list(plan.steps)
    numbered = [s for s in own if not s.side]
    if len(numbered) > 1 and _PITCH_STEP.search(f"{own[0].name} {own[0].intent}"):
        dropped = own[0]
        own = [s for s in own[1:] if not (s.side and s.number == dropped.number)]
    own = _without_status_steps(own)
    if not own or len(own) + 3 > MAX_SCRIPT_STAGES:
        return plan
    column = {n: at for at, n in enumerate(dict.fromkeys(s.number for s in own), 3)}
    own = [
        replace(
            s,
            number=column[s.number],
            ways_out=tuple(w for w in s.ways_out if not _required(w)) if i == 0 else s.ways_out,
        )
        for i, s in enumerate(own)
    ]
    own_numbered = [s for s in own if not s.side]
    close = own_numbered[-1]
    first_use = next(
        (s for s in own_numbered if s is not close and not _SET_UP.search(f"{s.name} {s.intent}")),
        None,
    )
    sets_up = first_use is not None and any(
        _SET_UP.search(f"{s.name} {s.intent}") for s in own_numbered if s.number < first_use.number
    )
    why_ways = (WayOut(SET_UP_UNUSED_WAY, first_use.key),) if first_use and sets_up else ()
    framed = (
        PlanStep(
            key=CHECK_KEY,
            name="Where they are",
            intent=CHECK_INTENT,
            number=1,
            outcome=CHECK_OUTCOME,
            ways_out=(WayOut(ALREADY_USING_WAY, GOING_KEY),),
        ),
        PlanStep(
            key=GOING_KEY,
            name="How it is going",
            intent=GOING_INTENT,
            number=1,
            side=True,
            otherwise=close.key,
        ),
        PlanStep(
            key=WHY_KEY,
            name="Why not yet",
            intent=why_intent(reasons, answers),
            number=2,
            outcome=WHY_OUTCOME,
            ways_out=why_ways,
            collect=(reason_label,) if reason_label else (),
        ),
    )
    return replace(plan, steps=(*framed, *own))


#: What a check-in call's own first status step is given before its words when it does not
#: already say something first (`adoption_in_place`).
REASON_FIRST: Final = (
    "First say warmly, in one sentence, that this call is to check whether they have started "
    "using "
    "it; then"
)
_HOW_IT_GOES: Final = re.compile(
    r"\bhow\s+(?:it\s+is|it's|is\s+it)\s+going\b|\balready\s+(?:us\w+|added|set\s*up)\b",
    re.IGNORECASE,
)
_USING_WAY: Final = re.compile(r"\b(?:already\s+)?(?:using|uses|use)\s+it\b|\bthey\s+use\b", re.I)
_NOT_WAY: Final = re.compile(r"\bnot\b|\bn't\b|\bnever\b", re.IGNORECASE)
_WHY_STEP: Final = re.compile(r"\bwhy\b|\breasons?\b", re.IGNORECASE)


def _numbers_compacted(steps: list[PlanStep]) -> list[PlanStep]:
    column = {n: at for at, n in enumerate(dict.fromkeys(s.number for s in steps), 1)}
    return [replace(s, number=column[s.number]) for s in steps]


def adoption_in_place(
    plan: ScriptPlan,
    *,
    reason_label: str | None = None,
    reasons: tuple[str, ...] = (),
    answers: tuple[tuple[str, str], ...] = (),
) -> ScriptPlan:
    """A check-in plan that already has its own status, "how it is going" and "why not yet"
    steps (an outline that followed the owner's layout) given the shape's three rules in
    place of new steps, which would only duplicate them:

    * its first step, when it asks whether they use it, says the reason for the call first
      (`REASON_FIRST`; the step writer is told the same of its turns, `step_writer`);
    * the "how it is going" step those already using it reach sits right after that first
      step as its side step and goes on to the close, rather than after the set-up, where it
      asked a person who had just installed how they liked it (`script_lint.order_problems`;
      Rytu Khata, 28 Nov 2026: step 9 of 9);
    * the "why not yet" step carries the owner's reasons, each with the answer they gave it,
      and collects the reason detail where the job notes it.

    The owner's own steps (`plan.source == "owner"`) keep their words and order: only the
    reason detail is added to what their why step collects."""
    steps = list(plan.steps)
    numbered = [s for s in steps if not s.side]
    if len(numbered) < 2:
        return plan
    owners = plan.source == "owner"
    first, close = numbered[0], numbered[-1]
    asks_status = bool(
        _STATUS_STEP.search(f"{first.name} {first.intent}") or _ASKS_WHETHER.search(first.intent)
    )
    if asks_status and not owners and not says_first(first.intent):
        lead = first.intent[:1].lower() + first.intent[1:]
        first = replace(first, intent=f"{REASON_FIRST} {lead}")
        steps[steps.index(numbered[0])] = first
    going = next(
        (
            s
            for s in steps
            if s is not first
            and (
                s.key == GOING_KEY
                or _HOW_IT_GOES.search(s.name)
                or any(
                    w.to == s.key and _USING_WAY.search(w.when) and not _NOT_WAY.search(w.when)
                    for w in first.ways_out
                )
            )
        ),
        None,
    )
    if going is not None and going.key != close.key and not owners:
        steps.remove(going)
        home = max(i for i, s in enumerate(steps) if s.number == first.number)
        side = replace(
            going, number=first.number, side=True, otherwise=going.otherwise or close.key
        )
        steps.insert(home + 1, side)
        if not any(w.to == going.key for w in first.ways_out) and (
            len(first.ways_out) < MAX_STAGE_BRANCHES
        ):
            first = replace(first, ways_out=(*first.ways_out, WayOut(ALREADY_USING_WAY, going.key)))
            steps[steps.index(next(s for s in steps if s.key == first.key))] = first
        steps = _numbers_compacted(steps)
    why = next((s for s in steps if s.key == WHY_KEY or _WHY_STEP.search(s.name)), None)
    if why is not None:
        changed = why
        if reasons and not owners:
            changed = replace(changed, intent=why_intent(reasons, answers))
        if reason_label and reason_label not in changed.collect:
            changed = replace(changed, collect=(*changed.collect, reason_label))
        steps[steps.index(why)] = changed
    return replace(plan, steps=tuple(steps))


_DETAIL_STOP: Final = frozenset(
    {"which", "what", "when", "where", "why", "how", "they", "their", "them", "the", "got",
     "yet", "not", "using", "used", "any", "far", "with", "from", "this", "that"}
)  # fmt: skip
_ASKING: Final = re.compile(r"\b(?:ask|which|whether)\b", re.IGNORECASE)


def _detail_words(label: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{3,}", label.casefold()) if w not in _DETAIL_STOP} | {
        w.rstrip("s") for w in re.findall(r"[a-z]{4,}", label.casefold()) if w not in _DETAIL_STOP
    }


def with_noted_details(plan: ScriptPlan, labels: tuple[str, ...]) -> ScriptPlan:
    """`plan` with each detail the job notes (`labels`, the accepted lead details) that no
    step collects given to the numbered or side step that asks about it: the one whose name and
    text share the most words with the label, an asking step first. A detail no step speaks
    to is left to the call's own notes (`unasked_detail` warns of it). The closing step never
    takes one."""
    collected = {c.casefold() for s in plan.steps for c in s.collect}
    close = plan.close
    steps = list(plan.steps)
    for label in labels:
        if label.casefold() in collected:
            continue
        wanted = _detail_words(label)
        if not wanted:
            continue
        best: tuple[int, int] = (0, -1)
        for at, step in enumerate(steps):
            if close is not None and step.key == close.key:
                continue
            said = f"{step.name} {step.intent}".casefold()
            shared = sum(1 for w in wanted if re.search(rf"\b{re.escape(w)}", said))
            named = sum(1 for w in wanted if re.search(rf"\b{re.escape(w)}", step.name.casefold()))
            score = named * 3 + shared * 2 + (1 if shared and _ASKING.search(step.intent) else 0)
            if shared and score > best[0]:
                best = (score, at)
        if best[1] < 0:
            continue
        step = steps[best[1]]
        steps[best[1]] = replace(step, collect=(*step.collect, label))
        collected.add(label.casefold())
    return replace(plan, steps=tuple(steps))


def _step_named(plan: ScriptPlan, name: str, besides: str) -> PlanStep | None:
    """The plan's step the owner's part name `name` means: the one whose name says the most
    of it, at least half its words; never `besides` (the step the way leaves)."""
    wanted = {w for w in re.findall(r"[a-z0-9]+", name.casefold()) if len(w) > 2}
    wanted -= {"the", "and", "for", "its", "their", "them", "this", "that", "with"}
    if not wanted:
        return None
    best: tuple[float, PlanStep | None] = (0.0, None)
    for step in plan.steps:
        if step.key == besides:
            continue
        said = set(re.findall(r"[a-z0-9]+", step.name.casefold()))
        score = len(wanted & said) / len(wanted)
        if step.name.casefold() == name.casefold():
            score = 2.0
        if score >= 0.5 and score > best[0]:
            best = (score, step)
    return best[1]


def route_step(plan: ScriptPlan, name: str, besides: str) -> PlanStep | None:
    """The plan's step an owner's route to `name` goes to (`_step_named`); a route to a
    "STEP n" part with no title of its own goes to the plan's numbered step `n`, which is the
    step `part_for` gives that part."""
    number = bare_step_number(name)
    if number is None:
        return _step_named(plan, name, besides)
    return next(
        (s for s in plan.steps if not s.side and s.number == number and s.key != besides), None
    )


def with_owner_routes(plan: ScriptPlan, owner_text: str) -> ScriptPlan:
    """`plan` with each way on the owner's laid-out request writes from one part to another
    by name (`owner_plan_text.owner_routes`: "Then ask whether the icon is already on their
    home screen. Yes -> go to "First entry"; No, or not sure -> go to "Add it to the phone"")
    on the step that part is about, to the step that part names, where the step has no way
    to it yet and room for one. The 29 Nov 2026 call never asked about the icon: the outline
    kept the owner's first two ways and dropped these. The owner's own steps are theirs."""
    sections = owner_sections(owner_text)
    if not sections or plan.source == "owner":
        return plan
    close = plan.close
    steps = list(plan.steps)
    for at, step in enumerate(steps):
        if step.side or (close is not None and step.key == close.key):
            continue
        part = part_for(sections, step.name, step.intent, number=step.number)
        ways = list(step.ways_out)
        for when, name in owner_routes(part, sections):
            target = route_step(plan, name, step.key)
            if target is None or any(w.to == target.key for w in ways):
                continue
            if len(ways) >= MAX_STAGE_BRANCHES:
                break
            ways.append(WayOut(when[:300], target.key))
        if len(ways) != len(step.ways_out):
            steps[at] = replace(step, ways_out=tuple(ways))
    return replace(plan, steps=tuple(steps))


def _article(label: str) -> str:
    return "an" if label[:1].casefold() in "aeiou" else "a"


def device_split(
    plan: ScriptPlan, text: str, owner_text: str = "", *, room: int = MAX_SCRIPT_STAGES
) -> ScriptPlan:
    """`plan` with each step that acts on the person's device given one side step per device,
    for each device `text` (the call's task, the owner's request and facts) names, when it
    names two or more (see the module). The step itself asks which they use and goes by the
    answer; each side step carries the step's own task for that device alone, to its end: the
    owner's own path for that device where `owner_text` (their request and task) writes one
    (`owner_plan_text.device_ways`), else the platform's way from the device file. Before the
    split, a later step doing the same device task as an earlier one is merged into it
    (`_without_twin_device_steps`). A step that only asks (whether they use it, why not) is
    never split: the split belongs to the step that has them act (28 Nov 2026: the usage
    check was split into "Check usage on Android" before the reason was asked). The owner's
    own steps and the adoption steps are left as they are, and a split that would not fit the
    step or branch limits (`room`: the steps the script holds) is not made."""
    devices = named_platforms(text)
    if len(devices) < 2:
        return plan
    steps = _without_twin_device_steps(list(plan.steps), owner=plan.source == "owner")
    sections = owner_sections(owner_text)
    out: list[PlanStep] = []
    added = 0
    taken = {s.key for s in steps}
    numbered = [s for s in steps if not s.side]
    # Where the owner lays one path per device in a part of their request, those parts are
    # the steps that differ by device, and no other: on 29 Nov 2026 the owner's "Add it to the
    # phone" stayed one step for both phones (its outline text named no install) while "Sign
    # in", which the owner wrote once for both, was split.
    laid_paths = any(len(device_ways(s.body)) > 1 for s in sections)

    def part(step: PlanStep) -> str:
        return part_for(sections, step.name, step.intent, number=step.number)

    labels = " or ".join(f"{_article(d.label)} {d.label}" for d in devices)
    # The device is asked once (the one-device rule): once a step asks it, a later step that
    # differs by device goes by that answer, and a step the owner did not lay out per device
    # is the same on every device after it (signing in from the icon the install put on the
    # home screen). Splitting each such step asked again and laid the install's path into the
    # sign-in (29 Nov 2026).
    known = False
    for step in steps:
        if _chooses_device(step):
            if known:
                step = replace(step, intent=_went_by(step.name))
            known = True
            out.append(step)
            continue
        own_paths = laid_paths and len(device_ways(part(step))) > 1
        if (
            step.side
            # The owner's own steps only: every step read from a task list or an outline is
            # marked `owners` too (`script_plan._owners_step`), and skipping on that alone
            # left every Pip-planned set-up step one path for both phones (28 Nov 2026).
            or (step.owners and plan.source == "owner")
            or step.key in ADOPTION_KEYS
            or not (own_paths if laid_paths else acts_on_device(step))
            or (known and not own_paths)
            or len(step.ways_out) + len(devices) > MAX_STAGE_BRANCHES
            or len(steps) + added + len(devices) > room
        ):
            out.append(step)
            continue
        if own_paths:
            ways = device_ways(part(step))
        elif sections:
            found = section_for(sections, step.name, step.intent)
            ways = device_ways(found.body if found is not None else owner_text)
        else:
            # The owner's paths written anywhere in their words are the set-up's: given to a
            # step that sets nothing up, they made it repeat the install.
            ways = device_ways(owner_text) if _sets_up(step) else {}
        after = next((s for s in numbered if s.number > step.number), None)
        sides = [
            _device_step(step, device, taken, after, ways.get(device.id, "")) for device in devices
        ]
        asked = replace(
            step,
            intent=(
                _went_by(step.name)
                if known
                else f"Ask whether they have {labels}; the way to {step.name.casefold()} "
                "differs by device, and their answer chooses it."
            ),
            ways_out=(
                *(
                    WayOut(f"They have {_article(d.label)} {d.label}", side.key)
                    for d, side in zip(devices, sides, strict=True)
                ),
                *step.ways_out,
            ),
        )
        out += [asked, *sides]
        added += len(sides)
        known = True
    return replace(plan, steps=tuple(out))


def _went_by(name: str) -> str:
    """The intent of a later step that differs by device: it goes by the device the person
    named when the call asked, rather than asking again."""
    return (
        f"Go by the device they named earlier, without asking again; the way to "
        f"{name.casefold()} differs by device, and that answer chooses it."
    )


def _chooses_device(step: PlanStep) -> bool:
    """Whether `step`'s ways out choose between devices ("They have an Android phone")."""
    named = [named_platforms(w.when) for w in step.ways_out]
    return len({found[0].id for found in named if len(found) == 1}) > 1


def _sets_up(step: PlanStep) -> bool:
    """Whether `step`, by its name, puts the thing on the device (installs or adds it)."""
    return bool(_SET_UP_NAME.search(step.name) or task_in(step.name))


#: What is left of a one-device step's name once its device is taken off ("Install on").
_DANGLING: Final = LivePattern(lambda: say("owner_plan_shapes._DANGLING"), re.I)


def _without_device(name: str) -> str:
    for platform in named_platforms(name):
        name = platform.words.sub("", name)
    name = _DANGLING.sub("", " ".join(name.replace("()", "").split())).strip(" -:,")
    return name[:1].upper() + name[1:]


def device_grouped(plan: ScriptPlan) -> ScriptPlan:
    """`plan` with neighbouring numbered steps that are each one device's path ("Install on
    Android", then "Install on iPhone") made the scenarios of one step that asks which device
    they have and goes by the answer. As numbered steps every caller walked both, and no step
    asked the device before them (29 Nov 2026). The owner's own steps keep their order."""
    if plan.source == "owner":
        return plan
    numbered = [s for s in plan.steps if not s.side]
    runs: list[list[PlanStep]] = []
    for step in numbered:
        found = named_platforms(step.name)
        if len(found) != 1:
            runs.append([])
            continue
        run = runs[-1] if runs else []
        if run and found[0].id not in {named_platforms(s.name)[0].id for s in run}:
            run.append(step)
        else:
            runs.append([step])
    runs = [run for run in runs if len(run) > 1]
    if not runs:
        return plan
    steps = list(plan.steps)
    taken = {s.key for s in steps}
    for run in runs:
        if len(steps) >= MAX_SCRIPT_STAGES or len(run) > MAX_STAGE_BRANCHES:
            break
        first, gone = run[0], {s.number for s in run[1:]}
        after = next((s for s in numbered if s.number > run[-1].number), None)
        base = _without_device(first.name) or "Their phone"
        stem = re.sub(r"[^a-z0-9]+", "-", base.casefold()).strip("-")[:30] or "device"
        key, n = stem, 2
        while key in taken:
            key = f"{stem[:27]}-{n}"
            n += 1
        taken.add(key)
        devices = [named_platforms(s.name)[0] for s in run]
        labels = " or ".join(f"{_article(d.label)} {d.label}" for d in devices)
        asking = PlanStep(
            key=key,
            name=base,
            intent=(
                f"Ask whether they have {labels}; the way to {base.casefold()} differs by "
                "device, and their answer chooses it."
            ),
            number=first.number,
            outcome=next((s.outcome for s in run if s.outcome), ""),
            ways_out=tuple(
                WayOut(f"They have {_article(d.label)} {d.label}", s.key)
                for d, s in zip(devices, run, strict=True)
            ),
        )
        regrouped: list[PlanStep] = []
        for step in steps:
            if step.key == first.key:
                regrouped.append(asking)
            if step in run or (step.side and step.number in gone):
                step = replace(
                    step,
                    number=first.number,
                    side=True,
                    otherwise=step.otherwise or (after.key if after is not None else ""),
                )
            regrouped.append(step)
        steps = regrouped
    return replace(plan, steps=tuple(_numbers_compacted(steps)))


#: A step that asks which device the person has: an asking word and a device word, both the
#: founder's (`call_words.json`), or two platforms named.
_DEVICE_ASKING: Final = LivePattern(lambda: say("script_shape._ASKS_DEVICE"), re.I)
_DEVICE_ASK: Final = LivePattern(lambda: say("owner_plan_shapes._DEVICE_ASK"), re.I)


def asks_the_device(step: PlanStep) -> bool:
    """Whether `step` asks which device the person has ("Ask device type") and does not yet
    choose between devices by its ways out: a step of one device's path never does."""
    text = f"{step.name} {step.intent}"
    if step.side or len(named_platforms(step.name)) == 1 or _chooses_device(step):
        return False
    return bool(_DEVICE_ASKING.search(text)) and (
        bool(_DEVICE_ASK.search(text)) or len(named_platforms(text)) > 1
    )


def _device_run(plan: ScriptPlan, asking: PlanStep) -> list[PlanStep]:
    """The one-device steps that follow `asking`, each a different device: the numbered steps
    right after it ("Android install guide", "iPhone install guide"), and a one-device side
    step of one of them, reached by a way out such as "They say iPhone"."""
    numbered = [s for s in plan.steps if not s.side]
    run: list[PlanStep] = []
    for step in numbered[numbered.index(asking) + 1 :]:
        found = named_platforms(step.name)
        if len(found) != 1 or found[0].id in {named_platforms(s.name)[0].id for s in run}:
            break
        run.append(step)
    numbers = {s.number for s in run}
    for step in plan.steps:
        found = named_platforms(step.name)
        if (
            step.side
            and step.number in numbers
            and len(found) == 1
            and found[0].id not in {named_platforms(s.name)[0].id for s in run}
        ):
            run.append(step)
    return run if len(run) > 1 else []


def device_scenarios(plan: ScriptPlan) -> ScriptPlan:
    """`plan` with each step that asks the device (`asks_the_device`) given the one-device steps
    after it (`_device_run`) as its scenarios: a way out per device to that device's step, which
    becomes a side step of the asking step and goes on to the step after them. A way out from
    one device's step to another's ("They say iPhone") is dropped, since the asking step has
    already chosen. On 30 Nov 2026 "Ask device type" only had busy and not-interested ways, so
    every caller went through the Android steps and reached the iPhone ones only from inside
    them. Unlike `device_grouped`, the owner's own steps are regrouped too: their names, words
    and order stay, and a device's steps walked by everyone is never what they asked for."""
    for asking in [s for s in plan.steps if asks_the_device(s)]:
        current = plan.step(asking.key)
        run = _device_run(plan, current) if current is not None else []
        if current is None or not run:
            continue
        keys = {s.key for s in run}
        devices = [named_platforms(s.name)[0] for s in run]
        own_ways = tuple(w for w in current.ways_out if w.to not in keys)
        if len(run) + len(own_ways) > MAX_STAGE_BRANCHES:
            continue
        gone = {s.number for s in run if not s.side}
        numbered = [s for s in plan.steps if not s.side]
        after = next((s for s in numbered if s.number > max(gone)), None)
        asked = replace(
            current,
            outcome=next((s.outcome for s in run if s.outcome), current.outcome),
            ways_out=(
                *(
                    WayOut(f"They have {_article(d.label)} {d.label}", s.key)
                    for d, s in zip(devices, run, strict=True)
                ),
                *own_ways,
            ),
        )
        steps: list[PlanStep] = []
        for step in plan.steps:
            if step.key == current.key:
                steps.append(asked)
            elif step.key in keys:
                steps.append(
                    replace(
                        step,
                        number=current.number,
                        side=True,
                        ways_out=tuple(w for w in step.ways_out if w.to not in keys),
                        otherwise=(
                            step.otherwise
                            if step.otherwise and step.otherwise not in keys
                            else (after.key if after is not None else "")
                        ),
                    )
                )
            elif step.side and step.number in gone:
                steps.append(replace(step, number=current.number))
            else:
                steps.append(step)
        plan = replace(plan, steps=tuple(_numbers_compacted(steps)))
    return plan


#: What a step id may not hold (`call_script.SECTION_ID_PATTERN`).
_KEY_CHARS: Final = re.compile(r"[^a-z0-9]+")


def join_name(first: str, second: str) -> str:
    """The name of one step that does two of the owner's parts, which `part_for` reads back
    as both parts."""
    return f"{first}{PART_JOIN}{second}"


def _joined(plan: ScriptPlan, first: PlanStep, second: PlanStep) -> ScriptPlan:
    """`plan` with the neighbouring steps `first` and `second` as one step doing both in
    order; every way to either goes to it."""
    name = join_name(first.name, second.name)
    taken = {s.key for s in plan.steps} - {first.key, second.key}
    base = _KEY_CHARS.sub("-", name.casefold()).strip("-")[:32]
    key, n = base, 2
    while key in taken:
        key = f"{base[:29]}-{n}"
        n += 1
    gone = {first.key, second.key}
    ways = [w for w in (*first.ways_out, *second.ways_out) if w.to not in gone]
    intent = f"{first.intent.rstrip(' .')}; then {second.intent[:1].lower()}{second.intent[1:]}"
    one = replace(
        second,
        key=key,
        name=name,
        intent=intent,
        number=first.number,
        ways_out=tuple(dict.fromkeys(ways)),
        collect=tuple(dict.fromkeys((*first.collect, *second.collect))),
        owners=first.owners and second.owners,
    )

    def moved(step: PlanStep) -> PlanStep:
        return replace(
            step,
            number=step.number - 1 if step.number > second.number else step.number,
            ways_out=tuple(replace(w, to=key if w.to in gone else w.to) for w in step.ways_out),
            otherwise=key if step.otherwise in gone else step.otherwise,
        )

    steps: list[PlanStep] = []
    for step in plan.steps:
        if step.key == first.key:
            steps.append(one)
        elif step.key != second.key:
            steps.append(moved(step))
    return replace(plan, steps=tuple(steps))


def _lightest_join(
    plan: ScriptPlan, sections: tuple[OwnerSection, ...], split: frozenset[str]
) -> ScriptPlan | None:
    """`plan` with the two neighbouring steps joined whose owner's parts have the fewest
    actions between them, or None when no two may be joined. Only two steps that each do one
    whole part of the owner's request are joined, so the joined step still gets every action
    of both; never the first or the last step, an adoption step, a step the phone split gives
    its own paths, or a step that a way from another step goes to, since that way would land
    on the first part's actions. A part that only opens and sends the call on has no actions,
    so it is joined first and nothing the person does shares a turn."""
    numbered = [s for s in plan.steps if not s.side]
    best: tuple[int, int, PlanStep, PlanStep] | None = None
    for first, second in pairwise(numbered[1:-1]):
        if {first.key, second.key} & (ADOPTION_KEYS | split) or any(
            s.side and s.number in (first.number, second.number) for s in plan.steps
        ):
            continue
        parts = [whole_part(sections, s.name) for s in (first, second)]
        # A joined name past the title limit is cut on the stage, and read back cut it names
        # one part only, so a later rewrite of the step would lay only the first part.
        if not all(parts) or len(join_name(first.name, second.name)) > STAGE_TITLE_MAX:
            continue
        if any(w.to == second.key for s in plan.steps if s.key != first.key for w in s.ways_out):
            continue
        counts = [len(owner_steps(p).actions) for p in parts]
        ways = {w for w in (*first.ways_out, *second.ways_out) if w.to != second.key}
        if sum(counts) > MAX_PROCEDURE_STEPS or len(ways) > MAX_STAGE_BRANCHES:
            continue
        if best is None or (sum(counts), counts[0]) < best[:2]:
            best = (sum(counts), counts[0], first, second)
    return None if best is None else _joined(plan, best[2], best[3])


def fitted_split(plan: ScriptPlan, text: str, owner_text: str = "") -> ScriptPlan:
    """`device_split`, made room for: where the owner's parts and the phone paths together
    pass the step limit, two neighbouring parts are joined first (`_lightest_join`) until the
    split fits. Without it an outline that kept every part left no room, and the step the
    owner wrote per phone stayed one step with no actions for either (29 Nov 2026)."""
    sections = owner_sections(owner_text)
    for _ in range(MAX_SCRIPT_STAGES):
        whole = device_split(plan, text, owner_text, room=sys.maxsize)
        if len(whole.steps) <= MAX_SCRIPT_STAGES or not sections:
            break
        joined = _lightest_join(plan, sections, _split_keys(plan, whole))
        if joined is None:
            break
        plan = joined
    return device_split(plan, text, owner_text)


def _split_keys(plan: ScriptPlan, whole: ScriptPlan) -> frozenset[str]:
    """The steps of `plan` that the split `whole` gave a path per device."""
    sides = {s.key for s in whole.steps} - {s.key for s in plan.steps}
    return frozenset(
        s.key for s in whole.steps if s.key not in sides and any(w.to in sides for w in s.ways_out)
    )


#: A step that only asks: whether they have it or use it, why not, which they have.
_ASKS_WHETHER: Final = re.compile(
    r"\b(?:ask|check|see|find\s+out|confirm|learn)\w*\b[^.]{0,60}\b(?:whether|if|why)\b",
    re.IGNORECASE,
)
#: What a step that has them act says beyond asking.
_HAS_THEM_ACT: Final = re.compile(
    r"\b(?:guide|walk|show|help)\s+(?:them|the\s+person|him|her)\b|\bstep\s+by\s+step\b|"
    r"\b(?:tap|type|press|enter|install|download|open)\b(?!\w)|\bgive\s+(?:only\s+)?"
    r"(?:that|their|the)\s+(?:phone|device)(?:'s)?\s+steps\b",
    re.IGNORECASE,
)


def acts_on_device(step: PlanStep) -> bool:
    """Whether `step` has the person do something on their own device (`depends_on_device`)
    rather than only asking about it, and is not already one device's path."""
    said = f"{step.name} {step.intent}"
    if not depends_on_device(said) or named_platforms(step.name):
        return False
    if _WHY_STEP.search(step.name):
        return False
    return not (_ASKS_WHETHER.search(step.intent) and not _HAS_THEM_ACT.search(step.intent))


#: A step name that sets the thing up on the device, the kind a merge may fold.
_SET_UP_NAME: Final = re.compile(
    r"\b(?:install\w*|add\w*|download\w*|home\s*screen|set\s*up|setup|phone|device)\b",
    re.IGNORECASE,
)


def _without_twin_device_steps(steps: list[PlanStep], *, owner: bool) -> list[PlanStep]:
    """`steps` without a numbered step doing the same device task (`device_paths.task_in`)
    as an earlier one, when both are named for setting it up (`_SET_UP_NAME`): the outline of
    28 Nov 2026 kept a generic "Guided Install" with one browser path for both phones beside
    the "Add it to the phone" step the owner laid out per device. Ways to a merged step go to
    the step that holds the task. The owner's own steps are theirs and never merged."""
    if owner:
        return steps
    first_of: dict[str, str] = {}
    merged: dict[str, str] = {}
    for step in steps:
        if step.side or not _SET_UP_NAME.search(step.name):
            continue
        task = task_in(f"{step.name} {step.intent}")
        if task is None or not acts_on_device(step):
            continue
        if task.id in first_of:
            merged[step.key] = first_of[task.id]
        else:
            first_of[task.id] = step.key
    if not merged:
        return steps
    gone = {s.number for s in steps if s.key in merged and not s.side}
    kept = [
        replace(
            s,
            ways_out=tuple(replace(w, to=merged.get(w.to, w.to)) for w in s.ways_out),
            otherwise=merged.get(s.otherwise, s.otherwise),
        )
        for s in steps
        if s.key not in merged and not (s.side and s.number in gone)
    ]
    return _numbers_compacted(kept)


def _device_step(
    step: PlanStep, device: Platform, taken: set[str], after: PlanStep | None, owners_way: str
) -> PlanStep:
    key = f"{step.key[: 39 - len(device.id)]}-{device.id}"
    n = 2
    while key in taken:
        key = f"{step.key[: 36 - len(device.id)]}-{device.id}-{n}"
        n += 1
    taken.add(key)
    if owners_way:
        known = (
            f" The owner's way on the {device.label}, every action in order to its end, one "
            f"a turn: {owners_way}."
        )
    else:
        way = way_for(f"{step.name} {step.intent}", device.id)
        known = (
            f" Where the facts do not say how: {way}; go on until its last action is done."
            if way
            else ""
        )
    # The device is kept whole and the step's own name cut instead: each side step's name is
    # how it is told apart from its twin and how it finds its device's path (`part_for`).
    suffix = f" on {device.label}"
    return PlanStep(
        key=key,
        name=f"{step.name[: STAGE_TITLE_MAX - len(suffix)].rstrip()}{suffix}",
        intent=(
            f"On their {device.label} only: {step.intent} Give only the {device.label} way, one "
            f"action a turn.{known}"
        ),
        number=step.number,
        side=True,
        ways_out=tuple(w for w in step.ways_out if w.to in SPECIAL_TARGETS),
        otherwise=after.key if after is not None else "",
    )


__all__ = [
    "ADOPTION_KEYS",
    "ADOPTION_REASON_FIELD",
    "ALREADY_USING_WAY",
    "CHECK_INTENT",
    "CHECK_KEY",
    "CHECK_TURN_NOTE",
    "GOING_INTENT",
    "GOING_KEY",
    "REASON_CHOICE_MAX",
    "REASON_FIRST",
    "SET_UP_UNUSED_WAY",
    "WHY_INTENT",
    "WHY_KEY",
    "WHY_REASONS_CLOSE",
    "WHY_REASONS_INTENT",
    "acts_on_device",
    "adoption_call",
    "adoption_framed",
    "adoption_in_place",
    "adoption_reason_field",
    "asks_the_device",
    "device_grouped",
    "device_scenarios",
    "device_split",
    "fitted_split",
    "join_name",
    "owner_reason_answers",
    "owner_reasons",
    "reason_answer",
    "reason_choice",
    "route_step",
    "why_intent",
    "with_noted_details",
    "with_owner_routes",
]
