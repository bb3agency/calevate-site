"""The script writer's lines are true to the business and speakable (30 Nov 2026).

Founder's evidence, a Telugu app-onboarding campaign draft: a "Sign In" step told the farmer
to "enter the password" for an app that signs in by mobile number and OTP; action lines held
a markdown link with "www" and "https"; and six warnings were left "still to fix" that no
repair could clear. Golden lines for three businesses in three languages
(`fixtures/script_writer_spoken/cases.json`) show each rule finding its true case and not its
false one, and the writer's own repair receiving what it must fix.

FAILS IF: a step action or line naming a password, fee, branch or document no fact names is
not sent back to the writer; a stored line keeps markdown or a "www"/"https" address; the
practice and call checks disagree with the script check on markdown; "same ending" fires on
two lines that end on their own actions or on one step's own lines; a reaction opens a line
the writer stores; a "leave it out" textbook word survives the writer's parse; "two
devices" fires on one device's own browser; "several actions" fires on an instruction whose
step already lists its actions or on an action named with a colon.
"""

from __future__ import annotations

import json
import time
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from apps.api.agents import script_checks
from apps.api.agents.call_rules import reacted_line_problems, said_line_problem
from apps.api.agents.mistake_lints import formal_words_problems
from apps.api.agents.script_lint import (
    LintContext,
    markdown_problems,
    same_ending_problems,
    stacked_line,
    two_devices_problem,
    unbacked_thing_problems,
)
from apps.api.agents.script_plan import PlanStep
from apps.api.agents.turn_checks import reaction_lead, turn_problems, without_reaction
from apps.workers import script_writer, step_writer
from apps.workers.extraction import AssistCapability
from apps.workers.opening_line import WrittenOpening
from apps.workers.script_assist import JsonAnswer, ScriptBrief
from apps.workers.script_context import ScriptContext
from apps.workers.script_writer import (
    OwnersPart,
    WriteRequest,
    checked,
    owner_actions_kept,
    write_script,
)
from apps.workers.step_writer import STEP_INSTRUCTION, StepWords, parsed_step
from calevate_shared.call_script import (
    CallScript,
    ConversationStage,
    ProcedureStep,
    StepExamples,
)
from calevate_shared.opening_notices import SaidNotices
from calevate_shared.spoken_guard import markdown_in, said_as_read, spoken_swapped

CASES: dict[str, dict[str, Any]] = {
    case["id"]: case
    for case in json.loads(
        (Path(__file__).parent / "fixtures/script_writer_spoken/cases.json").read_text(
            encoding="utf-8"
        )
    )["businesses"]
}
TELUGU, HINDI, ENGLISH = (
    CASES["telugu_app_onboarding"],
    CASES["hindi_clinic"],
    CASES["english_shop"],
)


def _lint(case: dict[str, Any], **changes: Any) -> LintContext:
    base = LintContext(
        language=case["language"],
        facts=case["facts"],
        business_name=case["business_name"],
        agent_name=case["agent_name"],
    )
    return replace(base, **changes)


def _stage(sid: str, n: int, **kw: Any) -> ConversationStage:
    kw.setdefault("instruction", f"Step {n}.")
    return ConversationStage(id=sid, name=f"Step {n}", **kw)


def _lines_script(language: str, *steps: list[str], close: bool = True) -> CallScript:
    """One step per list, its lines as the step's example turns in `language`; a close after
    them, which `reacted_line` and the writer leave to its thanks."""
    stages = [
        _stage(f"s{n}", n, examples={language: StepExamples(turns=turns)})
        for n, turns in enumerate(steps, 1)
    ]
    if close:
        stages.append(_stage("close", len(stages) + 1, instruction="Thank them and end."))
    return CallScript(schema_version=2, stages=stages)


