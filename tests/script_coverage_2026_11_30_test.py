"""The campaign script writer keeps every part the owner asked for (29 Nov 2026).

The founder asked Pip to rewrite an app-onboarding call keeping "the install steps for Android
and for iPhone, choosing the language, signing in, adding the farm, and recording the first
expense". The draft dropped the language step, asked the device only after the install, laid
the install again inside sign-in, stopped "Add Farm" and the expense step before anything was
saved, showed two steps with nothing to reach, and closed on a task nobody asked for. The
fixtures are English stand-ins for that call and for two other businesses (a clinic booking, a
shop order), never the campaign's own words. No model is called: the writers are fakes.
"""

from __future__ import annotations

import json
import time as clock
from pathlib import Path
from typing import Any

import pytest
from apps.api.agents.owner_plan_shapes import (
    CHECK_OUTCOME,
    WHY_OUTCOME,
    adoption_framed,
    device_grouped,
    device_split,
    fitted_split,
)
from apps.api.agents.owner_words import named_items
from apps.api.agents.script_plan import PlanStep, ScriptPlan, WayOut, skeleton
from apps.api.agents.script_shape import (
    coverage_problems,
    covers,
    device_order_problems,
    finishes,
    goal_unreached_problems,
    repeated_action_problems,
    structure_problems,
    unfinished_step_problems,
)
from apps.api.copilot.script_actions import _ask, _DraftArgs, _with_owners_steps, _with_owners_words
from apps.workers import script_writer
from apps.workers.script_assist import JsonAnswer, UnusableAnswerError
from apps.workers.script_writer import (
    by_step,
    checked,
    outline_request,
    outline_task_problems,
    outline_tasks,
)
from apps.workers.step_writer import StepWords
from calevate_shared.call_script import (
    CallScript,
    ConversationStage,
    ProcedureStep,
    StageBranch,
    StepOutcome,
)
from tests.script_writer_rebuild_2026_11_26_test import CAP, _context

CASES: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures/script_coverage/cases.json").read_text(encoding="utf-8")
)
BUSINESSES = ("onboarding", "clinic", "shop")


def _draft(name: str, fixed: bool = False) -> CallScript:
    case = CASES[name]
    actions = case["fixed"] if fixed else {}
    stages = [
        ConversationStage(
            id=row["id"],
            name=row["name"],
            instruction=row["instruction"],
            step=row["step"],
            procedure=[
                ProcedureStep(action=a) for a in actions.get(row["id"], row.get("procedure", []))
            ],
            branches=[StageBranch(**b) for b in row.get("branches", [])],
            otherwise=row.get("otherwise", ""),
        )
        for row in case["draft"]
    ]
    outcomes = [
        StepOutcome(step=row["step"], outcome=row["outcome"])
        for row in case["draft"]
        if row.get("outcome")
    ]
    return CallScript(schema_version=2, stages=stages, step_outcomes=outcomes)


def _index(script: CallScript, sid: str) -> int:
    return next(i for i, s in enumerate(script.stages) if s.id == sid)


# --- the owner's words reach the writer ---------------------------------------------------


@pytest.mark.parametrize("name", BUSINESSES)
def test_every_part_the_owner_names_is_read_from_their_words(name: str) -> None:
    case = CASES[name]
    assert named_items(case["message"]) == case["named"]
    # The model's wording drops one; code reads the owner's message, not that.
    assert case["dropped"] not in named_items(case["pip_instruction"])


def test_rules_and_the_opening_are_not_parts_of_the_call() -> None:
    items = named_items(CASES["onboarding"]["message"])
    assert not any("opening" in i or "notice" in i or "action" in i for i in items)
    assert named_items("Keep each action its own turn, one at a time, never two.") == []
    assert named_items("Keep the opening line as it is.") == []


@pytest.mark.parametrize("name", BUSINESSES)
def test_the_persons_own_message_reaches_the_writer_beside_pips_wording(name: str) -> None:
    case = CASES[name]
    ask = _with_owners_steps({"instruction": case["pip_instruction"]}, (case["message"],))
    ask = _with_owners_words(ask, (case["message"],))
    assert ask["instruction"] == case["pip_instruction"]
    assert ask["owner_words"] == case["message"]
    context = _context(
        main_task=case["main_task"], instruction=ask["instruction"], owner_said=ask["owner_words"]
    )
    assert context.request.startswith(case["message"])
    assert case["pip_instruction"] in context.request
    assert case["message"] in context.owners_words
    assert case["dropped"] in outline_request(context, None, ScriptPlan((), "playbook"))
    # Each part the owner named is one of the outline's tasks, theirs or the main task's.
    assert all(covers(outline_tasks(context), item) for item in case["named"])


