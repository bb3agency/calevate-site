"""The campaign script writer names only screens someone gave, asks the device once, finishes
each step's task and never asks how far the call got (30 Nov 2026).

The founder's second regenerate of an app-onboarding call chose the language under an invented
"menu icon, then Settings" while the script the owner kept chose it under "Profile", told a
stuck caller to "re-open the app" and "tap Update App", asked the device in a step of its own
and then laid the Android and iPhone install as numbered steps every caller walked, stopped
"Sign in with mobile" at getting the OTP with an outcome that named that point, and warned
that no step asked "How far they got". The fixtures are English stand-ins for that call and
for two other businesses (a clinic booking on its portal, a shop finishing an order in its
app). No model is called: the writers are fakes.
"""

from __future__ import annotations

import json
import time as clock
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from apps.api.agents.owner_plan_shapes import asks_the_device, device_scenarios
from apps.api.agents.script_builder import job_details
from apps.api.agents.script_lint import (
    ASK_THE_SCREEN,
    unasked_problems,
    unbacked_fix,
    unbacked_screen_name,
    unbacked_screen_problems,
)
from apps.api.agents.script_plan import skeleton
from apps.api.agents.script_shape import (
    device_order_problems,
    finished_outcome,
    finished_outcomes,
    finishes,
    task_of,
    unfinished_step_problems,
)
from apps.api.agents.script_structure import without_device_hops, without_judged_asks
from apps.workers import script_writer
from apps.workers.script_assist import JsonAnswer
from apps.workers.script_context import ScriptContext
from apps.workers.script_writer import (
    by_step,
    checked,
    plan_from_script,
    shaped,
    with_finished_plan_outcomes,
    writer_lint,
)
from apps.workers.step_writer import StepAsk, StepWords, step_request
from calevate_shared.call_script import (
    CallScript,
    ConversationStage,
    ProcedureStep,
    StageBranch,
    StepOutcome,
)
from calevate_shared.extraction import call_level_detail, whole_call_detail
from tests.script_writer_rebuild_2026_11_26_test import CAP, _context

CASES: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures/script_ui_paths/cases.json").read_text(encoding="utf-8")
)
BUSINESSES = ("onboarding", "clinic", "shop")
DEVICE_CASES = tuple(name for name in BUSINESSES if CASES[name]["device"])