def _invented_script(case: dict[str, Any], item: dict[str, Any]) -> tuple[CallScript, str]:
    language = case["language"]
    if "action" in item:
        stage = _stage(
            "sign_in",
            1,
            instruction="Help them sign in.",
            procedure=[ProcedureStep(action=item["action"])],
        )
        return CallScript(schema_version=2, stages=[stage]), "stages.0.procedure.0.action"
    script = _lines_script(language, [item["line"]], close=False)
    return script, f"stages.0.examples.{language}.turns.0"


# --- 1. a thing no fact names -------------------------------------------------------------

INVENTED = [(case, item) for case in CASES.values() for item in case["invented"]]


@pytest.mark.parametrize(
    ("case", "item"), INVENTED, ids=[f"{c['id']}-{i['thing']}" for c, i in INVENTED]
)
def test_a_thing_no_fact_names_is_found_where_it_is_said(
    case: dict[str, Any], item: dict[str, Any]
) -> None:
    script, path = _invented_script(case, item)
    found = unbacked_thing_problems(script, _lint(case))
    assert [p.partition(": ")[0] for p in found] == [path]
    assert f"names {item['thing']}" in found[0]


@pytest.mark.parametrize("case", CASES.values(), ids=list(CASES))
def test_a_thing_the_facts_name_is_not_found(case: dict[str, Any]) -> None:
    for line in case["grounded"]:
        script = _lines_script(case["language"], [line], close=False)
        assert unbacked_thing_problems(script, _lint(case)) == [], line


def test_a_fee_is_backed_by_a_price_the_facts_give() -> None:
    backed = HINDI["backed_fee"]
    script = _lines_script("hi-IN", [backed["line"]], close=False)
    assert unbacked_thing_problems(script, _lint(HINDI))
    assert unbacked_thing_problems(script, _lint(HINDI, facts=backed["facts"])) == []


def test_a_thing_the_owner_wrote_is_theirs() -> None:
    item = TELUGU["invented"][0]
    script, _path = _invented_script(TELUGU, item)
    owner = "Sign in: tap the icon, then enter the password they set."
    assert unbacked_thing_problems(script, _lint(TELUGU, owner_text=owner)) == []


def test_a_guard_against_the_thing_claims_nothing() -> None:
    guard = "Have them upload the photo. Never ask for a PIN, password or OTP."
    stage = _stage("upload", 1, instruction=guard)
    script = CallScript(schema_version=2, stages=[stage])
    assert unbacked_thing_problems(script, _lint(HINDI)) == []


def test_the_business_name_names_no_thing() -> None:
    script = _lines_script("en-IN", ["Welcome to Pin Point Opticals."], close=False)
    assert unbacked_thing_problems(script, _lint(ENGLISH))
    assert unbacked_thing_problems(script, _lint(ENGLISH, business_name="Pin Point Opticals")) == []


def _context(case: dict[str, Any], **changes: Any) -> ScriptContext:
    base = ScriptContext(
        tenant_id=uuid4(),
        kind="campaign",
        holder_id=uuid4(),
        agent_id=uuid4(),
        brief=ScriptBrief(
            business_name=case["business_name"],
            agent_name=case["agent_name"],
            direction="inbound",
            language=case["language"],
            facts=(case["facts"],),
        ),
        main_task="Help callers with the app and their orders.",
        saved=None,
        asked_from=None,
    )
    return replace(base, **changes)


@pytest.mark.parametrize(
    ("case", "item"), INVENTED, ids=[f"{c['id']}-{i['thing']}" for c, i in INVENTED]
)
def test_the_writer_is_sent_back_what_it_invented(
    case: dict[str, Any], item: dict[str, Any]
) -> None:
    script, path = _invented_script(case, item)
    found = [p for p in checked(script, _context(case)) if item["thing"] in p]
    assert [p.partition(": ")[0] for p in found] == [path]
    # A step it is sent back for is rewritten with the finding (`_rounds` groups by step).
    assert script_writer.by_step(found, script) == {script.stages[0].id: found}