def test_a_go_ahead_sends_the_message_before_it_and_the_signed_words_survive_approval() -> None:
    message = CASES["onboarding"]["message"]
    ask = _with_owners_words({"instruction": "Rewrite it."}, (message, "yes, go ahead"))
    assert ask["owner_words"] == message
    # The approval's re-plan has no conversation: the words signed into the arguments stay.
    signed = _DraftArgs(instruction="Rewrite it.", owner_words=message)
    assert _with_owners_words(_ask(signed), ())["owner_words"] == message
    # A message that already is the instruction is not sent twice.
    assert "owner_words" not in _with_owners_words({"instruction": message}, (message,))


# --- named parts cannot be dropped silently -----------------------------------------------


@pytest.mark.parametrize("name", BUSINESSES)
def test_a_draft_that_drops_a_named_part_is_told_so(name: str) -> None:
    case = CASES[name]
    draft = _draft(name)
    problems = coverage_problems(draft, case["main_task"], case["named"])
    assert len(problems) == 1
    assert f'the owner asked to keep "{case["dropped"]}"' in problems[0]
    assert problems[0] in structure_problems(draft, named=case["named"])
    # A structure problem is on no step, so it reaches the owner as a warning, never lost.
    assert by_step(problems, draft) == {}


def test_an_outline_that_drops_a_named_part_is_sent_back() -> None:
    tasks = CASES["onboarding"]["named"]

    def step(name: str, done: list[int], outcome: str = "Done.") -> dict[str, Any]:
        return {"name": name, "does": "Guide them.", "outcome": outcome, "ways_out": []} | {
            "tasks": done
        }

    dropped = {"steps": [step("Install", [1]), step("Sign in", [3]), step("Close", [])]}
    problems = outline_task_problems(dropped, tasks)
    assert any('task 2 ("choosing the language") has no step' in p for p in problems)
    unreached = {"steps": [step("Install", [1], ""), step("Close", [])]}
    assert any("steps.0: has no outcome" in p for p in outline_task_problems(unreached, tasks))
    trailing = {
        "steps": [*(step(t, [n]) for n, t in enumerate(tasks, 1)), step("Show Dashboard", [])]
    }
    assert any("the close has them do" in p for p in outline_task_problems(trailing, tasks))


