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
  name (`calevate_shared.device_paths`).

Why structure by code rather than a rule in the outline's prompt: the outline already plans
the set-up steps well, and what it got wrong (a "check interest" first step that pitched the
app, one step for both phones) is structure, which code can lay exactly and the checks then
read like any other plan. The owner's own steps are never reshaped: their words and order are
theirs (`owner_plan.with_owner_plan`).
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Final

from calevate_shared.call_script import (
    MAX_SCRIPT_STAGES,
    MAX_STAGE_BRANCHES,
    SPECIAL_TARGETS,
    STAGE_TITLE_MAX,
)
from calevate_shared.device_paths import Platform, depends_on_device, named_platforms, way_for
from calevate_shared.extraction import ExtractionField

from apps.api.agents.owner_plan import numbered_items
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
    "First say, in one sentence, that this call is to check whether they have started using "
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
    "Ask one open question about what has kept them from starting, and wait for their answer. "
    "Then say, in one sentence, the one benefit of using it that the call's task or the "
    "owner's facts state and that answers that reason; where they state none, say none."
)
#: The WHY step's text when the owner listed why people do not start: each reason with the
#: one answer it gets, written only from the owner's words.
WHY_REASONS_INTENT: Final = (
    "Ask one open question about what has kept them from starting, and wait for their answer. "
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


def owner_reasons(text: str) -> tuple[str, ...]:
    """The reasons the owner lists for people not starting: a numbered list just after a
    sentence about why (`_REASONS_LEAD`), each item's first sentence, in order; () when the
    text lists none. A numbered list with no such lead is the owner's steps
    (`owner_plan.numbered_items`), never reasons."""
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


def reason_choice(reason: str) -> str:
    """The owner's reason as a choice of the typed detail: its main clause, capitalised, at
    most `REASON_CHOICE_MAX` characters cut at a word."""
    main = re.split(r",|;|\s+because\b|\s+as\s+it\b", reason.strip(), maxsplit=1)[0]
    main = " ".join(main.rstrip(".").split())
    if len(main) > REASON_CHOICE_MAX:
        main = main[:REASON_CHOICE_MAX].rsplit(" ", 1)[0]
    return main[:1].upper() + main[1:]


def why_intent(reasons: tuple[str, ...]) -> str:
    """The WHY step's text: `WHY_INTENT`, or the owner's reasons, each with its answer."""
    if not reasons:
        return WHY_INTENT
    listed = " ".join(f'"{reason.rstrip(".")}": {reason_answer(reason)}.' for reason in reasons)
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
    plan: ScriptPlan, *, reason_label: str | None = None, reasons: tuple[str, ...] = ()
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
    returned as it is."""
    if not plan.steps or plan.steps[0].key == CHECK_KEY:
        return plan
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
            intent=why_intent(reasons),
            number=2,
            outcome=WHY_OUTCOME,
            ways_out=why_ways,
            collect=(reason_label,) if reason_label else (),
        ),
    )
    taken = {s.key for s in own}
    if taken & ADOPTION_KEYS:
        return plan
    return replace(plan, steps=(*framed, *own))


def _article(label: str) -> str:
    return "an" if label[:1].casefold() in "aeiou" else "a"


def device_split(plan: ScriptPlan, text: str) -> ScriptPlan:
    """`plan` with each step whose actions depend on the device given one side step per
    device, for each device `text` (the call's task, the owner's request and facts) names,
    when it names two or more (see the module). The step itself asks which they use and goes
    by the answer; each side step carries the step's own task for that device alone, the
    platform's way where the device file holds one, and goes on to the step after. The owner's
    own steps and the adoption steps are left as they are, and a split that would not fit the
    step or branch limits is not made."""
    devices = named_platforms(text)
    if len(devices) < 2:
        return plan
    steps = list(plan.steps)
    out: list[PlanStep] = []
    added = 0
    taken = {s.key for s in steps}
    numbered = [s for s in steps if not s.side]
    for step in steps:
        if (
            step.side
            # The owner's own steps only: every step read from a task list or an outline is
            # marked `owners` too (`script_plan._owners_step`), and skipping on that alone
            # left every Pip-planned set-up step one path for both phones (28 Nov 2026).
            or (step.owners and plan.source == "owner")
            or step.key in ADOPTION_KEYS
            or not depends_on_device(f"{step.name} {step.intent}")
            or len(step.ways_out) + len(devices) > MAX_STAGE_BRANCHES
            or len(steps) + added + len(devices) > MAX_SCRIPT_STAGES
        ):
            out.append(step)
            continue
        after = next((s for s in numbered if s.number > step.number), None)
        sides = [_device_step(step, device, taken, after) for device in devices]
        labels = " or ".join(f"{_article(d.label)} {d.label}" for d in devices)
        asked = replace(
            step,
            intent=(
                f"Ask whether they have {labels}; the way to {step.name.casefold()} differs by "
                "device, and their answer chooses it."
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
    return replace(plan, steps=tuple(out))


def _device_step(
    step: PlanStep, device: Platform, taken: set[str], after: PlanStep | None
) -> PlanStep:
    key = f"{step.key[: 39 - len(device.id)]}-{device.id}"
    n = 2
    while key in taken:
        key = f"{step.key[: 36 - len(device.id)]}-{device.id}-{n}"
        n += 1
    taken.add(key)
    way = way_for(f"{step.name} {step.intent}", device.id)
    known = f" Where the facts do not say how: {way}." if way else ""
    return PlanStep(
        key=key,
        name=f"{step.name} on {device.label}"[:STAGE_TITLE_MAX],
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
    "SET_UP_UNUSED_WAY",
    "WHY_INTENT",
    "WHY_KEY",
    "WHY_REASONS_CLOSE",
    "WHY_REASONS_INTENT",
    "adoption_call",
    "adoption_framed",
    "adoption_reason_field",
    "device_split",
    "owner_reasons",
    "reason_answer",
    "reason_choice",
    "why_intent",
]
