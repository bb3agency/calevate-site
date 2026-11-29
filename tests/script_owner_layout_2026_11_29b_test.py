"""The owner's corrected request after the production call of 29 Nov 2026 (08:25 IST), pasted
whole (`fixtures/owner_layouts/rytu_khata_2026_11_29b.txt`). On that call the agent took a
bare "next" as the page being open, skipped the "forgot" answer, never asked whether the icon
was already on the phone, dropped the OTP, the "Expenses" and "Add Expense" taps and "choose
the farm", said a whole sale in one turn, chose Telugu for the caller, guessed two places for
one button, and the call page named a step "Add it to the". Each mechanism is run on this
request at the reading, plan and compile levels, and the readers on an unrelated business too.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from apps.api.agents.owner_plan import owner_plan
from apps.api.agents.owner_plan_shapes import (
    WHY_KEY,
    adoption_reason_field,
    owner_reason_answers,
    owner_reasons,
    reason_choice,
    why_intent,
    with_owner_routes,
)
from apps.api.agents.owner_plan_text import (
    checkpoint_points,
    every_step_rules,
    laid_out,
    owner_routes,
    owner_sections,
    owner_steps,
    part_for,
    stuck_rules,
    with_points,
)
from apps.api.agents.script_plan import PlanStep, ScriptPlan, WayOut
from apps.workers import script_writer, step_writer
from apps.workers.campaign_script_ask import step_name, task_steps_text
from apps.workers.extraction import AssistCapability
from apps.workers.opening_line import WrittenOpening
from apps.workers.script_assist import JsonAnswer, ScriptBrief
from apps.workers.script_context import ScriptContext
from apps.workers.script_writer import (
    ANSWER_FIRST,
    OUTLINE_INSTRUCTION,
    OwnersPart,
    WriteRequest,
    owner_actions_kept,
    owner_cases_kept,
    owner_lead_kept,
    write_script,
)
from apps.workers.step_writer import (
    FRAME_INSTRUCTION,
    OWNER_ACTIONS_NOTE,
    PARTS_INSTRUCTION,
    STEP_INSTRUCTION,
    StepWords,
)
from calevate_shared.call_script import (
    CHECK_WAIT_LEAD,
    STAGE_DETAIL_MAX,
    CallScript,
    ConversationStage,
    ProcedureStep,
    StepExamples,
    checked_for,
    compile_call_script,
    native_steps,
)
from calevate_shared.opening_notices import SaidNotices

TE = "te-IN"
PASTED = (
    Path(__file__).parent / "fixtures" / "owner_layouts" / "rytu_khata_2026_11_29b.txt"
).read_text(encoding="utf-8")
KEPT = laid_out(PASTED)
SECTIONS = owner_sections(KEPT)
POINTS = checkpoint_points(KEPT)
STUCK = tuple(c for c in stuck_rules(KEPT) if "find" in c[0].casefold())
TURNS = {TE: StepExamples(turns=["ఇప్పుడు చూద్దాం.", "సరే అండి.", "ఒక్క నిమిషం."])}


def _part(name: str, device: str | None = None) -> str:
    return part_for(SECTIONS, name, device=device)


def _actions(name: str, device: str | None = None) -> list[tuple[str, str]]:
    steps = with_points(name, owner_steps(_part(name, device)), POINTS)
    return [(a.action, a.check) for a in steps.actions]


def _step(key: str, name: str, number: int = 3, **kw: Any) -> PlanStep:
    return PlanStep(key=key, name=name, intent=f"Do {name}.", number=number, **kw)


def _stage(step: PlanStep, words: StepWords) -> ConversationStage:
    return ConversationStage(
        id=step.key,
        name=step.name,
        instruction=words.instruction,
        procedure=list(words.procedure),
        examples=words.examples,
        qa=list(words.qa),
    )


def _laid(name: str, *, device: str | None = None, aim: str = "Guide them through it.") -> Any:
    step = _step(re.sub(r"\W+", "-", name.casefold()).strip("-"), name)
    part = OwnersPart(_part(name, device), POINTS, STUCK)
    words = StepWords(
        instruction=aim,
        procedure=(ProcedureStep(action='Tap "Telugu"', wait_for="The app is in Telugu"),),
        examples=TURNS,
    )
    return step, owner_actions_kept(step, part, words)


# --- 4: every action the owner wrote is its own entry, in order ---------------------------


def test_sign_in_is_three_entries_with_the_otp_its_own() -> None:
    assert [a for a, _c in _actions("Sign in")] == [
        "Tap the Rytu Khata icon",
        "Type their mobile number",
        "Type the OTP from the message",
    ]


def test_the_expense_and_the_sale_are_five_entries_each_with_button_names_kept() -> None:
    assert [a for a, _c in _actions("First expense")] == [
        'Tap "Expenses"',
        'Tap "Add Expense"',
        "Type the amount",
        "Choose the farm",
        'Tap "Save"',
    ]
    assert [a for a, _c in _actions("First sale")] == [
        'Tap "Sales"',
        "Tap the plus button",
        "Type the amount",
        "Choose the farm",
        'Tap "Save"',
    ]
    # A step named for both sub-steps, where the outline had no room for two, does all ten.
    assert len(_actions("First expense and sale")) == 10


def test_each_phone_path_keeps_every_action_and_only_its_own() -> None:
    android = [a for a, _c in _actions("Add it to the phone on Android", "android")]
    assert android == [
        'Open "Chrome"',
        "Type rytukhata.com and open it",
        "Tap the three dots at the top right",
        'Tap "Add to Home screen" or "Install app"',
        'Tap "Add" or "Install"',
    ]
    ios = [a for a, _c in _actions("Add it to the phone on iPhone", "ios")]
    assert ios[0] == 'Open "Safari"' and len(ios) == 5
    # The step asking which phone lays neither path as its own actions.
    assert owner_steps(_part("Add it to the phone")).actions == ()


# --- 1: checkpoints on exactly the owner's five points --------------------------------------


def test_the_checkpoints_are_on_exactly_the_owners_points() -> None:
    checked = {
        name: [(a, c) for a, c in _actions(name, device) if c]
        for name, device in (
            ("Add it to the phone on Android", "android"),
            ("Sign in", None),
            ("Language", None),
            ("Add a farm", None),
            ("First expense", None),
            ("First sale", None),
            ("Dashboard", None),
        )
    }
    assert checked["Add it to the phone on Android"] == [
        ("Type rytukhata.com and open it", "the Rytu Khata page is open"),
        ('Tap "Add" or "Install"', "the Rytu Khata icon on their home screen"),
    ]
    assert checked["Sign in"] == [("Type the OTP from the message", "what they see once signed in")]
    assert checked["Add a farm"] == [('Tap "Save"', "the farm in the list")]
    assert checked["Dashboard"] == [('Tap "Dashboard"', "the total they see")]
    # Every other tap keeps no check: not every action is a checkpoint.
    assert checked["Language"] == checked["First expense"] == checked["First sale"] == []
    assert POINTS[-1] == "the dashboard total"


def test_a_point_listed_once_lands_on_its_sub_steps_last_action() -> None:
    request = (
        "STEPS:\nAt these points ask what they see: they are signed in, the dashboard total.\n"
        '1. Sign in: tap "Login"; type the PIN.\n2. Dashboard: tap "Home".'
    )
    sections = owner_sections(request + "\nNEVER: share data.")
    points = checkpoint_points(request)
    signed = with_points("Sign in", owner_steps(part_for(sections, "Sign in")), points)
    assert [(a.action, a.check) for a in signed.actions] == [
        ('Tap "Login"', ""),
        ("Type the PIN", "they are signed in"),
    ]


def test_the_engine_step_says_ask_what_they_see_only_on_its_checkpoints() -> None:
    step, words = _laid("Add it to the phone on Android", device="android")
    wait = [p.wait_for for p in words.procedure]
    # "Type rytukhata.com and open it" is laid as two turns; the checkpoint is the second's.
    assert wait[2] == f"{CHECK_WAIT_LEAD}the Rytu Khata page is open"
    assert [bool(checked_for(w)) for w in wait] == [False, False, True, False, False, True]
    script = CallScript(schema_version=2, stages=[_stage(step, words)])
    [native] = native_steps(script, languages=(TE,))
    assert len(native.detail) <= STAGE_DETAIL_MAX
    assert native.detail.count("Ask what they see") == 2
    assert "go on only when they describe the Rytu Khata page is open" in native.detail
    assert 'never on a bare "ok" or "done"' in native.detail
    assert '"OK" to a thing to do is not done' not in native.detail
    for action in ('Open "Chrome"', "Tap the three dots", 'Tap "Add" or "Install"'):
        assert action in native.detail
    # The model's own "Tap Telugu" is not this step's list.
    assert "Telugu" not in native.detail


def test_a_step_with_no_checkpoint_compiles_as_before() -> None:
    stage = ConversationStage(
        id="install",
        name="Install",
        instruction="Help them install it.",
        procedure=[ProcedureStep(action="Open Chrome", wait_for="It is open")],
        examples=TURNS,
    )
    [native] = native_steps(CallScript(schema_version=2, stages=[stage]), languages=(TE,))
    assert "One a turn, never two, then stop: 1. Open Chrome. Done when: It is open." in (
        native.detail
    )


# --- 2: the reasons, each with its answer, said before moving on ----------------------------


def test_the_why_step_carries_every_reason_its_answer_and_the_owners_lead() -> None:
    part = _part("Why not yet")
    words = owner_lead_kept(part, owner_cases_kept(part, StepWords(instruction="Ask why.")))
    assert words.instruction.startswith("Ask one open question only")
    assert "Do not suggest a reason." in words.instruction
    assert "before moving on" in words.instruction
    assert "Ask whether the Rytu Khata icon is already on their phone's home screen" in (
        words.instruction
    )
    answers = dict(owner_reason_answers(KEPT))
    assert len(answers) == 4
    given = {q.question: q.answer for q in words.qa}
    for reason, answer in answers.items():
        assert given[reason] == answer
    assert given["They forgot about it"].startswith("remind them in one sentence what it does")
    # The yes/no ways are ways out, not answers.
    assert not any(q.question.startswith(("Yes", "No")) for q in words.qa)
    step = _step(WHY_KEY, "Why not yet", number=2)
    script = CallScript(schema_version=2, stages=[_stage(step, words)])
    [native] = native_steps(script, languages=(TE,))
    assert "Do not suggest a reason." in native.detail and "before moving on" in native.detail
    body = compile_call_script(script, languages=(TE,))
    assert "Caller: They forgot about it\nYou: remind them in one sentence" in body


def test_the_reason_detail_offers_short_labels_and_the_step_keeps_the_sentences() -> None:
    field = adoption_reason_field(KEPT)
    assert field.enum_values == [
        "Forgot",
        "Don't understand what it does",
        "Didn't know how to start",
        "Couldn't find it",
        "Other",
    ]
    assert reason_choice("The customer did not get the email, so never logged in") == (
        "Didn't get the email"
    )
    reasons = owner_reasons(KEPT)
    assert reasons[-1].startswith("They looked for it in the Play Store")
    assert f'"{reasons[-1]}"' in why_intent(reasons, owner_reason_answers(KEPT))


def test_answer_first_is_added_where_the_owner_did_not_say_it() -> None:
    part = (
        "One open question about why.\n- forgot -> say the doctor asked to see them\n"
        "- busy -> say Saturdays are open"
    )
    words = owner_lead_kept(part, StepWords(instruction="Ask why."))
    assert words.instruction == f"One open question about why. {ANSWER_FIRST}"


# --- 3: the owner's branches survive ---------------------------------------------------------


def test_the_icon_question_routes_to_first_entry_or_adding_it() -> None:
    routes = owner_routes(_part("Why not yet"))
    assert [to for _w, to in routes] == ["First entry", "Add it to the phone"]
    assert routes[1][0].startswith("No, or not sure (asked whether the Rytu Khata icon")
    plan = ScriptPlan(
        steps=(
            _step("check-usage", "Check usage", 1),
            _step(WHY_KEY, "Why not yet", 2),
            _step("add-it-to-the-phone", "Add it to the phone", 3),
            _step("first-entry", "First entry", 4),
            _step("close", "Close", 5),
        ),
        source="outline",
    )
    why = with_owner_routes(plan, KEPT).step(WHY_KEY)
    assert why is not None
    assert [w.to for w in why.ways_out] == ["first-entry", "add-it-to-the-phone"]
    # A way the outline already has is not added twice; the owner's own plan is untouched.
    held = ScriptPlan(
        steps=tuple(
            s
            if s.key != WHY_KEY
            else _step(WHY_KEY, "Why not yet", 2, ways_out=(WayOut("Has it", "first-entry"),))
            for s in plan.steps
        ),
        source="outline",
    )
    again = with_owner_routes(held, KEPT).step(WHY_KEY)
    assert again is not None and [w.to for w in again.ways_out] == [
        "first-entry",
        "add-it-to-the-phone",
    ]
    assert with_owner_routes(ScriptPlan(steps=plan.steps, source="owner"), KEPT) == ScriptPlan(
        steps=plan.steps, source="owner"
    )


# --- 5: the caller's choice is never made for them -------------------------------------------


def test_the_language_is_asked_and_changing_it_later_reaches_the_step() -> None:
    step, words = _laid("Language")
    assert [p.action for p in words.procedure] == [
        "Ask whether they want the app in Telugu or English",
        'Tap "Profile"',
        'Tap "Select Language"',
        "Choose the language they said",
    ]
    assert "If they later want the other language, take them back" in words.instruction
    [native] = native_steps(CallScript(schema_version=2, stages=[_stage(step, words)]))
    assert "Choose the language they said" in native.detail
    assert '"Telugu"' not in native.detail


# --- 6: never guess where a button is, on every step the person acts in ---------------------


@pytest.mark.parametrize(
    ("name", "device"),
    [
        ("Add it to the phone on Android", "android"),
        ("Sign in", None),
        ("Language", None),
        ("Add a farm", None),
        ("First expense", None),
        ("First sale", None),
        ("Dashboard", None),
    ],
)
def test_every_acting_step_carries_never_guess_where_a_button_is(
    name: str, device: str | None
) -> None:
    step, words = _laid(name, device=device)
    script = CallScript(schema_version=2, stages=[_stage(step, words)])
    [native] = native_steps(script, languages=(TE,))
    body = compile_call_script(script, languages=(TE,))
    assert "never guess where it is" in native.detail or (
        "Caller: Can't find a button\nYou: never guess where it is" in body
    )
    # The actions stay in the step the engine reads, checkpoints included.
    assert words.procedure[0].action in native.detail


def test_the_stuck_part_binds_every_steps_writer() -> None:
    assert "IF THEY GET STUCK OR STOP: - Can't find a button" in every_step_rules(SECTIONS)
    assert STUCK[0][1].startswith("never guess where it is")


# --- 7: step names are whole -------------------------------------------------------------------


def test_a_five_word_name_is_kept_whole_and_its_way_in_still_matches() -> None:
    assert step_name("Add it to the phone") == "Add it to the phone"
    # Cut past eight words, never on a dangling "for the".
    assert step_name("Tell them about the free khata for the farm today") == (
        "Tell them about the free khata"
    )
    text = task_steps_text(
        {
            "steps": [
                {
                    "name": "Why not yet",
                    "does": "Ask why",
                    "outcome": "They said why",
                    "ways_out": [{"when": "No icon", "to": "Add it to the phone"}],
                },
                {
                    "name": "Add it to the phone",
                    "does": "Guide them",
                    "outcome": "The icon is there",
                    "ways_out": [],
                },
            ]
        }
    )
    assert text is not None
    plan = owner_plan(text)
    assert plan is not None
    assert [s.name for s in plan.steps] == ["Why not yet", "Add it to the phone"]
    assert plan.steps[0].branches[0].goes_to == "Add it to the phone"


# --- an unrelated business reads the same way ------------------------------------------------


def test_a_school_portal_layout_reads_its_actions_and_checkpoint() -> None:
    request = (
        "WHO WE CALL: parents of new students.\n"
        "PAY THE FEES:\n"
        '1. Log in: open "School Portal"; then type the student ID; then type the PIN. '
        "Ask what they see; go on only when they say the Fees page is open.\n"
        '2. Pay: tap "Fees"; choose the term; tap "Pay now". Each is its own turn.\n'
        "NEVER: name another student."
    )
    sections = owner_sections(laid_out(request))
    log_in = owner_steps(part_for(sections, "Log in"))
    assert [(a.action, a.check) for a in log_in.actions] == [
        ('Open "School Portal"', ""),
        ("Type the student ID", ""),
        ("Type the PIN", "the Fees page is open"),
    ]
    pay = owner_steps(part_for(sections, "Pay"))
    assert [a.action for a in pay.actions] == ['Tap "Fees"', "Choose the term", 'Tap "Pay now"']


# --- the whole writer on this request ---------------------------------------------------------

_OUTLINE = {
    "steps": [
        {
            "name": "Check usage",
            "does": "First say we check whether they have started using Rytu Khata, then ask",
            "outcome": "They said whether they use it",
            "ways_out": [
                {"when": "They use it already", "to": "How it is going"},
                {"when": "Not using it", "to": "Why not yet"},
            ],
            "tasks": [],
        },
        {
            "name": "How it is going",
            "does": "Ask how it is going and help with one trouble",
            "outcome": "They said how it is going",
            "ways_out": [],
            "tasks": [],
        },
        {
            "name": "Why not yet",
            "does": "Ask why they have not started",
            "outcome": "They said why",
            "ways_out": [],
            "tasks": [],
        },
        {
            "name": "Add it to the phone",
            "does": "Ask Android or iPhone, then give only that phone's steps to add it",
            "outcome": "The icon is on the home screen",
            "ways_out": [],
            "tasks": [],
        },
        {
            "name": "First entry",
            "does": "Ask them to open it and go on from where they are",
            "outcome": "It is open",
            "ways_out": [],
            "tasks": [],
        },
        {
            "name": "Sign in",
            "does": "Guide them to sign in",
            "outcome": "They are signed in",
            "ways_out": [],
            "tasks": [],
        },
        {
            "name": "Language",
            "does": "Guide them to set the language",
            "outcome": "The language is set",
            "ways_out": [],
            "tasks": [],
        },
        {
            "name": "Add a farm",
            "does": "Guide them to add a farm",
            "outcome": "The farm is saved",
            "ways_out": [],
            "tasks": [],
        },
        {
            "name": "First expense and sale",
            "does": "Guide them to note an expense, then a sale",
            "outcome": "Both are saved",
            "ways_out": [],
            "tasks": [],
        },
        {
            "name": "Dashboard",
            "does": "Have them open the dashboard and tell the total, then thank them",
            "outcome": "They said the total",
            "ways_out": [],
            "tasks": [],
        },
    ]
}


def _step_answer(description: str) -> dict[str, Any]:
    procedure = []
    if 'THIS STEP: "Language"' in description:
        procedure = [{"action": 'Tap "Telugu"', "wait_for": "The app shows Telugu"}]
    return {
        "instruction": "Guide them through this step.",
        "procedure": procedure,
        "examples": {
            TE: {
                "turns": ["సరే అండి, చూద్దాం.", "ఇప్పుడు మొదలుపెడదాం.", "ఒక్క నిమిషం అండి."],
                "confused": "",
                "stuck": "",
                "busy": "",
            }
        },
        "qa": [],
    }


async def test_the_whole_request_is_written_and_compiled_to_the_owners_layout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[tuple[str, str]] = []

    async def model(description: str, instruction: str, **kw: Any) -> JsonAnswer[Any]:
        asked.append((instruction, description))
        if instruction == OUTLINE_INSTRUCTION:
            raw: dict[str, Any] = _OUTLINE
        elif instruction == STEP_INSTRUCTION:
            raw = _step_answer(description)
        elif instruction == FRAME_INSTRUCTION:
            raw = {
                "identity": "Helps farmers start Rytu Khata.",
                "goal": "They use Rytu Khata.",
                "business_line": "Rytu Khata is a farm accounts app.",
                "outbound_purpose": "We are checking whether you have started using Rytu Khata.",
                "ending": "Thank them and say goodbye.",
                "objections": [],
            }
        elif instruction == PARTS_INSTRUCTION:
            paths = re.findall(r"^([\w.]+): ", description, re.MULTILINE)
            raw = {"parts": [{"path": p, "text": "Fixed."} for p in paths]}
        else:
            raw = {"steps": []}
        return JsonAnswer(
            value=kw["parse"](raw), capability=AssistCapability(available=True), model="fake"
        )

    async def opening(_brief: ScriptBrief, **_kw: Any) -> JsonAnswer[WrittenOpening]:
        line = (
            "{{lead_name}} గారు, Guntur లోని Rytu Khata నుండి Varsha మాట్లాడుతున్నాను. మీరు Rytu "
            "Khata లో నమోదు చేసుకున్నారు. ఇప్పుడు మాట్లాడటానికి వీలుగా ఉందా?"
        )
        return JsonAnswer(
            value=WrittenOpening(line=line, said=SaidNotices()),
            capability=AssistCapability(available=True),
            model="fake",
        )

    for module in (step_writer, script_writer):
        monkeypatch.setattr(module, "ask_json", model)
    monkeypatch.setattr(script_writer, "write_opening", opening)
    context = ScriptContext(
        tenant_id=uuid4(),
        kind="campaign",
        holder_id=uuid4(),
        agent_id=uuid4(),
        brief=ScriptBrief(
            business_name="Rytu Khata",
            agent_name="Varsha",
            direction="outbound",
            language=TE,
            facts=("Rytu Khata is free for farmers", "Based in: Guntur"),
        ),
        main_task=(
            "Call farmers who registered for Rytu Khata to check whether they have started "
            "using it."
        ),
        saved=None,
        asked_from=None,
        instruction=KEPT,
    )
    result = await write_script(WriteRequest("whole", context, time.monotonic()))
    script = result.script
    by_id = {s.id: s for s in script.stages}
    outline = next(d for i, d in asked if i == OUTLINE_INSTRUCTION)
    assert "named as the owner names it" in outline
    # 7: whole names on every step.
    assert "add-it-to-the-phone" in by_id
    assert by_id["add-it-to-the-phone"].name == "Add it to the phone"
    # 3: the why step keeps the owner's two ways on.
    why = by_id[WHY_KEY]
    assert {b.target for b in why.branches} >= {"first-entry", "add-it-to-the-phone"}
    # 2: its instruction and answers are the owner's.
    assert "Do not suggest a reason." in why.instruction
    assert "They forgot about it" in [q.question for q in why.qa]
    # 4 and 1: the code-laid lists, each action its own entry, checkpoints only where set.
    android = by_id.get("add-it-to-the-phone-android")
    assert android is not None
    # Five owner actions, "type the address and open it" laid as two turns.
    assert len(android.procedure) == 6
    sign_in = by_id["sign-in"]
    assert [p.action for p in sign_in.procedure][-1] == "Type the OTP from the message"
    both = by_id["first-expense-and-sale"]
    assert len(both.procedure) == 10
    assert not any(checked_for(p.wait_for) for p in both.procedure)
    # 5: the caller's language is theirs to choose.
    language = by_id["language"]
    assert language.procedure[-1].action == "Choose the language they said"
    assert all(
        "Telugu" not in p.action.replace("Telugu or English", "") for p in language.procedure
    )
    step_asks = [d for i, d in asked if i == STEP_INSTRUCTION]
    language_ask = next(d for d in step_asks if 'THIS STEP: "Language"' in d)
    assert (
        OWNER_ACTIONS_NOTE in language_ask and "4. Choose the language they said." in language_ask
    )
    # 6: the stuck rule reaches every step the person acts in, in the step or its answers.
    body = compile_call_script(script, languages=(TE,))
    natives = {n.title: n for n in native_steps(script, languages=(TE,))}
    for stage in script.stages:
        if stage.procedure:
            assert "never guess where it is" in natives[stage.name].detail or (
                "Can't find a button" in [q.question for q in stage.qa]
            ), stage.id
    assert "Caller: Can't find a button" in body or all(
        "never guess" in natives[s.name].detail for s in script.stages if s.procedure
    )
    # 1 at the engine: the page-open checkpoint is said where the step's actions are.
    android_native = natives[android.name]
    assert "describe the Rytu Khata page is open" in (android_native.detail + body)