# --- 2. markdown and web addresses --------------------------------------------------------

MARKDOWN = [(case, pair) for case in CASES.values() for pair in case["markdown"]]


@pytest.mark.parametrize(("case", "pair"), MARKDOWN, ids=[f"{c['id']}" for c, _p in MARKDOWN])
def test_a_line_is_stored_as_it_is_read(case: dict[str, Any], pair: list[str]) -> None:
    written, said = pair
    assert said_as_read(written) == said
    assert markdown_in(written) is not None
    assert markdown_in(said) is None
    assert said_as_read(said) == said


@pytest.mark.parametrize(("case", "pair"), MARKDOWN, ids=[f"{c['id']}" for c, _p in MARKDOWN])
def test_every_check_of_a_said_line_names_the_markdown(
    case: dict[str, Any], pair: list[str]
) -> None:
    written, said = pair
    language = case["language"]
    script = _lines_script(language, [written])
    path = f"stages.0.examples.{language}.turns.0"
    assert any(p.startswith(path) for p in markdown_problems(script))
    assert any(f.path == path for f in script_checks.run(script, _lint(case), ids=["markdown"]))
    assert any(p.startswith(path) for p in script_checks.writer_findings(script, _lint(case)))
    # A stored line is the owner's: the healer never rewrites it for this.
    assert not any("mark by mark" in p for p in script_checks.repairs(script, _lint(case)))
    assert said_line_problem("line", written) is not None
    assert any(p.kind == "symbols" for p in turn_problems(written, language=language))
    clean = _lines_script(language, [said])
    assert markdown_problems(clean) == []
    assert said_line_problem("line", said) is None


def _raw_step(language: str, turns: list[str], *, actions: tuple[str, ...] = ()) -> dict[str, Any]:
    return {
        "instruction": "Help them [open the site](https://www.example.com).",
        "procedure": [{"action": a, "wait_for": ""} for a in actions],
        "examples": {
            language: {"turns": turns, "confused": turns[0], "stuck": turns[1], "busy": ""}
        },
        "qa": [],
    }


@pytest.mark.parametrize("case", [TELUGU, ENGLISH], ids=["te", "en"])
def test_the_writer_stores_its_lines_clean(case: dict[str, Any]) -> None:
    language = case["language"]
    written, said = case["markdown"][0]
    reaction = case["reaction"]
    turns = [written, reaction["true"], case["grounded"][-1]]
    raw = _raw_step(language, turns, actions=("Okay, tap **Cart**",))
    words = parsed_step(raw, languages=(language,), first=False, close=False)
    stored = words.examples[language]
    # The spoken-style swaps run on the same lines (`spoken_swapped`).
    expected = [spoken_swapped(line, language) for line in (said, reaction["stripped"])]
    assert stored.turns == [*expected, spoken_swapped(case["grounded"][-1], language)]
    assert stored.confused == expected[0]
    assert words.instruction == "Help them open the site."
    assert [p.action for p in words.procedure] == ["Tap Cart"]
    for line in (*stored.turns, stored.confused, stored.stuck):
        assert markdown_in(line) is None and reaction_lead(line) is None
    # The close keeps its thanks: the reaction rule leaves the last step alone.
    closing = parsed_step(raw, languages=(language,), first=False, close=True)
    assert closing.examples[language].turns[1] == reaction["true"]


def test_the_frame_and_parts_are_stored_clean() -> None:
    frame = step_writer.parsed_frame(
        {
            "identity": "Helps callers order from **FreshMart**.",
            "goal": "They place an order.",
            "business_line": "A grocery at www.freshmart.in.",
            "outbound_purpose": "",
            "ending": "Thank them.",
            "objections": [{"objection": "Too far", "response": "Order at `freshmart.in`."}],
        },
        placed=False,
    )
    assert frame.identity == "Helps callers order from FreshMart."
    assert frame.business_line == "A grocery at freshmart.in."
    assert frame.objections[0].response == "Order at freshmart.in."
    parts = step_writer.parsed_parts(
        {"parts": [{"path": "goal", "text": "Visit https://www.freshmart.in/ now."}]}, ["goal"]
    )
    assert parts == {"goal": "Visit freshmart.in now."}


