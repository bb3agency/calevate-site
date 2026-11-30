"""Checks on how a written script is built, beyond its single lines (25 Nov 2026).

The Rytu Khata campaign script Pip wrote that day was valid by every other check and still
made a bad call: step 1 asked five details at once, each step had a "way out" that was only
the next step's name, a case that arises in step 1 ("they do not remember registering") sat as
a step after the close, two of the six numbered tasks of the main task were dropped, and a
line had the agent "note" what the caller enters in the app. Each check here names one of
those shapes for any business and any call language:

* STRUCTURE (`structure_problems`), which only a new plan can mend: more than one detail
  asked in one step, a step after the close or reached only from it, a numbered task of the
  main task or a part the owner named in their request that no step covers, and a call that
  differs by device laid out wrong. The writer holds its plan to these before a word is
  written (`workers/script_writer.plan_for`, `owner_plan_shapes.device_grouped`); what is
  still there on the written script is a warning the owner reads.
* STEPS THAT STOP SHORT, which the writer's own rounds rewrite (`workers/script_writer.
  checked`): a step whose actions do again what an earlier step did, and a step, or the step
  doing the call's goal, whose outcome names a finished state its actions never reach.
* LINES, registered in `script_checks` and repaired like any other finding: a line in which
  the agent says it will note or record something in a step that notes nothing
  (`caller_action_claimed_problems`), and an instruction or line that asks a detail judged
  after the call (`judged_ask_problems`). Read in English words only. Several things to do
  in one line is `script_lint.stacked_line_problems`, which reads every language.
* ECHO WAYS OUT (`echo_branches`), which code removes (`script_structure.without_echo_ways`):
  a way out whose condition is only its target's name, going where the call goes anyway.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Final

from calevate_shared.call_script import CallScript, ConversationStage, fixed_ending, stage_steps
from calevate_shared.call_words import NEVER, Live, LivePattern, say, table, words
from calevate_shared.device_paths import named_platforms, names_setup_place
from calevate_shared.extraction import whole_call_detail
from calevate_shared.spoken_guard import has_indic_letters

from apps.api.agents.script_lint import (
    OPENING_FIELDS,
    agent_lines,
    closes_the_call,
    collected_label,
    contact_channels,
    instruction_fields,
    next_steps,
)

#: The name Pip gives the close (`campaign_script_ask.CLOSING_STEP`), read only for a script
#: none of whose steps closes the call by its role.
CLOSING_NAME: Final = re.compile(r"^\s*finali[sz]e\s+the\s+call\s*$", re.IGNORECASE)


def closing_index(script: CallScript) -> int | None:
    """The index of the step that closes the call, or None.

    By role first (`script_lint.closes_the_call`): an owner renames steps, and the 25 Nov
    2026 close said "close the call" whatever it was called. Of several, the one in the
    latest step: a scenario that ends the call early ("Wrong person, apologise and end the
    call") sits in the step where that case arises, the close after every task. The name
    is the fallback for a close that states neither."""
    steps = stage_steps(script.stages)
    closes = [i for i, stage in enumerate(script.stages) if closes_the_call(stage)]
    if closes:
        return max(closes, key=lambda i: (steps[i], i))
    return next((i for i, s in enumerate(script.stages) if CLOSING_NAME.match(s.name)), None)


def _stage_texts(stage: ConversationStage) -> list[str]:
    """Everything a step tells the in-call model to say or do: its instruction, its lines in
    each language, its example turns, its answers and its small steps."""
    return [
        stage.instruction,
        stage.sounds_like,
        *stage.scripts.values(),
        *(
            text
            for said in stage.examples.values()
            for text in (*said.turns, said.confused, said.stuck, said.busy)
        ),
        *(qa.answer for qa in stage.qa),
        *(step.action for step in stage.procedure),
    ]


def channel_contradiction_problems(script: CallScript) -> list[str]:
    """The script's ending and its closing step telling the person to reach the business in
    different ways, neither naming the other's (production, 27 Nov 2026: the ending said
    "message us on WhatsApp", the close "call us"). The in-call model reads both, so which
    way the caller is told is chance. One that names both ways and one that names one of
    them agree. Only the owner knows which way is right, so this is shown, never repaired
    (`script_checks`, `heals=False`)."""
    close = closing_index(script)
    ending = script.ending.strip()
    if close is None or not ending:
        return []
    said = contact_channels(ending)
    closing: set[str] = set()
    for text in _stage_texts(script.stages[close]):
        closing |= contact_channels(text)
    if not said or not closing or said & closing:
        return []
    step = stage_steps(script.stages)[close]
    return [
        f"ending: tells the person to {' or '.join(sorted(said))} the business, while step "
        f"{step} ({script.stages[close].name}) tells them to {' or '.join(sorted(closing))}; "
        "give one way to reach the business, the same in both."
    ]


def _instruction_key(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text).casefold().split())


def duplicate_instruction_problems(script: CallScript) -> list[str]:
    """A step whose instruction is, word for word, an earlier step's: the in-call model reads
    two steps that ask for one thing and repeats it, or cannot tell when the first is done.
    Compared without case or punctuation; a near-copy is `repeated_line`'s to judge on the
    lines, not here."""
    steps = stage_steps(script.stages)
    first: dict[str, int] = {}
    found: list[str] = []
    for i, stage in enumerate(script.stages):
        key = _instruction_key(stage.instruction)
        if not key:
            continue
        if key in first:
            found.append(
                f"stages.{i}.instruction: gives the same instruction as step "
                f"{steps[first[key]]}; give this step its own task, or leave it out."
            )
        else:
            first[key] = i
    return found


def _default_next(script: CallScript, index: int) -> str:
    """Where step `index` goes when none of its ways out holds."""
    stage = script.stages[index]
    if stage.otherwise:
        return stage.otherwise
    return script.stages[index + 1].id if index + 1 < len(script.stages) else ""


def echo_branches(script: CallScript) -> list[tuple[int, int]]:
    """(step index, way-out index) of each way out whose condition says nothing but the name
    of the step it goes to, when that step is where the call goes anyway and it is the only
    scenario of its step. Such a way out tells the in-call model to move on when "Add Farms"
    holds, which is no condition, and draws a second arrow beside the default one. A name
    that chooses between scenarios of the next step is a real choice and stays, unless it
    comes from a scenario of that same step, or another way out of the step already goes
    there under a real condition ("Not registered": "Yes" -> s2 beside "App on the home
    screen" -> s2, 26 Nov 2026)."""
    steps = stage_steps(script.stages)
    by_id = {stage.id: i for i, stage in enumerate(script.stages)}
    found: list[tuple[int, int]] = []
    for i, stage in enumerate(script.stages):
        default = _default_next(script, i)
        for j, branch in enumerate(stage.branches):
            target = by_id.get(branch.target)
            if target is None or branch.target != default:
                continue
            named = (
                " ".join(branch.when.split()).casefold()
                == " ".join(script.stages[target].name.split()).casefold()
            )
            if not named:
                continue
            alone = steps.count(steps[target]) == 1
            sibling = steps[i] == steps[target]
            covered = any(
                k != j and other.target == branch.target for k, other in enumerate(stage.branches)
            )
            if alone or sibling or covered:
                found.append((i, j))
    return found


def named_way_problems(script: CallScript) -> list[str]:
    """A way out whose condition is only the name of the step it jumps to, where the call
    would not go anyway (code removes those, `echo_branches`): a condition must be a caller
    state (docs/evidence/voice-agent-research-2026-11-25.md §C "Branches"). Departure: a name
    that chooses between scenarios of one step ("Android", "iPhone") is a caller state too, so
    it stays."""
    steps = stage_steps(script.stages)
    by_id = {stage.id: i for i, stage in enumerate(script.stages)}
    echoes = set(echo_branches(script))
    found: list[str] = []
    for i, stage in enumerate(script.stages):
        for j, branch in enumerate(stage.branches):
            target = by_id.get(branch.target)
            if target is None or (i, j) in echoes or steps.count(steps[target]) > 1:
                continue
            name = script.stages[target].name
            if " ".join(branch.when.split()).casefold() == " ".join(name.split()).casefold():
                found.append(
                    f'stages.{i}.branches: the way out to "{name}" has only that step\'s name as '
                    "its condition; say what the person says or has done that leads there."
                )
    return found


def _predecessors(script: CallScript) -> dict[int, set[int]]:
    by_id = {stage.id: i for i, stage in enumerate(script.stages)}
    preds: dict[int, set[int]] = {i: set() for i in range(len(script.stages))}
    for i in range(len(script.stages)):
        for target in next_steps(script, i):
            if (j := by_id.get(target)) is not None and j != i:
                preds[j].add(i)
    return preds


def trailing_problems(script: CallScript) -> list[str]:
    """A step placed after the close, or reached only from it. A case that arises in a step
    ("they do not remember registering", "wrong person") belongs to that step, as a way out
    to a scenario of it; after the close the call has already thanked them and ended."""
    close = closing_index(script)
    if close is None:
        return []
    preds = _predecessors(script)
    name = script.stages[close].name
    return [
        f'stages.{j}: "{stage.name}" comes after the close ("{name}"), or only the close leads '
        "to it; make it a scenario of the step where that case arises, reached by a way out "
        "of that step whose condition says when, and keep the close the last step."
        for j, stage in enumerate(script.stages)
        if j != close and (j > close or (preds[j] and preds[j] <= {close}))
    ]


def piled_problems(script: CallScript, call_back: Sequence[str] = ()) -> list[str]:
    """A step that collects more than one detail: the in-call model asks them together, as
    step 1 of the 25 Nov 2026 call asked five. The details a call back takes are asked
    together on that path (`script_structure.time_taken`), so they count as one."""
    later = {label.casefold() for label in call_back}
    found: list[str] = []
    for i, stage in enumerate(script.stages):
        asked = [c for c in stage.collect if collected_label(c).casefold() not in later]
        if len(asked) > 1:
            names = ", ".join(f'"{collected_label(c)}"' for c in asked)
            found.append(
                f"stages.{i}.collect: asks for {len(asked)} details in one step ({names}); "
                "keep one here and ask each other one in the step where the call reaches it, "
                "one question per line."
            )
    return found


#: A numbered item of the owner's main task ("1. Install the app"), at a line start or after
#: a space for a list written on one line, and a bulleted one ("- Set the language") at a
#: line start.
_NUMBER_MARK: Final = re.compile(r"(?:^|(?<=\s))(\d{1,2})[.)]\s+", re.MULTILINE)
_BULLET_MARK: Final = re.compile(r"^[ \t]*[-*•]\s+", re.MULTILINE)
_WORD: Final = re.compile(r"[A-Za-z]+")
#: Words of a task that say nothing about which task it is.
_PLAIN_WORDS: Final = frozenset(
    {
        "the", "and", "for", "that", "this", "them", "they", "their", "then", "with", "from",
        "into", "onto", "how", "what", "which", "when", "where", "who", "why", "are", "was",
        "were", "has", "have", "had", "its", "our", "your", "you", "all", "any", "each", "one",
        "first", "also", "help", "ask", "tell", "call", "caller", "person", "customer", "user",
        "step", "steps", "way", "make", "sure", "out", "find", "explain", "better",
    }
)  # fmt: skip
#: Long enough to tell tasks apart, short enough that "installed" meets "install".
_STEM: Final = 5


def _stem(word: str) -> str:
    """A word's first `_STEM` letters, an "-ing" ending taken off first, so "signing in"
    meets "Sign in" and "choosing" meets "Choose"."""
    folded = word.casefold()
    if len(folded) > _STEM and folded.endswith("ing"):
        folded = folded[:-3]
    return folded[:_STEM]


def _stems(text: str) -> set[str]:
    return {
        _stem(word)
        for word in _WORD.findall(text)
        if len(word) >= 3 and word.casefold() not in _PLAIN_WORDS
    }


def main_task_items(main_task: str) -> list[str]:
    """The numbered or bulleted items of the main task, in order; [] for a main task written
    as prose, whose tasks the review pass reads (`missing_task`). Numbers count only as the
    list 1, 2, 3 ..., so a price or a count in a sentence ("costs 99. Then") is not an item."""
    numbered = list(_NUMBER_MARK.finditer(main_task))
    numbers = [int(mark.group(1)) for mark in numbered]
    marks = (
        numbered
        if numbers and numbers == list(range(1, len(numbers) + 1))
        else list(_BULLET_MARK.finditer(main_task))
    )
    if len(marks) < 2:
        return []
    items = []
    for n, mark in enumerate(marks):
        end = marks[n + 1].start() if n + 1 < len(marks) else len(main_task)
        item = " ".join(main_task[mark.end() : end].split())
        if item:
            items.append(item)
    return items


def _step_texts(script: CallScript) -> list[str]:
    """Each step's English text, its scenarios together: names, instructions, small steps,
    conditions and the questions it answers."""
    texts: dict[int, list[str]] = {}
    for stage, step in zip(script.stages, stage_steps(script.stages), strict=True):
        texts.setdefault(step, []).append(_stage_words(stage))
    return [" ".join(parts) for _step, parts in sorted(texts.items())]


def _stage_words(stage: ConversationStage) -> str:
    return " ".join(
        [
            stage.name,
            stage.instruction,
            *(p.action for p in stage.procedure),
            *(b.when for b in stage.branches),
            *(qa.question for qa in stage.qa),
        ]
    )


#: The verb an item of the owner's often opens with ("choosing the language", "add the
#: item"): alone it says nothing about which item it is, since "choose" and "add" are in
#: any step. The founder's list (`call_words.json`).
_ITEM_VERBS: Final = Live(lambda: frozenset(words("script_shape._ITEM_VERBS")))


def covers(texts: Sequence[str], item: str) -> bool:
    """Whether one of `texts` (each one step's words) carries `item`: at least half of the
    item's words (three at most), by their first five letters, one of them a word past its
    opening verb ("language" of "choosing the language"). An item with no English-letter word
    cannot be compared with English instructions and counts as carried."""
    wanted = _stems(item)
    if not wanted:
        return True
    words = _WORD.findall(item)
    lead = words[0].casefold() if len(words) > 1 else ""
    verb = lead.endswith("ing") or lead in _ITEM_VERBS()
    told = wanted - {_stem(lead)} if verb else wanted
    need = min(3, (len(wanted) + 1) // 2)
    for text in texts:
        said = _stems(text)
        if len(wanted & said) >= need and (not told or told & said):
            return True
    return False


def uncovered_items(script: CallScript, main_task: str, named: Sequence[str] = ()) -> list[str]:
    """The main task's items (`main_task_items`) and the parts the owner named in their
    request (`owner_words.named_items`) that no step carries (`covers`)."""
    texts = _step_texts(script)
    items = list(dict.fromkeys((*main_task_items(main_task), *named)))
    return [item for item in items if not covers(texts, item)]


def coverage_problems(script: CallScript, main_task: str, named: Sequence[str] = ()) -> list[str]:
    if not script.stages:
        return []
    asked = set(named) - set(main_task_items(main_task))
    return [
        f"script: {'the owner asked to keep' if item in asked else 'the main task asks'} "
        f'"{item}", and no step covers it; give it a step with its outcome, or a scenario of '
        "the step it belongs to (a path for one device or plan is a scenario of the same "
        "step), walking the person through it one action at a time."
        for item in uncovered_items(script, main_task, named)
    ]


def structure_problems(
    script: CallScript,
    *,
    main_task: str = "",
    call_back: Sequence[str] = (),
    named: Sequence[str] = (),
) -> list[str]:
    """What only a rewrite of the whole script mends (see the module). [] for a hand-written
    script, which has no steps to read."""
    if script.raw_override is not None:
        return []
    return [
        *piled_problems(script, call_back),
        *trailing_problems(script),
        *named_way_problems(script),
        *coverage_problems(script, main_task, named),
        *device_order_problems(script),
    ]


# --- devices, repeated actions and unfinished steps ---------------------------------------


def _device_ways(stage: ConversationStage) -> set[str]:
    """The devices `stage`'s ways out choose between ("They have an Android phone")."""
    named = [named_platforms(b.when) for b in stage.branches]
    return {found[0].id for found in named if len(found) == 1}


#: An instruction that has the agent ask which device, rather than go by an earlier answer.
_ASKS_DEVICE: Final = LivePattern(lambda: say("script_shape._ASKS_DEVICE"), re.IGNORECASE)


def _device_question(stage: ConversationStage) -> bool:
    return len(_device_ways(stage)) > 1 and bool(_ASKS_DEVICE.search(stage.instruction))


def device_order_problems(script: CallScript) -> list[str]:
    """How a call that differs by device is laid out wrong (the one-device rule): a step every
    caller walks through that is one device's path (an outline's "Install on Android" then
    "Install on iPhone" as steps 3 and 4, 29 Nov 2026), the question which device asked after
    a device's own steps, and the question asked twice. The device is asked once, before the
    first step that differs by it, each device's path a scenario of that step, and every later
    step goes by that answer. Code lays a plan this way (`owner_plan_shapes.device_grouped`,
    `device_split`); this names a script that is not."""
    steps = stage_steps(script.stages)
    first_of = {n: i for i, n in reversed(list(enumerate(steps)))}
    found = [
        f'script: step {steps[i]} ("{stage.name}") is one device\'s path, yet every caller goes '
        "through it; ask which device once, in the step before the first one that differs by "
        "device, and make each device's path a scenario of that step."
        for i, stage in enumerate(script.stages)
        if first_of[steps[i]] == i and len(named_platforms(stage.name)) == 1
    ]
    asked = [i for i, stage in enumerate(script.stages) if _device_question(stage)]
    if asked:
        first = asked[0]
        earlier = [i for i in range(first) if len(named_platforms(script.stages[i].name)) == 1]
        if earlier:
            found.append(
                f'script: step {steps[first]} ("{script.stages[first].name}") asks which device '
                f'after "{script.stages[earlier[0]].name}" already gave one device\'s steps; ask '
                "it before any device's own steps."
            )
    found += [
        f'script: step {steps[i]} ("{script.stages[i].name}") asks which device again, after '
        f"step {steps[asked[0]]} asked it; go by their first answer."
        for i in asked[1:]
    ]
    return found


def _action_key(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s.]", " ", text).casefold().split())


def _other_device(one: ConversationStage, other: ConversationStage) -> bool:
    """Whether the two stages are each one device's path, for different devices: parallel
    paths share actions without either repeating the other."""
    a, b = named_platforms(one.name), named_platforms(other.name)
    return len(a) == 1 and len(b) == 1 and a[0].id != b[0].id


def repeated_action_problems(script: CallScript) -> list[str]:
    """A step whose actions do again what an earlier step did: the 29 Nov 2026 draft's "Sign
    In on Android phone" opened the browser and typed the website again after the install had put
    the icon on the home screen. Two paths of one step (one per device) may share actions; a
    later step starts where the earlier one ended. Flagged on a shared action that opens a
    browser, a store or a web address, or on two shared actions of any kind."""
    steps = stage_steps(script.stages)
    found: list[str] = []
    for j, later in enumerate(script.stages):
        mine = [_action_key(p.action) for p in later.procedure]
        for i in range(j):
            if not mine or steps[i] == steps[j] or _other_device(script.stages[i], later):
                continue
            theirs = {_action_key(p.action) for p in script.stages[i].procedure}
            shared = [a for a in mine if a in theirs]
            if any(names_setup_place(a) for a in shared) or len(shared) >= 2:
                found.append(
                    f"stages.{j}.procedure: does again what step {steps[i]} "
                    f'("{script.stages[i].name}") already did ("{shared[0]}"); start from '
                    "where that step ended and give only this step's own actions."
                )
                break
    return found


#: A finished state a step's outcome may name, and what the step's last action must say to
#: reach it, in the founder's order (`call_words.json`): the first state found decides.
#: English, as step outcomes and actions are written in this writer. A quoted "Add" alone is
#: a confirming button; a longer quoted name is a button that opens a form, so it is not.
_STATES: Final = Live(
    lambda: tuple(
        (
            key,
            re.compile(row["state"] or NEVER, re.IGNORECASE),
            re.compile(row["done"] or NEVER, re.IGNORECASE),
        )
        for key, row in table("script_shape._STATES").items()
    )
)
#: A state the text only says they spoke about ("said whether it is installed").
_ONLY_SAID: Final = LivePattern(lambda: say("script_shape._ONLY_SAID"), re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class _Task:
    """What a step named for doing something must end in (`call_words.json`, keyed like
    `_STATES`): the start of such a step's name, its finished outcome, and what a repair of a
    step that stops short is told to go on to."""

    task: re.Pattern[str]
    finished: str
    missing: str


_TASKS: Final = Live(
    lambda: {
        key: _Task(re.compile(row["task"] or NEVER, re.IGNORECASE), row["finished"], row["missing"])
        for key, row in table("script_shape._TASKS").items()
    }
)


def state_of(state_text: str) -> str | None:
    """The finished state (`_STATES` key) `state_text` names, the first in the founder's
    order; None when it names none or only says they spoke about one."""
    for key, state, _done in _STATES():
        hit = state.search(state_text)
        if hit is not None and not _ONLY_SAID.search(state_text[: hit.start()]):
            return key
    return None


def finishes(state_text: str, action: str) -> bool | None:
    """Whether `action` does what `state_text` says is finished; None when the text names no
    finished state (`_STATES`) or only says they spoke about one."""
    key = state_of(state_text)
    if key is None:
        return None
    done = next(done for k, _state, done in _STATES() if k == key)
    return bool(done.search(action))


def task_of(name: str) -> str | None:
    """The finished state a step named `name` sets out to reach ("Sign in with mobile":
    signed in), when its name starts with exactly one row's task (`_TASKS`); a name two rows
    could start ("Add it to the home screen") is left to its outcome."""
    found = [key for key, task in _TASKS().items() if task.task.search(" ".join(name.split()))]
    return found[0] if len(found) == 1 else None


def finished_outcome(name: str, outcome: str) -> str | None:
    """The outcome a step named `name` must have instead of `outcome`, or None to keep it: a
    step named for signing in whose outcome is "they have received the OTP" names a point on
    the way, and a step held to that is never asked to sign them in (29 Nov 2026: the draft's
    sign-in stopped at "get the OTP" through every repair round, its outcome read as an entry
    to save). An outcome that only says they spoke about it is a check-in's, and kept."""
    wanted = task_of(name)
    if wanted is None or wanted not in _TASKS():
        return None
    text = " ".join(outcome.split())
    for _key, state, _done in _STATES():
        hit = state.search(text)
        if hit is not None and _ONLY_SAID.search(text[: hit.start()]):
            return None
    if state_of(text) == wanted:
        return None
    return _TASKS()[wanted].finished


def finished_outcomes(script: CallScript, *, owners: Collection[str] = ()) -> CallScript:
    """`script` with each acting step's outcome that names a point on the way set to the
    finished state its name sets out to reach (`finished_outcome`). Only a step the person
    acts in (it has actions), and only its first stage's name: a device's scenario carries the
    step's task, not its own. An outcome in `owners` is one the owner wrote in their laid-out
    steps, and stays theirs (`owner_plan.with_owner_plan` pins it)."""
    steps = stage_steps(script.stages)
    first: dict[int, ConversationStage] = {}
    for n, stage in zip(steps, script.stages, strict=True):
        first.setdefault(n, stage)
    acting = {n for n, stage in zip(steps, script.stages, strict=True) if stage.procedure}
    outcomes = []
    for row in script.step_outcomes:
        home = first.get(row.step)
        better = (
            finished_outcome(home.name, row.outcome)
            if home is not None and row.step in acting and row.outcome not in owners
            else None
        )
        outcomes.append(row if better is None else row.model_copy(update={"outcome": better}))
    if outcomes == list(script.step_outcomes):
        return script
    return script.model_copy(update={"step_outcomes": outcomes})


def _acting_stages(script: CallScript, step: int) -> list[int]:
    """The stages of `step` the person acts in: the step itself and each device's path, when
    they have actions. A side case of the step ("how it is going") has an aim of its own."""
    steps = stage_steps(script.stages)
    first = steps.index(step) if step in steps else None
    return [
        i
        for i, stage in enumerate(script.stages)
        if steps[i] == step
        and stage.procedure
        and (i == first or len(named_platforms(stage.name)) == 1)
    ]


def unfinished_step_problems(script: CallScript) -> list[str]:
    """A step whose outcome names a finished state ("The item is saved", "The first entry
    is recorded") and whose actions stop before it: a draft of 29 Nov 2026 ended an "Add item"
    step at opening its screen, and an entry step at the form appearing."""
    found: list[str] = []
    for outcome in script.step_outcomes:
        for i in _acting_stages(script, outcome.step):
            last = script.stages[i].procedure[-1].action
            if finishes(outcome.outcome, last) is False:
                task = _TASKS().get(state_of(outcome.outcome) or "")
                # The state's own next actions, so the repair is told where to go on to: a
                # sign-in repaired with "the button that saves it" kept stopping at the OTP.
                missing = task.missing if task is not None and task.missing else _MISSING
                found.append(
                    f'stages.{i}.procedure: the step must reach "{outcome.outcome}", but its '
                    f'actions stop at "{last}"; keep its actions and {missing}, one action '
                    "each, until that is done."
                )
    return found


#: What a step that stops short of a state no `_TASKS` row describes is told to go on to.
_MISSING: Final = "go on to the last entry, then the button that saves or confirms it"


def goal_unreached_problems(script: CallScript, goal: str) -> list[str]:
    """The call's goal names a finished state ("first entry recorded") and the step that
    works on it stops before it, though the goal is met only once the person has done it. The
    step is the last one whose words share the goal's; with none, the whole script is told. A
    stage `unfinished_step_problems` already names is left to it."""
    goal = " ".join(goal.split())
    if not goal or not script.stages or finishes(goal, "") is None:
        return []
    wanted = _stems(goal)
    numbers = sorted(set(stage_steps(script.stages)))
    working = [
        n for n, text in zip(numbers, _step_texts(script), strict=True) if wanted & _stems(text)
    ]
    if not working:
        return [
            f'script: the call\'s goal is "{goal}", and no step works on it; give it the step '
            "that does it, its actions ending with the one that completes it."
        ]
    flagged = {p.partition(": ")[0] for p in unfinished_step_problems(script)}
    return [
        f'stages.{i}.procedure: the call\'s goal is "{goal}", and this step stops at '
        f'"{script.stages[i].procedure[-1].action}"; carry its actions on to the one that '
        "completes it."
        for i in _acting_stages(script, working[-1])
        if f"stages.{i}.procedure" not in flagged
        and not finishes(goal, script.stages[i].procedure[-1].action)
    ]


#: The agent saying it will write something down ("I'll note it", "let me record that").
_AGENT_RECORDS: Final = re.compile(
    r"\b(?:i'?ll|i will|let me|i'?m going to|i am going to|i can)\s+(?:just\s+)?"
    r"(?:note|record|enter|save|write|fill|register|log|update|add)\b",
    re.IGNORECASE,
)


def _step_of(path: str) -> int | None:
    found = re.match(r"^stages\.(\d+)\.", path)
    return int(found.group(1)) if found else None


def _english_lines(script: CallScript) -> list[tuple[str, str]]:
    """The agent's lines in English words, the openings left alone: they carry the notices
    and have their own checks."""
    if script.raw_override is not None:
        return []
    return [
        (path, text)
        for path, text in agent_lines(script)
        if path not in OPENING_FIELDS and not has_indic_letters(text)
    ]


def caller_action_claimed_problems(script: CallScript) -> list[str]:
    """A line in which the agent says it will note or record something in a step that notes
    nothing: what the person enters in the app is theirs to do (research §C "Step design")."""
    found: list[str] = []
    for path, text in _english_lines(script):
        step = _step_of(path)
        if (
            step is not None
            and step < len(script.stages)
            and not script.stages[step].collect
            and _AGENT_RECORDS.search(text)
        ):
            found.append(
                f"{path}: says the agent will note or record something in a step that notes "
                "nothing; what the person does themselves is theirs to do, so ask them to do "
                "it, then stop."
            )
    return found


#: A claim that a lookup was made: "our records show", "according to our system", "I checked
#: the system". The in-call agent has no records tool, so the claim is untrue on every call;
#: the founder's call of 27 Nov 2026 said it from a small step written as "mention that our
#: records show their number was registered".
_RECORDS_CLAIM: Final = re.compile(
    r"\b(?:our|the|my)\s+(?:records?|system|database|files?)\s+(?:shows?|says?|tells?|"
    r"confirms?|lists?|has|have)\b|\b(?:according to|as per|per|in|from)\s+(?:our|the)\s+"
    r"(?:records?|system|database)\b|\b(?:checked|looked (?:up|at|in))\s+(?:our|the|your)\s+"
    r"(?:records?|system|database|account)\b",
    re.IGNORECASE,
)


def records_claim_problems(script: CallScript) -> list[str]:
    """An instruction or English line that has the agent say records or a system show
    something (`_RECORDS_CLAIM`). What the call was placed from is its list, which the
    platform rule names (`calevate_shared.engine.CALL_REASON_RULE`)."""
    if script.raw_override is not None:
        return []
    lines = [*instruction_fields(script), *_english_lines(script)]
    return [
        f"{path}: says records or a system show something, and the agent looks nothing up on "
        "the call; say plainly that they are on the list, or leave it out."
        for path, text in dict(lines).items()
        if _RECORDS_CLAIM.search(text)
    ]


def fixed_ending_problems(script: CallScript) -> list[str]:
    """A tone or address form that orders one ending for every sentence or reply
    (`call_script.fixed_ending`). Code mends it on every write
    (`script_structure.without_fixed_endings`) and the compiled prompt leaves it out; this
    names it on a stored script, so the owner sees why their line changed."""
    style = script.style
    return [
        f"{path}: orders the same ending on every sentence, so every reply ends alike; say only "
        "how to address the person."
        for path, text in (("style.tone", style.tone), ("style.address_form", style.address_form))
        if fixed_ending(text)
    ]


def echo_problems(script: CallScript) -> list[str]:
    """`echo_branches` as findings, for a screen or a scorer; code removes them."""
    return [
        f'stages.{i}.branches: the way out "{script.stages[i].branches[j].when}" only names '
        "the step the call goes to anyway; leave it out."
        for i, j in echo_branches(script)
    ]


#: An instruction sentence that has the agent ask. "Note" is left out, since noting a
#: judgement is the agent's own reading, and so is "confirm".
_ASK_VERB: Final = re.compile(
    r"\b(?:ask|asks|asking|collect|collects|get|gets|find out|request|tell me)\b", re.IGNORECASE
)
_ASK_NEGATED: Final = re.compile(
    r"\b(?:do not|don'?t|never|not|without)\s+(?:\w+\s+)?(?:ask|collect|request)", re.IGNORECASE
)
_SENTENCE: Final = re.compile(r"[^.?!;]+[.?!;]?")


def _judged_words(label: str) -> list[str]:
    """The words of `label` that make it judged (`whole_call_detail`): "goal" of "Campaign
    goal met", "interest" of "Primary usage interest", and a pair such as "tech level" only
    where neither word is one alone."""
    words = [w.casefold() for w in _WORD.findall(label)]
    single = [w for w in words if whole_call_detail("", w)]
    pairs = [
        f"{a} {b}"
        for a, b in pairwise(words)
        if a not in single and b not in single and whole_call_detail("", f"{a} {b}")
    ]
    return [*single, *pairs]


def _names_detail(sentence: str, label: str) -> bool:
    """Whether `sentence` names the detail `label`: every telling word of the label ("the
    caller name, campaign goal met"), or its judged word as the person's own ("your goal",
    "their interest"). The judged word alone is not enough: "the interest rate" is not
    the caller's interest."""
    wanted = _stems(label)
    if wanted and wanted <= _stems(sentence):
        return True
    return any(
        re.search(rf"\b(?:your|their|his|her)\s+(?:\w+\s+)?{re.escape(w)}s?\b", sentence, re.I)
        for w in _judged_words(label)
    )


def _asking_sentences(path: str, text: str) -> list[str]:
    """The sentences of `text` that ask something: in an instruction, one that tells the
    agent to ask; in a line, a question. A line in an Indian language is left to the review
    pass, which reads every language."""
    sentences = [s.strip() for s in _SENTENCE.findall(" ".join(text.split())) if s.strip()]
    if path.endswith(".instruction"):
        return [s for s in sentences if _ASK_VERB.search(s) and not _ASK_NEGATED.search(s)]
    if has_indic_letters(text):
        return []
    return [s for s in sentences if s.endswith(("?", "\uff1f"))]


def judged_ask_problems(script: CallScript, judged: Sequence[str]) -> list[str]:
    """An instruction or a line that asks one of the job's details judged from the whole call
    (`judged`, by `extraction.whole_call_detail`): nobody can answer "what is your technical
    comfort level?", and the 25 Nov 2026 call asked a farmer for "your goal, your tech
    awareness and your interest" from its instruction and line, never a collect list. The
    openings are left out, as the other line checks leave them."""
    if script.raw_override is not None or not judged:
        return []
    texts = [
        *((f"stages.{i}.instruction", stage.instruction) for i, stage in enumerate(script.stages)),
        *((path, text) for path, text in agent_lines(script) if path not in OPENING_FIELDS),
    ]
    found: list[str] = []
    for path, text in texts:
        asking = _asking_sentences(path, text)
        for label in judged:
            if any(_names_detail(sentence, label) for sentence in asking):
                found.append(
                    f'{path}: asks "{label}", which is worked out after the call, never asked; '
                    "leave it out and ask only what the person can answer."
                )
    return found


__all__ = [
    "CLOSING_NAME",
    "caller_action_claimed_problems",
    "channel_contradiction_problems",
    "closing_index",
    "coverage_problems",
    "covers",
    "device_order_problems",
    "duplicate_instruction_problems",
    "echo_branches",
    "echo_problems",
    "finished_outcome",
    "finished_outcomes",
    "finishes",
    "fixed_ending_problems",
    "goal_unreached_problems",
    "judged_ask_problems",
    "main_task_items",
    "named_way_problems",
    "piled_problems",
    "records_claim_problems",
    "repeated_action_problems",
    "state_of",
    "structure_problems",
    "task_of",
    "trailing_problems",
    "uncovered_items",
    "unfinished_step_problems",
]
