"""The sensitivity rails a business's scripts carry (W3.8), applied in code to a plan and a script.

What the business does decides them (`BusinessFit.sensitive`, the copy run's judgement), and
`call_rules.SENSITIVE_RULES` holds each rail's words. Two things land here because a model
cannot be trusted to add them on every write:

- a business whose callers may be in urgent danger gets an "Urgent help" side step, reached
  from the first step by a way out, whose words the step writer writes in the call language
  and the owner reviews with the rest of the draft;
- every rail's in-call sentence is put in the script's identity, which the in-call model
  reads on every turn, so a caller asking for advice at any step meets it. Identity rather
  than a step: advice can be asked anywhere, and a step's words are read only at that step.

A business none of them fits (an app, a shop) gets nothing, and a business not judged yet
gets nothing either: an unjudged rail would put an emergency step into every script.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Final

from calevate_shared.call_script import (
    END_OF_CALL,
    MAX_SCRIPT_STAGES,
    MAX_STAGE_BRANCHES,
    CallScript,
)

from apps.api.agents.business_fit import BusinessFit
from apps.api.agents.call_rules import URGENT_STEP_NAME, sensitive_rules
from apps.api.agents.script_plan import PlanStep, ScriptPlan, WayOut

#: The urgent side step's key, when no step of the plan already has it.
URGENT_STEP_KEY: Final = "urgent_help"
#: When the first step sends the call to it, in the person's words.
URGENT_WAY_OUT: Final = "They say someone is hurt, very ill or in danger right now"
#: What the step does, for the step writer. The number comes from the owner's facts or is
#: not said: no emergency number is written in code, since which one applies is the owner's.
URGENT_INTENT: Final = (
    "A caller says someone is hurt, very ill or in danger right now. In one or two short "
    "sentences, tell them to call the emergency number the facts give at once, saying it a "
    "few digits at a time, or the emergency services when the facts give none. Give no other "
    "advice and no number the facts do not give, then end the call."
)
#: The identity's own ceiling (`CallScript.identity`).
IDENTITY_MAX: Final = 1000


def _urgent(fit: BusinessFit) -> bool:
    return bool(fit.sensitive and "urgent_danger" in fit.sensitive)


def with_sensitive_steps(plan: ScriptPlan, fit: BusinessFit) -> ScriptPlan:
    """`plan` with the urgent side step after its first step, for a business whose callers
    may be in danger; unchanged otherwise, when the plan already has the step (a script
    written since), or when the step list or the first step's ways out are full."""
    first = plan.first
    if not _urgent(fit) or first is None or len(plan.steps) >= MAX_SCRIPT_STAGES:
        return plan
    if any(s.name.casefold() == URGENT_STEP_NAME.casefold() for s in plan.steps):
        return plan
    if len(first.ways_out) >= MAX_STAGE_BRANCHES:
        return plan
    key = URGENT_STEP_KEY
    while key in plan.keys:
        key = f"{key}_"
    side = PlanStep(
        key=key,
        name=URGENT_STEP_NAME,
        intent=URGENT_INTENT,
        number=first.number,
        side=True,
        otherwise=END_OF_CALL,
    )
    home = replace(first, ways_out=(*first.ways_out, WayOut(URGENT_WAY_OUT, key)))
    return replace(plan, steps=(home, side, *plan.steps[1:]))


def with_sensitive_rails(script: CallScript, fit: BusinessFit) -> CallScript:
    """`script` whose identity carries each rail's in-call sentence once. A sentence that does
    not fit in what the identity has left is not added rather than cut: half a rule is a
    different rule."""
    rails = sensitive_rules(fit.sensitive)
    if not rails or script.raw_override is not None:
        return script
    identity = script.identity.strip()
    for rule in rails:
        if rule.in_call in identity:
            continue
        joined = f"{identity} {rule.in_call}".strip()
        if len(joined) > IDENTITY_MAX:
            continue
        identity = joined
    if identity == script.identity.strip():
        return script
    return script.model_copy(update={"identity": identity})


__all__ = [
    "URGENT_INTENT",
    "URGENT_STEP_KEY",
    "URGENT_WAY_OUT",
    "with_sensitive_rails",
    "with_sensitive_steps",
]
