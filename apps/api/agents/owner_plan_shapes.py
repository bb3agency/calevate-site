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
    "As the reason for this call, ask whether they have started using what the business "
    "offers, by the name the brief gives it: whether it is set up and whether they use it. "
    "Ask that one question; their answer chooses the way on."
)
CHECK_OUTCOME: Final = "They have said whether it is set up and whether they use it."
ALREADY_USING_WAY: Final = "They already use it"
GOING_INTENT: Final = (
    "They already use it: ask how it is going, and help with the one trouble they name, from "
    "the facts, one action a turn. Set-up is skipped."
)
WHY_INTENT: Final = (
    "Ask one open question about what has kept them from starting, and wait for their answer. "
    "Then say, in one sentence, the one benefit the owner's facts give that answers that "
    "reason; never a benefit the facts do not give."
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


def adoption_framed(plan: ScriptPlan, *, reason_label: str | None = None) -> ScriptPlan:
    """`plan` with the adoption steps laid before its own (see the module). The plan's own
    steps keep their order and words, renumbered after the two new numbered steps; a first
    step that only pitches or checks interest is dropped, since the new steps do its job. The
    first step's "busy" and "not for me" ways out move to the new first step
    (`script_plan.with_required_ways` adds them there). `reason_label`: the job's own name for
    `ADOPTION_REASON_FIELD` where it notes it, which the "why" step collects. A plan that
    already starts with the shape, or has no room for it, is returned as it is."""
    if not plan.steps or plan.steps[0].key == CHECK_KEY:
        return plan
    own = list(plan.steps)
    numbered = [s for s in own if not s.side]
    if len(numbered) > 1 and _PITCH_STEP.search(f"{own[0].name} {own[0].intent}"):
        dropped = own[0]
        own = [s for s in own[1:] if not (s.side and s.number == dropped.number)]
    if not own or len(own) + 3 > MAX_SCRIPT_STAGES:
        return plan
    base = min(s.number for s in own)
    own = [
        replace(
            s,
            number=s.number - base + 3,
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
            intent=WHY_INTENT,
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
            or step.owners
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
    "GOING_INTENT",
    "GOING_KEY",
    "SET_UP_UNUSED_WAY",
    "WHY_INTENT",
    "WHY_KEY",
    "adoption_call",
    "adoption_framed",
    "device_split",
]