# --- 3. the same ending -------------------------------------------------------------------


@pytest.mark.parametrize("case", CASES.values(), ids=list(CASES))
def test_a_copied_tag_across_steps_is_found(case: dict[str, Any]) -> None:
    first, second = case["same_ending"]["true"]
    script = _lines_script(case["language"], [first], [second])
    assert {p.partition(": ")[0] for p in same_ending_problems(script)} == {
        f"stages.1.examples.{case['language']}.turns.0"
    }


@pytest.mark.parametrize("case", [TELUGU, HINDI], ids=["te", "hi"])
def test_two_steps_ending_on_their_own_actions_share_only_grammar(case: dict[str, Any]) -> None:
    first, second = case["same_ending"]["false_action"]
    assert same_ending_problems(_lines_script(case["language"], [first], [second])) == []


@pytest.mark.parametrize("case", [TELUGU, ENGLISH], ids=["te", "en"])
def test_one_steps_own_lines_may_end_alike(case: dict[str, Any]) -> None:
    turns = case["same_ending"]["false_same_step"]
    language = case["language"]
    assert same_ending_problems(_lines_script(language, turns)) == []
    # The same two lines in two steps are the tag the agent copies.
    assert same_ending_problems(_lines_script(language, [turns[0]], [turns[1]]))


# --- 4. a reaction first ------------------------------------------------------------------


@pytest.mark.parametrize("case", [TELUGU, ENGLISH], ids=["te", "en"])
def test_a_line_that_opens_with_a_reaction_is_found_and_the_writer_drops_it(
    case: dict[str, Any],
) -> None:
    reaction = case["reaction"]
    language = case["language"]
    script = _lines_script(language, [reaction["true"]], [reaction["false"]])
    assert [p.partition(": ")[0] for p in reacted_line_problems(script)] == [
        f"stages.0.examples.{language}.turns.0"
    ]
    assert without_reaction(reaction["true"]) == reaction["stripped"]
    assert without_reaction(reaction["false"]) == reaction["false"]


# --- 5. textbook words --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("case", "pair"),
    [(c, p) for c in (TELUGU, HINDI) for p in c["formal"]],
    ids=["te-leave-out", "te-registered", "hi-leave-out"],
)
def test_a_textbook_word_the_list_lets_go_is_dropped_or_swapped(
    case: dict[str, Any], pair: list[str]
) -> None:
    written, said = pair
    language = case["language"]
    assert formal_words_problems(_lines_script(language, [written]), _lint(case))
    assert spoken_swapped(written, language) == said
    assert formal_words_problems(_lines_script(language, [said]), _lint(case)) == []


# --- 6. two devices -----------------------------------------------------------------------


@pytest.mark.parametrize("case", [TELUGU, ENGLISH], ids=["te", "en"])
def test_two_devices_is_two_platforms_or_two_browsers(case: dict[str, Any]) -> None:
    lines = case["two_devices"]
    assert two_devices_problem("x", lines["true"]) is not None
    assert two_devices_problem("x", lines["false"]) is None


# --- 7. several actions -------------------------------------------------------------------


def _several(stage: ConversationStage) -> list[str]:
    script = CallScript(schema_version=2, stages=[stage])
    return [f.path for f in script_checks.run(script, _lint(ENGLISH), ids=["several_actions"])]


def test_an_instruction_is_judged_only_where_no_list_holds_its_actions() -> None:
    stacked = ENGLISH["stacked"]
    bare = _stage("order", 1, instruction=stacked["instruction"])
    assert _several(bare) == ["stages.0.instruction"]
    listed = bare.model_copy(
        update={"procedure": [ProcedureStep(action=a) for a in stacked["actions"]]}
    )
    assert _several(listed) == []