def _draft(name: str, repaired: tuple[str, ...] = ()) -> CallScript:
    case = CASES[name]
    stages = [
        ConversationStage(
            id=row["id"],
            name=row["name"],
            instruction=row["instruction"],
            step=row["step"],
            procedure=[
                ProcedureStep(action=a)
                for a in (
                    case["repaired"][row["id"]]
                    if row["id"] in repaired
                    else row.get("procedure", [])
                )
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


def _kept(name: str) -> CallScript:
    """The holder's current script, which the owner kept."""
    rows = CASES[name]["kept"]
    return CallScript(
        schema_version=2,
        stages=[
            ConversationStage(
                id=f"kept-{n}",
                name=row["name"],
                instruction=f"Help them {row['name'].casefold()}.",
                step=n,
                procedure=[ProcedureStep(action=a) for a in row["actions"]],
            )
            for n, row in enumerate(rows, 1)
        ],
    )


def _ctx(name: str, *, kept: bool = True) -> ScriptContext:
    case = CASES[name]
    base = _context()
    return _context(
        brief=replace(base.brief, business_name=case["business_name"], facts=(case["facts"],)),
        main_task=case["main_task"],
        owner_said=case["owner_words"],
        saved=_kept(name) if kept else None,
        words=(),
    )


def _index(script: CallScript, sid: str) -> int:
    return next(i for i, s in enumerate(script.stages) if s.id == sid)


def _flagged(problems: list[str], script: CallScript) -> dict[str, list[str]]:
    return by_step(problems, script)


# --- screens and buttons nobody gave ------------------------------------------------------


@pytest.mark.parametrize("name", BUSINESSES)
def test_an_invented_screen_or_fix_is_flagged_and_pointed_at_the_known_path(name: str) -> None:
    case = CASES[name]
    draft = _draft(name)
    found = unbacked_screen_problems(draft, writer_lint(_ctx(name)))
    flagged = _flagged(found, draft)
    assert set(flagged) == set(case["invented"])
    for sid, words in case["invented"].items():
        said = " ".join(flagged[sid]).casefold()
        assert all(word.casefold() in said for word in words), (sid, flagged[sid])
    for sid, action in case["kept_path"].items():
        assert any(action in p and "current script gives" in p for p in flagged[sid])
    # A step no step of the current script does, and every invented fix, has the agent ask.
    for sid in set(case["invented"]) - set(case["kept_path"]):
        assert all(ASK_THE_SCREEN in p for p in flagged[sid])


@pytest.mark.parametrize("name", BUSINESSES)
def test_with_no_current_script_the_repair_is_to_ask_what_they_see(name: str) -> None:
    draft = _draft(name)
    found = unbacked_screen_problems(draft, writer_lint(_ctx(name, kept=False)))
    assert found and all(ASK_THE_SCREEN in p for p in found)


@pytest.mark.parametrize("name", BUSINESSES)
def test_the_path_the_current_script_gives_passes(name: str) -> None:
    case = CASES[name]
    fixed = _draft(name, repaired=tuple(case["repaired"]))
    assert unbacked_screen_problems(fixed, writer_lint(_ctx(name))) == []


def test_a_path_only_the_current_script_gives_is_backed_by_it() -> None:
    fixed = _draft("onboarding", repaired=("language",))
    at = _index(fixed, "language")
    with_kept = unbacked_screen_problems(fixed, writer_lint(_ctx("onboarding")))
    without = unbacked_screen_problems(fixed, writer_lint(_ctx("onboarding", kept=False)))
    assert not by_step(with_kept, fixed).get("language")
    assert any(p.startswith(f"stages.{at}.procedure.0.action") for p in without)


def test_what_counts_as_a_screen_name() -> None:
    known = (
        "Tap Profile. Tap 'Select Language'. In Chrome, the three-dot menu, then the Share button."
    )
    assert unbacked_screen_name("Tap Settings", known) == "Settings"
    assert unbacked_screen_name("Tap the menu icon in the top corner", known) == "menu icon"
    assert unbacked_screen_name("Type it in the search box", known) == "search box"
    assert unbacked_screen_name("Open the Profile tab", known) is None
    assert unbacked_screen_name("Tap 'Select Language'", known) is None
    assert unbacked_screen_name("Tap the Share button", known) is None
    # Words for no particular element, the platforms and language names name nothing.
    for plain in ("Tap the button to get the OTP", "They see the home screen", "Open Chrome"):
        assert unbacked_screen_name(plain, known) is None, plain
    assert unbacked_screen_name("Choose Telugu", known) is None
    assert unbacked_screen_name("Tap the Acme Ledger icon", known, skip=("Acme Ledger",)) is None


def test_a_label_in_a_call_languages_line_is_read_by_its_english_letters() -> None:
    lines = CASES["onboarding"]["native_lines"]
    known = "Tap Profile. Tap 'Select Language'."
    assert unbacked_screen_name(lines["invented"], known) == "Settings"
    assert unbacked_screen_name(lines["kept"], known) is None


def test_a_fix_is_flagged_only_where_nothing_gives_it() -> None:
    assert unbacked_fix("Close the browser tab and re-open the app", "") == "re-open"
    assert unbacked_fix("Tap Update App", "") == "Update App"
    assert unbacked_fix("Never clear the cache", "") is None
    assert unbacked_fix("Clear the cache", "If it is slow, clear the cache in Chrome.") is None


async def test_the_writers_rounds_repair_an_invented_path(monkeypatch: pytest.MonkeyPatch) -> None:
    case = CASES["onboarding"]
    context = _ctx("onboarding")
    draft = _draft("onboarding")
    found = checked(draft, context)
    for sid in case["invented"]:
        assert by_step(found, draft).get(sid), sid
    plan = plan_from_script(draft)
    asked: dict[str, StepAsk] = {}

    async def fake_step(ask: StepAsk, **_kw: Any) -> JsonAnswer[StepWords]:
        asked[ask.step.key] = ask
        stage = next(s for s in draft.stages if s.id == ask.step.key)
        procedure = tuple(ProcedureStep(action=a) for a in case["repaired"][stage.id])
        return JsonAnswer(
            value=StepWords(instruction=stage.instruction, procedure=procedure),
            capability=CAP,
            model="fake",
        )

    monkeypatch.setattr(script_writer, "write_step", fake_step)
    lint = writer_lint(context)
    targets = list(case["invented"])
    done = await script_writer._rounds(
        context,
        plan,
        draft,
        targets,
        clock.monotonic(),
        check=lambda s: unbacked_screen_problems(s, lint),
    )
    assert done.left == []
    # The step writer is shown the current script's actions for the same step up front.
    language = asked["language"]
    assert language.kept is not None and "Tap Profile" in language.kept[1]
    assert "Tap Profile" in step_request(language)
    assert any("current script gives" in p for p in language.problems)


# --- the device is asked once ---------------------------------------------------------------


@pytest.mark.parametrize("name", DEVICE_CASES)
@pytest.mark.parametrize("source", ["script", "outline", "owner"])
def test_an_ask_device_step_takes_the_device_steps_as_its_scenarios(name: str, source: str) -> None:
    device = CASES[name]["device"]
    plan = replace(plan_from_script(_draft(name)), source=source)
    before = plan.step(device["asking"])
    assert before is not None and asks_the_device(before)
    merged = device_scenarios(plan)
    asking = merged.step(device["asking"])
    assert asking is not None
    to = [w.to for w in asking.ways_out]
    assert to[: len(device["scenarios"])] == device["scenarios"]
    assert {"call_back"} <= set(to)
    for key in device["scenarios"]:
        side = merged.step(key)
        assert side is not None and side.side and side.number == asking.number
        assert side.otherwise == device["after"]
        # The hop from one device's path to the other's is gone.
        assert not any(w.to in device["scenarios"] for w in side.ways_out)
    after = merged.step(device["after"])
    assert after is not None and after.number == asking.number + 1
    assert device_order_problems(skeleton(merged)) == []
    # Before, every caller walked the first device's path.
    assert any("is one device's path" in p for p in device_order_problems(_draft(name)))


@pytest.mark.parametrize("name", DEVICE_CASES)
@pytest.mark.parametrize("source", ["outline", "owner"])
def test_the_writers_plan_shape_asks_the_device_once(name: str, source: str) -> None:
    device = CASES[name]["device"]
    plan = replace(plan_from_script(_draft(name)), source=source)
    out = shaped(_ctx(name), plan)
    choosers = [s.key for s in out.steps if {w.to for w in s.ways_out} >= set(device["scenarios"])]
    assert choosers == [device["asking"]]
    assert all(out.step(k).side for k in device["scenarios"])  # type: ignore[union-attr]
    assert device_order_problems(skeleton(out)) == []


def test_a_step_that_only_asks_for_a_number_is_not_a_device_question() -> None:
    plan = plan_from_script(_draft("onboarding"))
    step = replace(plan.steps[0], name="Ask for their mobile number", intent="Ask the number.")
    assert not asks_the_device(step)
    assert asks_the_device(replace(step, name="Ask device type"))


def test_a_hop_between_two_devices_scenarios_is_removed() -> None:
    draft = _draft("onboarding")
    stages = [
        s.model_copy(update={"step": 2}) if s.id in ("install-android", "install-iphone") else s
        for s in draft.stages
    ]
    script = draft.model_copy(update={"stages": stages})
    out = without_device_hops(script, {s.id for s in script.stages})
    android = out.stages[_index(out, "install-android")]
    assert android.branches == []
    # Pip's own steps only: an owner's kept step keeps its way out.
    assert without_device_hops(script, set()) == script


# --- a step reaches the finished state its task names ---------------------------------------


@pytest.mark.parametrize("name", BUSINESSES)
def test_an_outcome_that_names_a_point_on_the_way_becomes_the_finished_state(name: str) -> None:
    short = CASES[name]["short"]
    draft = _draft(name)
    at = _index(draft, short["stage"])
    stage = draft.stages[at]
    was = next(o.outcome for o in draft.step_outcomes if o.step == stage.step)
    assert finished_outcome(stage.name, was) == short["finished"]
    fixed = finished_outcomes(draft)
    now = next(o.outcome for o in fixed.step_outcomes if o.step == stage.step)
    assert now == short["finished"]
    problems = [p for p in unfinished_step_problems(fixed) if p.startswith(f"stages.{at}.")]
    assert problems and short["missing"] in problems[0]
    assert stage.procedure[-1].action in problems[0]
    # Its finished actions reach it.
    done = finished_outcomes(_draft(name, repaired=(short["stage"],)))
    assert not [p for p in unfinished_step_problems(done) if p.startswith(f"stages.{at}.")]


@pytest.mark.parametrize("name", BUSINESSES)
def test_the_plan_gives_the_step_writer_the_finished_state(name: str) -> None:
    short = CASES[name]["short"]
    plan = with_finished_plan_outcomes(plan_from_script(_draft(name)))
    step = plan.step(short["stage"])
    assert step is not None and step.outcome == short["finished"]


def test_an_outcome_the_owner_wrote_stays_theirs() -> None:
    short = CASES["onboarding"]["short"]
    draft = _draft("onboarding")
    plan = replace(plan_from_script(draft), source="owner")
    assert with_finished_plan_outcomes(plan) == plan
    theirs = {o.outcome for o in draft.step_outcomes}
    assert finished_outcomes(draft, owners=theirs) == draft
    assert finished_outcomes(draft) != draft
    assert short["finished"] not in theirs


def test_what_a_step_sets_out_to_do_and_when_it_is_done() -> None:
    assert task_of("Sign in with mobile") == "signed_in"
    assert task_of("Install on Android") == "installed"
    assert task_of("Add it to the phone") == "installed"
    assert task_of("Add Farm") == "saved"
    assert task_of("Choose language") is None
    assert finishes("They are signed in.", "Tap the button to get the OTP") is False
    assert finishes("They are signed in.", "Type the OTP from the message") is True
    assert finishes("They are signed in.", "Tap 'Verify'") is True
    # A check-in that only asks keeps its outcome; so does one that already finishes.
    assert finished_outcome("Install on Android", "They said whether it is installed.") is None
    assert finished_outcome("Sign In", "They are signed in.") is None


async def test_the_writers_rounds_finish_a_step_that_stopped_short(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    short = CASES["onboarding"]["short"]
    repaired = CASES["onboarding"]["repaired"]
    context = _ctx("onboarding")
    draft = finished_outcomes(_draft("onboarding"))
    plan = with_finished_plan_outcomes(plan_from_script(_draft("onboarding")))

    async def fake_step(ask: StepAsk, **_kw: Any) -> JsonAnswer[StepWords]:
        assert ask.step.outcome == short["finished"]
        assert f"Done when: {short['finished']}" in step_request(ask)
        assert any(short["missing"] in p for p in ask.problems)
        procedure = tuple(ProcedureStep(action=a) for a in repaired[ask.step.key])
        return JsonAnswer(
            value=StepWords(instruction="Help them sign in.", procedure=procedure),
            capability=CAP,
            model="fake",
        )

    monkeypatch.setattr(script_writer, "write_step", fake_step)
    done = await script_writer._rounds(
        context, plan, draft, [short["stage"]], clock.monotonic(), check=unfinished_step_problems
    )
    assert done.left == []


# --- how far they got is never asked ------------------------------------------------------


@pytest.mark.parametrize("name", BUSINESSES)
def test_how_far_the_call_got_is_judged_after_the_call_and_never_asked(name: str) -> None:
    progress = CASES[name]["progress"]
    assert whole_call_detail(progress["key"], progress["label"])
    assert call_level_detail(progress["key"], progress["label"])
    details = job_details(
        [progress, {"key": "preferred_language", "label": "Preferred language"}], core=()
    )
    assert progress["label"] in details.judged
    assert progress["label"] not in details.labels()
    assert not any(progress["label"] in p for p in unasked_problems(_draft(name), details.labels()))
    asked = _draft(name).model_copy(
        update={
            "stages": [
                s.model_copy(update={"collect": [progress["label"]]}) if i == 0 else s
                for i, s in enumerate(_draft(name).stages)
            ]
        }
    )
    out = without_judged_asks(asked, {s.id for s in asked.stages})
    assert out.stages[0].collect == []


def test_a_detail_that_only_shares_a_word_with_progress_is_still_asked() -> None:
    assert not whole_call_detail("", "How they got to know us")
    assert not whole_call_detail("", "Preferred delivery step")