async def test_the_plan_is_repaired_until_it_holds_every_named_part(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = CASES["onboarding"]
    context = _context(
        main_task=case["main_task"],
        instruction=case["pip_instruction"],
        owner_said=case["message"],
    )
    tasks = outline_tasks(context)
    numbered = {t: n for n, t in enumerate(tasks, 1)}
    lost = next(t for t in tasks if covers([t], case["dropped"]))

    def step(task: str) -> dict[str, Any]:
        return {
            "name": task[:30],
            "does": f"Guide them through {task}.",
            "outcome": "They have done it.",
            "ways_out": [],
            "tasks": [numbered[task]],
        }

    first = {"steps": [step(t) for t in tasks if t != lost]}
    second = {"steps": [step(t) for t in tasks]}
    asked: list[str] = []

    async def fake_ask(description: str, instruction: str, **kw: Any) -> JsonAnswer[Any]:
        asked.append(description)
        assert kw["repair_rounds"] == script_writer.OUTLINE_REPAIR_ROUNDS
        try:
            value = kw["parse"](first)
        except UnusableAnswerError as sent_back:
            assert f'("{lost}") has no step' in sent_back.problems
            value = kw["parse"](second)
        return JsonAnswer(value=value, capability=CAP, model="fake")

    monkeypatch.setattr(script_writer, "ask_json", fake_ask)
    plan, _spends, _read = await script_writer.plan_for(context, None, clock.monotonic())
    assert " ".join(case["message"].split()) in asked[0]
    assert any(s.name == lost[:30] for s in plan.steps)


# --- one device question, then each device's steps, then the shared steps -----------------


def _plan(*steps: PlanStep) -> ScriptPlan:
    return ScriptPlan(steps, "outline")


def _step(key: str, name: str, number: int, intent: str = "", **kw: Any) -> PlanStep:
    return PlanStep(key=key, name=name, intent=intent or f"Help them {name}.", number=number, **kw)


def test_steps_laid_out_one_per_device_become_one_question_and_its_scenarios() -> None:
    plan = _plan(
        _step("why", "Why we called", 1, "Ask whether they use it.", outcome="Said."),
        _step("install-android", "Install on Android", 2, "Open Chrome and add it."),
        _step("install-iphone", "Install on iPhone", 3, "Open Safari and add it."),
        _step("sign-in", "Sign In", 4, "Tap the icon on the home screen and sign in."),
        _step("close", "Close", 5, "Thank them."),
    )
    text = CASES["onboarding"]["main_task"]
    shaped = fitted_split(device_grouped(plan), text)
    numbered = [s for s in shaped.steps if not s.side]
    assert [s.name for s in numbered] == ["Why we called", "Install", "Sign In", "Close"]
    asking = numbered[1]
    assert {w.to for w in asking.ways_out} == {"install-android", "install-iphone"}
    assert asking.intent.startswith("Ask whether they have")
    sides = [s for s in shaped.steps if s.side]
    assert {s.key for s in sides} == {"install-android", "install-iphone"}
    assert all(s.number == asking.number and s.otherwise == "sign-in" for s in sides)
    # Signing in from the icon is the same on both phones once it is installed.
    assert not any(w.to.startswith("sign-in-") for s in shaped.steps for w in s.ways_out)


def test_a_later_step_never_asks_the_device_again_nor_repeats_the_install() -> None:
    owner = (
        "Android: open Chrome, type acmeledger.in, tap the three dots, tap Add to Home screen. "
        "iPhone: open Safari, type acmeledger.in, tap Share, tap Add to Home Screen."
    )
    plan = _plan(
        _step("add", "Add it to the phone", 1, "Guide them to install the app from the browser."),
        _step("sign-in", "Sign In", 2, "Guide them to sign in: open the app and log in."),
        _step("close", "Close", 3, "Thank them."),
    )
    split = device_split(plan, "Android phones and iPhones", owner)
    asking = [s for s in split.steps if len({w.to for w in s.ways_out}) > 1]
    assert [s.key for s in asking] == ["add"]
    install = [s for s in split.steps if s.side]
    assert install and all("Chrome" in s.intent or "Safari" in s.intent for s in install)
    sign_in = next(s for s in split.steps if s.key == "sign-in")
    assert "Chrome" not in sign_in.intent and not sign_in.ways_out


def test_a_device_question_after_a_devices_steps_and_a_second_one_are_named() -> None:
    draft = _draft("onboarding")
    problems = device_order_problems(draft)
    assert sum("is one device's path" in p for p in problems) == 2
    assert any("asks which device after" in p for p in problems)
    assert all(p.startswith("script: ") for p in problems)


@pytest.mark.parametrize("name", ("clinic", "shop"))
def test_a_call_that_does_not_differ_by_device_has_no_device_findings(name: str) -> None:
    assert device_order_problems(_draft(name)) == []


def test_sign_in_that_repeats_the_install_is_sent_back_to_its_step() -> None:
    draft = _draft("onboarding")
    problems = repeated_action_problems(draft)
    at = _index(draft, "sign-in-android")
    assert [p.partition(": ")[0] for p in problems] == [f"stages.{at}.procedure"]
    assert "open chrome" in problems[0]
    assert repeated_action_problems(_draft("onboarding", fixed=True)) == []
    for name in ("clinic", "shop"):
        assert repeated_action_problems(_draft(name)) == []


# --- a step's actions reach its outcome ---------------------------------------------------


@pytest.mark.parametrize("name", BUSINESSES)
def test_a_finished_outcome_needs_the_action_that_finishes_it(name: str) -> None:
    case = CASES[name]
    draft = _draft(name)
    flagged = {p.partition(": ")[0] for p in unfinished_step_problems(draft)}
    assert flagged == {f"stages.{_index(draft, sid)}.procedure" for sid in case["unfinished"]}
    assert unfinished_step_problems(_draft(name, fixed=True)) == []


def test_what_counts_as_finishing() -> None:
    assert finishes("The farm is saved.", "Tap 'Add Farm'") is False
    assert finishes("The farm is saved.", "Tap 'Save'") is True
    assert finishes("The icon is on their home screen.", "Tap 'Add'") is True
    assert finishes("They are signed in.", "Type the OTP from the message") is True
    assert finishes("The order is placed.", "Tap 'Place order'") is True
    assert finishes("They have said whether it is installed.", "Tap Next") is None
    assert finishes("They have named the doctor.", "anything") is None


@pytest.mark.parametrize("name", BUSINESSES)
def test_the_step_doing_the_goal_must_complete_it(name: str) -> None:
    case = CASES[name]
    fixed = _draft(name, fixed=True)
    assert goal_unreached_problems(fixed, case["goal"]) == []
    # The goal step's actions cut short, its own outcome taken off: the goal still holds it.
    if case["unfinished"]:
        sid = case["unfinished"][-1]
        cut = _draft(name)
        at = _index(cut, sid)
        cut = cut.model_copy(
            update={
                "step_outcomes": [o for o in cut.step_outcomes if o.step != cut.stages[at].step]
            }
        )
        problems = goal_unreached_problems(cut, case["goal"])
        assert [p.partition(": ")[0] for p in problems] == [f"stages.{at}.procedure"]


async def test_the_writers_rounds_rewrite_a_step_that_stops_short(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = CASES["onboarding"]
    context = _context(main_task=case["main_task"], goal=case["goal"])
    draft = _draft("onboarding")
    found = checked(draft, context)
    for sid in (*case["unfinished"], *case["repeated"]):
        assert by_step(found, draft).get(sid), sid
    plan = script_writer.plan_from_script(draft)
    fixed_actions = case["fixed"]

    async def fake_step(ask: Any, **_kw: Any) -> JsonAnswer[StepWords]:
        stage = next(s for s in draft.stages if s.id == ask.step.key)
        assert ask.problems, "a rewrite is told what failed"
        procedure = tuple(ProcedureStep(action=a) for a in fixed_actions[stage.id])
        return JsonAnswer(
            value=StepWords(instruction=stage.instruction, procedure=procedure),
            capability=CAP,
            model="fake",
        )

    monkeypatch.setattr(script_writer, "write_step", fake_step)
    targets = [*case["unfinished"], *case["repeated"]]

    def check(script: CallScript) -> list[str]:
        return [
            *unfinished_step_problems(script),
            *repeated_action_problems(script),
            *goal_unreached_problems(script, case["goal"]),
        ]

    done = await script_writer._rounds(
        context, plan, draft, targets, clock.monotonic(), check=check
    )
    assert done.left == []


# --- every step has what it must reach ----------------------------------------------------


def test_code_added_steps_keep_their_outcomes_on_the_draft() -> None:
    plan = ScriptPlan(
        (
            _step("add", "Add it to the phone", 1, outcome="The icon is on their home screen."),
            _step("close", "Close", 2, outcome="They have been thanked."),
        ),
        "outline",
    )
    framed = adoption_framed(plan)
    script = skeleton(framed)
    have = {o.step: o.outcome for o in script.step_outcomes}
    assert have[1] == CHECK_OUTCOME and have[2] == WHY_OUTCOME
    assert sorted(have) == sorted({s.number for s in framed.steps if not s.side})


def test_the_device_question_keeps_the_outcome_of_the_steps_it_groups() -> None:
    plan = _plan(
        _step("a", "Install on Android", 1, outcome="The icon is on their home screen."),
        _step("i", "Install on iPhone", 2, outcome="The icon is on their home screen."),
        _step("close", "Close", 3, outcome="They have been thanked."),
    )
    script = skeleton(device_grouped(plan))
    assert [o.step for o in script.step_outcomes] == [1, 2]
    assert script.step_outcomes[0].outcome == "The icon is on their home screen."


def test_a_step_that_already_asks_the_device_is_not_split_again() -> None:
    step = _step(
        "s",
        "Sign In",
        1,
        ways_out=(
            WayOut("They have an Android phone", "x"),
            WayOut("They have an iPhone", "y"),
        ),
    )
    grouped = device_split(_plan(step, _step("c", "Close", 2)), "Android and iPhone")
    assert grouped.steps[0] == step