def test_an_action_named_with_a_colon_is_one_action() -> None:
    stacked = ENGLISH["stacked"]
    assert not stacked_line(stacked["labelled_action"])
    assert stacked_line(stacked["true_action"])


def test_an_owner_action_that_joins_two_is_laid_as_two() -> None:
    part = OwnersPart(
        text='Android:\n1. Open "Chrome".\n2. Type www.rytukhata.com and open it.\n'
        '3. Tap "Add to Home screen", then tap "Add".'
    )
    step = PlanStep(key="android", name="Add it on Android", intent="", number=3)
    words = owner_actions_kept(step, part, StepWords(instruction="Add the app on Android."))
    actions = [p.action for p in words.procedure]
    assert actions == [
        'Open "Chrome"',
        "Type rytukhata.com",
        "Open it",
        'Tap "Add to Home screen"',
        'Tap "Add"',
    ]
    assert not any(stacked_line(a) for a in actions)


# --- 8. the writer, end to end ------------------------------------------------------------


async def test_the_writer_repairs_what_it_invented_and_stores_clean_lines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A model that invents a password and writes markdown and a reaction: the stored lines
    are clean as parsed, and the step goes back once with the invented password named."""
    case = ENGLISH
    language = case["language"]
    asked_again: list[str] = []

    def step_raw(description: str) -> dict[str, Any]:
        again = "Write the step again" in description
        if again:
            asked_again.append(description)
        action = "Enter the OTP sent by SMS" if again else "Enter your password on the screen"
        return {
            "instruction": "Help them sign in to the app.",
            "procedure": [{"action": action, "wait_for": "They are signed in."}],
            "examples": {
                language: {
                    "turns": [
                        f"Okay, {action.lower()}.",
                        f"Now {action.lower()} at [www.freshmart.in](https://www.freshmart.in).",
                        f"Please {action.lower()} on **the screen**.",
                    ],
                    "confused": f"{action}.",
                    "stuck": f"Look for the box, then {action.lower()}.",
                    "busy": "",
                }
            },
            "qa": [],
        }

    async def model(description: str, instruction: str, **kw: Any) -> JsonAnswer[Any]:
        if instruction == STEP_INSTRUCTION:
            raw = step_raw(description)
        elif instruction == step_writer.FRAME_INSTRUCTION:
            raw = {
                "identity": "Helps FreshMart customers.",
                "goal": "They order.",
                "business_line": "A grocery on MG Road.",
                "outbound_purpose": "",
                "ending": "Thank them.",
                "objections": [],
            }
        else:
            raw = {"steps": [], "parts": []}
        return JsonAnswer(
            value=kw["parse"](raw), capability=AssistCapability(available=True), model="fake"
        )

    async def opening(_brief: ScriptBrief, **_kw: Any) -> JsonAnswer[WrittenOpening]:
        return JsonAnswer(
            value=WrittenOpening(
                line="FreshMart, this is Riya. How can I help?", said=SaidNotices()
            ),
            capability=AssistCapability(available=True),
            model="fake",
        )

    monkeypatch.setattr(step_writer, "ask_json", model)
    monkeypatch.setattr(script_writer, "ask_json", model)
    monkeypatch.setattr(script_writer, "write_opening", opening)
    result = await write_script(WriteRequest("whole", _context(case), time.monotonic()))
    assert asked_again, "a step naming a password was never sent back"
    assert "names a password" in asked_again[0]
    script = result.script
    dumped = json.dumps(script.model_dump(mode="json"))
    assert "password" not in dumped.casefold()
    assert "www." not in dumped and "https" not in dumped and "**" not in dumped
    for stage in script.stages[:-1]:
        for ex in stage.examples.values():
            for line in (*ex.turns, ex.confused, ex.stuck):
                assert reaction_lead(line) is None, line
