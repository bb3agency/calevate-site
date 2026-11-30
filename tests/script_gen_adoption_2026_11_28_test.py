"""The adoption / check-in call shape and the generator defects of the 28 Nov 2026 script
(D-1059).

The founder regenerated the Rytu Khata campaign script at 15:03 UTC on 28 Nov 2026 (campaign
01a1dec5-38ac-7030-898e-7c4639df7448). Its lines below are the fixture: a task-first opening,
a busy line promising a call at the person's time, a push-back answer asking the person to
call us, "completely safe and secure" from no fact, actions joined in one turn, steps with no
way out, an 11,472-character script against an 8,000 target, and two noisy checks. Every
mechanism is also run on an unrelated business with no app (a clinic's appointment reminder,
a builder's site-visit call, a school's fee portal), so nothing is tied to one client or one
kind of product.
"""

from __future__ import annotations

import time
from dataclasses import replace
from typing import Any
from uuid import uuid4

import pytest
from apps.api.agents import script_checks
from apps.api.agents.owner_plan_shapes import (
    ADOPTION_REASON_FIELD,
    ALREADY_USING_WAY,
    CHECK_KEY,
    GOING_KEY,
    SET_UP_UNUSED_WAY,
    WHY_KEY,
    adoption_call,
    adoption_framed,
    device_split,
)
from apps.api.agents.script_lint import (
    PLACED_LATER_RULE,
    CapabilityManifest,
    LintContext,
    same_ending_problems,
    split_actions,
    stacked_line,
)
from apps.api.agents.script_plan import (
    BUSY_WAY_OUT,
    NOT_FOR_THEM_WAY_OUT,
    PlanStep,
    ScriptPlan,
    WayOut,
    with_required_ways,
)
from apps.api.agents.script_structure import LATER_WAY_OUT, later_ways_given
from apps.workers import campaign_script, field_suggestions, script_writer, step_writer
from apps.workers.extraction import AssistCapability
from apps.workers.field_suggestions import Inputs, shape_suggestions
from apps.workers.opening_line import WrittenOpening
from apps.workers.script_assist import JsonAnswer, ScriptBrief
from apps.workers.script_context import ScriptContext
from apps.workers.script_writer import WriteRequest, write_script
from apps.workers.step_writer import (
    FRAME_INSTRUCTION,
    STEP_INSTRUCTION,
    StepAsk,
    frame_request,
    parsed_step,
    step_request,
)
from calevate_shared.call_script import (
    CALL_BACK,
    END_OF_CALL,
    CallScript,
    ConversationStage,
    Objection,
    ProcedureStep,
    StepExamples,
    StepOutcome,
)
from calevate_shared.device_paths import depends_on_device, named_platforms, way_for
from calevate_shared.extraction import ExtractionField
from calevate_shared.opening_notices import SaidNotices

TE = "te-IN"
PLACED = LintContext(
    manifest=CapabilityManifest(direction="outbound"),
    places_calls=True,
    agent_name="Anjali",
    business_name="Rytu Khata",
    language=TE,
    facts="Rytu Khata is free for farmers. Based in Hyderabad.",
)
CLINIC = LintContext(
    manifest=CapabilityManifest(direction="outbound"),
    places_calls=True,
    agent_name="Meera",
    business_name="Sunrise Clinic",
    language="en-IN",
    facts="Sunrise Clinic, Kukatpally. Open 9am to 7pm. Reports are shared on paper.",
)

# --- the live script's lines (28 Nov 2026, 15:03 UTC) -------------------------------------

LIVE_OPENING = (
    "{{lead_name}} గారు, Rytu Khata నుండి Anjali మాట్లాడుతున్నాను. మీ ఫోన్‌లో యాప్ "
    "ఇన్‌స్టాల్ చేయడంలో సాయం చేయడానికి కాల్ చేశాను. ఇప్పుడు మాట్లాడటానికి వీలుగా ఉందా?"
)
LIVE_BUSY = "పర్వాలేదు, మీకు ఎప్పుడు కుదురుతుందో చెబితే ఆ సమయానికి మళ్ళీ కాల్ చేస్తానండి."
LIVE_NO_TIME = Objection(
    objection="I don't have time", response="Please call us back whenever you are free."
)
LIVE_DATA_SAFE = Objection(
    objection="Is my data safe?", response="Yes, completely safe and secure."
)
LIVE_ACTIONS = (
    "Open Chrome or Safari and type www.rytukhata.com",
    "Open the menu and tap Add to Home screen",
    "Enter the farm name and acres",
)


def _stage(sid: str, step: int, **kw: Any) -> ConversationStage:
    return ConversationStage(id=sid, name=sid.title(), instruction=f"Do {sid}.", step=step, **kw)


# --- 1. the opening: task-free, or it does not go live ------------------------------------


def test_a_task_first_opening_blocks_on_both_businesses() -> None:
    clinic = (
        "Hello {{lead_name}}, this is Meera from Sunrise Clinic. I'm calling to get you set up "
        "for your check-up. Is now a good time?"
    )
    for opening, context in ((LIVE_OPENING, PLACED), (clinic, CLINIC)):
        found = script_checks.run(
            CallScript(schema_version=2, opening_line=opening), context, ids=("task_first_opening",)
        )
        assert [(f.path, f.severity) for f in found] == [("opening_line", "block")]
    assert "task_first_opening" in script_checks.BLOCKING


def test_an_oriented_opening_passes_on_both_businesses() -> None:
    rytu = (
        "{{lead_name}} గారు, Rytu Khata నుండి Anjali మాట్లాడుతున్నాను. మీరు మా వెబ్‌సైట్‌లో "
        "నమోదు చేసుకున్నారు. ఇప్పుడు మాట్లాడటానికి వీలుగా ఉందా?"
    )
    clinic = (
        "Hello {{lead_name}}, this is Meera from Sunrise Clinic. You have a check-up with us "
        "tomorrow. Is now a good time?"
    )
    for opening, context in ((rytu, PLACED), (clinic, CLINIC)):
        script = CallScript(schema_version=2, opening_line=opening)
        assert script_checks.run(script, context, ids=("task_first_opening",)) == []


def _context(**changes: Any) -> ScriptContext:
    base = ScriptContext(
        tenant_id=uuid4(),
        kind="campaign",
        holder_id=uuid4(),
        agent_id=uuid4(),
        brief=ScriptBrief(
            business_name="Rytu Khata", agent_name="Anjali", direction="outbound", language=TE
        ),
        main_task="Call farmers who registered and check whether they have started using the app.",
        saved=None,
        asked_from=None,
    )
    return replace(base, **changes)


@pytest.mark.parametrize(
    ("business", "agent", "line"),
    [
        ("Rytu Khata", "Anjali", LIVE_OPENING),
        (
            "Sunrise Clinic",
            "Meera",
            "Hello {{lead_name}}, this is Meera from Sunrise Clinic. I'm calling to get you set "
            "up for your check-up. Is now a good time?",
        ),
    ],
)
async def test_the_writer_sends_its_own_task_first_opening_back(
    monkeypatch: pytest.MonkeyPatch, business: str, agent: str, line: str
) -> None:
    asked: list[list[str]] = []

    async def opening(_brief: ScriptBrief, **kw: Any) -> JsonAnswer[WrittenOpening]:
        asked.append(list(kw["problems"]))
        return JsonAnswer(
            value=WrittenOpening(line=kw["line"], said=SaidNotices()),
            capability=AssistCapability(available=True),
            model="fake",
        )

    monkeypatch.setattr(script_writer, "write_opening", opening)
    brief = ScriptBrief(
        business_name=business, agent_name=agent, direction="outbound", language="en-IN"
    )
    context = _context(brief=brief, pip_owned=True)
    base = CallScript(schema_version=2, opening_line=line)
    await script_writer._opening(context, base, base, time.monotonic())
    assert asked and any("names the task" in p for p in asked[0])


async def test_the_writer_never_rewrites_the_owners_own_opening(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called: list[str] = []

    async def opening(_brief: ScriptBrief, **_kw: Any) -> JsonAnswer[WrittenOpening]:
        called.append("asked")
        raise AssertionError("an owner's opening is never rewritten")

    monkeypatch.setattr(script_writer, "write_opening", opening)
    base = CallScript(schema_version=2, opening_line=LIVE_OPENING)
    await script_writer._opening(_context(pip_owned=False), base, base, time.monotonic())
    assert called == []


# --- 2-3. the adoption shape: reason as a check, then branches ----------------------------


def test_adoption_is_read_from_what_the_call_is_for_not_from_one_business() -> None:
    assert adoption_call("Check if the farmer is using Rytu Khata and guide them to install it")
    assert adoption_call("Members who stopped using the gym app: get them to start using it")
    assert adoption_call("Call new account holders to see whether they have activated the card")
    # Not adoption: reminders and visits.
    assert not adoption_call("Remind patients of tomorrow's appointment and confirm they come")
    assert not adoption_call("Invite people who enquired to a site visit and book a time")


def _outline(*steps: tuple[str, str]) -> ScriptPlan:
    built = tuple(
        PlanStep(key=f"s{n}", name=name, intent=intent, number=n, outcome=f"{name} done.")
        for n, (name, intent) in enumerate(steps, 1)
    )
    return with_required_ways(ScriptPlan(built, "outline"))


RYTU_OUTLINE = _outline(
    ("Check interest", "Explain Rytu Khata as a free app and ask if they want to proceed."),
    ("App installation", "Guide them to open rytukhata.com and use Add to Home Screen."),
    ("Account setup", "Ask them to log in with their mobile number and select Telugu."),
    ("Add farm data", "Guide them to record their first expense in the app."),
    ("Close", "Thank them and say the one next thing."),
)
#: A non-app adoption: a bank's card that has to be activated and used once.
CARD_OUTLINE = _outline(
    ("Activate", "Help them activate the card by calling the number on its back."),
    ("First use", "Suggest they pay one bill with it this week."),
    ("Close", "Thank them and close."),
)


@pytest.mark.parametrize("outline", [RYTU_OUTLINE, CARD_OUTLINE])
def test_the_adoption_steps_lead_and_their_answer_picks_the_way(outline: ScriptPlan) -> None:
    plan = with_required_ways(adoption_framed(outline, reason_label="Why not using yet"))
    keys = [s.key for s in plan.steps]
    assert keys[:3] == [CHECK_KEY, GOING_KEY, WHY_KEY]
    check, going, why = plan.steps[:3]
    assert check.number == 1 and why.number == 2 and going.side and going.number == 1
    # Already using: how it is going, skipping set-up, then the close.
    assert WayOut(ALREADY_USING_WAY, GOING_KEY) in check.ways_out
    assert going.otherwise == plan.close.key  # type: ignore[union-attr]
    # Busy and not for them moved to the new first step, once.
    whens = [w.when for s in plan.steps for w in s.ways_out]
    assert whens.count(BUSY_WAY_OUT) == 1 and whens.count(NOT_FOR_THEM_WAY_OUT) == 1
    assert {w.when for w in check.ways_out} >= {BUSY_WAY_OUT, NOT_FOR_THEM_WAY_OUT}
    # Not using: one open question, the benefit from the facts, and the reason noted.
    assert "one open question" in why.intent and "facts" in why.intent
    assert why.collect == ("Why not using yet",)
    # Set up but unused: straight to the first real use.
    first_use = next(w.to for w in why.ways_out if w.when == SET_UP_UNUSED_WAY)
    assert plan.step(first_use).name in ("Add farm data", "First use")  # type: ignore[union-attr]


def test_a_pitch_first_step_is_replaced_by_the_check() -> None:
    plan = adoption_framed(RYTU_OUTLINE)
    assert "Check interest" not in [s.name for s in plan.steps]
    assert [s.number for s in plan.steps if not s.side] == [1, 2, 3, 4, 5, 6]


def test_the_owners_own_steps_are_never_reshaped() -> None:
    owners = replace(RYTU_OUTLINE, source="owner")
    context = _context()
    assert script_writer.shaped(context, owners) == owners
    clinic = _context(main_task="Remind patients of tomorrow's appointment.")
    reminder = script_writer.shaped(clinic, RYTU_OUTLINE)
    # No adoption steps on a call that is not one. A step named for adding something gets
    # the finished state as its outcome instead of "Add farm data done." (30 Nov 2026).
    assert [(s.key, s.name, s.number, s.ways_out) for s in reminder.steps] == [
        (s.key, s.name, s.number, s.ways_out) for s in RYTU_OUTLINE.steps
    ]
    changed = {s.name: s.outcome for s in reminder.steps if s not in RYTU_OUTLINE.steps}
    assert changed == {"Add farm data": "What they entered is saved."}


def test_the_check_step_never_says_why_again_or_greets() -> None:
    """The first step's intent is held to the placed-call rules the outline is held to."""
    from apps.api.agents.script_plan import outline_problems

    plan = with_required_ways(adoption_framed(RYTU_OUTLINE))
    assert outline_problems(plan) == []
    script = CallScript(
        schema_version=2,
        opening_line="Hello {{lead_name}}, this is Anjali from Rytu Khata. Can we talk now?",
        stages=[
            ConversationStage(id=s.key, name=s.name, instruction=s.intent, step=s.number)
            for s in plan.steps
        ],
    )
    assert script_checks.run(script, PLACED, ids=("reason_redone", "opening_redone")) == []


# --- 4. one path per device ----------------------------------------------------------------


def test_devices_and_their_ways_are_data() -> None:
    assert [p.id for p in named_platforms("Works on Android and iPhone")] == ["android", "ios"]
    assert "Share" in way_for("Add it to the home screen", "ios")
    assert "menu" in way_for("Add it to the home screen", "android")
    assert way_for("Pay the fee", "ios") == ""
    assert depends_on_device("Log in to the fee portal")
    assert not depends_on_device("Thank them and close")


@pytest.mark.parametrize(
    ("plan", "text", "devices"),
    [
        (
            _outline(
                ("Add to home screen", "Guide them to add rytukhata.com to the home screen."),
                ("Close", "Thank them."),
            ),
            "Farmers use Android phones or iPhones.",
            ("android", "ios"),
        ),
        (
            _outline(
                ("Portal login", "Help the parent log in to the fee portal with their number."),
                ("Close", "Thank them."),
            ),
            "Parents open the portal on an Android phone, an iPhone or a computer.",
            ("android", "ios", "computer"),
        ),
    ],
)
def test_a_device_step_gets_one_path_per_device_named(
    plan: ScriptPlan, text: str, devices: tuple[str, ...]
) -> None:
    split = device_split(plan, text)
    first = split.steps[0]
    sides = [s for s in split.steps if s.side and s.number == first.number]
    assert [s.key.rsplit("-", 1)[-1] for s in sides] == list(devices)
    assert {w.to for w in first.ways_out} >= {s.key for s in sides}
    assert "Ask whether they have" in first.intent
    for side in sides:
        assert side.otherwise == split.steps[-1].key
        assert " only" in side.intent


def test_one_device_named_or_no_device_step_is_not_split() -> None:
    plan = _outline(("Add to home screen", "Add it to the home screen."), ("Close", "Thanks."))
    assert device_split(plan, "Farmers use Android phones.") == plan
    visit = _outline(("Pick a day", "Ask which day suits for the site visit."), ("Close", "Bye."))
    assert device_split(visit, "Buyers have Android phones and iPhones.") == visit


# --- 5. the reason, as a typed detail the results can count -------------------------------


def _inputs(purpose: str, fields: list[ExtractionField] | None = None) -> Inputs:
    return Inputs(context="", fields=fields or [], purpose=purpose)


def test_an_adoption_campaign_is_offered_the_reason_as_a_choice_field() -> None:
    offered = shape_suggestions(
        "campaign", _inputs("Check whether farmers have started using the app.")
    )
    assert [s.field_key for s in offered] == [ADOPTION_REASON_FIELD.key]
    field = offered[0].field
    assert field is not None and field.type == "enum" and "Other" in (field.enum_values or [])
    # Once the job notes it, or for a line, or for a reminder call: nothing.
    assert (
        shape_suggestions("campaign", _inputs("Start using the app.", [ADOPTION_REASON_FIELD]))
        == []
    )
    assert shape_suggestions("line", _inputs("Start using the app.")) == []
    assert shape_suggestions("campaign", _inputs("Remind patients of the appointment.")) == []
    assert field_suggestions.ADOPTION_REASON_WHY


# --- 6-7. putting the call off: never a time, never "call us" -----------------------------


def test_the_live_busy_and_no_time_lines_block() -> None:
    script = CallScript(
        schema_version=2,
        stages=[_stage("one", 1, examples={TE: StepExamples(busy=LIVE_BUSY)})],
        objections=[LIVE_NO_TIME],
    )
    found = script_checks.run(script, PLACED, ids=("later_promise",))
    assert {f.path for f in found} == {"stages.0.examples.te-IN.busy", "objections.0.response"}
    assert all(f.severity == "block" for f in found)


def test_the_clinic_is_held_to_the_same_rule_and_a_plain_later_passes() -> None:
    wrong = CallScript(
        schema_version=2,
        objections=[
            Objection(objection="I'm busy", response="Tell me when suits you and I'll call then."),
            Objection(objection="Not now", response="Give us a call whenever you have time."),
        ],
    )
    assert len(script_checks.run(wrong, CLINIC, ids=("later_promise",))) == 2
    right = CallScript(
        schema_version=2,
        objections=[Objection(objection="I'm busy", response="No problem, we can talk later.")],
        ending="Thank them; they can call us any time with a question.",
    )
    # "Call us any time" stands only where a fact gives the number (script_lint.
    # contact_problem); without one the agent invents a way to reach the business.
    assert [f.path for f in script_checks.run(right, CLINIC, ids=("later_promise",))] == ["ending"]
    reachable = replace(CLINIC, facts=f"{CLINIC.facts} Call us on 040 2345 6789.")
    assert script_checks.run(right, reachable, ids=("later_promise",)) == []
    # A call the agent answers may be told to ring back: it is the caller's call.
    answering = replace(CLINIC, places_calls=False)
    assert script_checks.run(wrong, answering, ids=("later_promise",)) == []


def test_every_writer_of_a_placed_call_is_told_the_later_rule() -> None:
    brief = ScriptBrief(business_name="Sunrise Clinic", direction="outbound", language="en-IN")
    plan = _outline(("Confirm", "Confirm they will come."), ("Close", "Thank them."))
    ask = StepAsk(brief=brief, plan=plan, step=plan.steps[0], languages=("en-IN",), opening="")
    assert PLACED_LATER_RULE in frame_request(brief, plan, "Remind patients.", "")
    assert PLACED_LATER_RULE not in frame_request(
        replace(brief, direction="inbound"), plan, "Answer patients.", ""
    )
    # The step writer's busy and stuck lines carry the same rule in its own instruction.
    assert "naming no time and never asking them to call" in STEP_INSTRUCTION
    assert "never a call back, a later call" in STEP_INSTRUCTION
    assert step_request(ask)
    assert "asking when would suit" not in STEP_INSTRUCTION


# --- 8. reassurance only from the facts ---------------------------------------------------


def test_unbacked_reassurance_blocks_and_a_backed_one_passes() -> None:
    script = CallScript(schema_version=2, objections=[LIVE_DATA_SAFE])
    found = script_checks.run(script, PLACED, ids=("unbacked_assurance",))
    assert [(f.path, f.severity) for f in found] == [("objections.0.response", "block")]
    clinic = CallScript(
        schema_version=2,
        objections=[Objection(objection="Are my reports private?", response="Yes, private.")],
    )
    assert script_checks.run(clinic, CLINIC, ids=("unbacked_assurance",))
    backed = replace(CLINIC, facts=f"{CLINIC.facts} Reports are kept private.")
    assert script_checks.run(clinic, backed, ids=("unbacked_assurance",)) == []
    assert "reassurance" in FRAME_INSTRUCTION and "offering to find out" not in FRAME_INSTRUCTION


def test_a_telugu_reassurance_is_read_too() -> None:
    line = "అవునండి, మీ డేటా పూర్తిగా సురక్షితంగా ఉంటుంది."
    script = CallScript(
        schema_version=2, stages=[_stage("one", 1, examples={TE: StepExamples(turns=[line])})]
    )
    assert script_checks.run(script, PLACED, ids=("unbacked_assurance",))


# --- 9. one action a turn, and why repairs did not clear it -------------------------------


def test_the_live_joined_actions_are_split_by_the_writer() -> None:
    assert split_actions(LIVE_ACTIONS[0]) == ["Open Chrome or Safari", "Type www.rytukhata.com"]
    assert split_actions(LIVE_ACTIONS[1]) == ["Open the menu", "Tap Add to Home screen"]
    assert split_actions(LIVE_ACTIONS[2]) == ["Enter the farm name", "Enter acres"]
    # The clinic's portal: the same rule on another business's actions.
    assert split_actions("Open the clinic portal, then tap Book") == [
        "Open the clinic portal",
        "Tap Book",
    ]
    assert split_actions("Tap Save and Continue") == ["Tap Save and Continue"]


def test_parsed_step_writes_one_action_per_entry() -> None:
    raw = {
        "instruction": "Help them add it to the home screen.",
        "procedure": [{"action": LIVE_ACTIONS[1], "wait_for": "The icon is on the home screen"}],
        "examples": {TE: {"turns": ["a", "b", "c"], "confused": "", "stuck": "", "busy": ""}},
        "qa": [],
    }
    raw["examples"][TE]["turns"] = ["మెనూ తెరవండి.", "మెనూ నొక్కండి.", "పైన మెనూ తెరవండి."]
    words = parsed_step(raw, languages=(TE,), first=False, close=False)
    assert words.procedure == (
        ProcedureStep(action="Open the menu", wait_for=""),
        ProcedureStep(action="Tap Add to Home screen", wait_for="The icon is on the home screen"),
    )


def test_the_writer_may_repair_its_own_actions_but_a_kept_script_is_not_rewritten() -> None:
    script = CallScript(
        schema_version=2,
        stages=[
            _stage("one", 1, procedure=[ProcedureStep(action=LIVE_ACTIONS[1])]),
            _stage("two", 2),
        ],
    )
    finding = "stages.0.procedure.0.action: gives more than one thing to do in one turn"
    assert not script_checks.repairable(script, finding)
    assert script_checks.repairable(script, finding, writing=True)
    found = script_checks.writer_findings(script, PLACED)
    assert any(f.startswith("stages.0.procedure.0.action") for f in found)
    healed = script_checks.repairs(script, PLACED)
    assert not any(f.startswith("stages.0.procedure.0.action") for f in healed)


def test_a_telugu_turn_giving_two_boxes_under_one_verb_is_found() -> None:
    assert stacked_line("ఫార్మ్ పేరు మరియు ఎకరాలు ఎంటర్ చేయండి.")
    assert not stacked_line("ఫార్మ్ పేరు ఎంటర్ చేయండి.")
    # A builder's site-visit call: two details, one verb, in the same pattern.
    assert stacked_line("మీ పేరు మరియు ఫోన్ నంబర్ టైప్ చేయండి.")


# --- 10. no step left without a way out -----------------------------------------------------


@pytest.mark.parametrize("call_backs", [True, False])
def test_every_step_before_the_last_gets_a_later_way_out(call_backs: bool) -> None:
    script = CallScript(
        schema_version=2,
        stages=[_stage(f"s{n}", n) for n in range(1, 5)],
        step_outcomes=[StepOutcome(step=n, outcome=f"Step {n} is done.") for n in range(1, 5)],
    )
    manifest = CapabilityManifest(direction="outbound", call_backs=call_backs)
    mended = later_ways_given(script, {s.id for s in script.stages}, manifest)
    target = CALL_BACK if call_backs else END_OF_CALL
    assert [[(b.when, b.target) for b in s.branches] for s in mended.stages] == [
        [(LATER_WAY_OUT, target)],
        [(LATER_WAY_OUT, target)],
        [(LATER_WAY_OUT, target)],
        [],
    ]
    assert script_checks.run(mended, PLACED, ids=("moved_on_unconfirmed",)) == []
    assert script_checks.run(script, PLACED, ids=("moved_on_unconfirmed",))


def test_an_owners_step_and_one_with_its_own_way_keep_their_ways() -> None:
    own = _stage("own", 1)
    wired = _stage("wired", 2, otherwise="last")
    last = _stage("last", 3)
    script = CallScript(schema_version=2, stages=[own, wired, last])
    mended = later_ways_given(script, {"wired", "last"}, None)
    assert mended.stages[0].branches == [] and mended.stages[1].branches == []


# --- 11. size: toward the target -----------------------------------------------------------


async def test_a_draft_that_fits_the_box_is_trimmed_toward_the_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from apps.api.agents.prompt_size import SCRIPT_TARGET_CHARS

    class Size:
        def __init__(self, chars: int) -> None:
            self.script_chars = chars
            self.fits = True
            self.over = 0

        @property
        def over_target(self) -> bool:
            return self.script_chars > SCRIPT_TARGET_CHARS

    def chars(script: CallScript) -> int:
        return sum(len(t) for s in script.stages for e in s.examples.values() for t in e.turns)

    async def measured(_context: Any, script: CallScript) -> Size:
        return Size(SCRIPT_TARGET_CHARS - 2000 + chars(script))

    monkeypatch.setattr(campaign_script, "measured", measured)
    turns = ["x" * 190, "y" * 190, "z" * 190]
    script = CallScript(
        schema_version=2,
        stages=[
            _stage(
                f"s{n}",
                n,
                examples={TE: StepExamples(turns=turns), "en-IN": StepExamples(turns=turns)},
            )
            for n in range(1, 4)
        ],
    )
    trimmed, size = await campaign_script.fitted_to_box(_context(), script)
    assert size is not None and not size.over_target
    # Only the other language's lines went; the call language's turns are all there.
    assert all(len(s.examples[TE].turns) == 3 for s in trimmed.stages)


def test_the_step_writer_aims_short() -> None:
    assert "under 200 characters" in STEP_INSTRUCTION
    assert "no sentence is said in two parts of the step" in STEP_INSTRUCTION


# --- 12. same_ending ignores the language's plain verb endings ----------------------------


def _ending_script(*lines: str) -> CallScript:
    return CallScript(
        schema_version=2,
        stages=[
            _stage(f"s{n}", n, examples={TE: StepExamples(turns=[line])})
            for n, line in enumerate(lines, 1)
        ],
    )


@pytest.mark.parametrize(
    "lines",
    [
        # Rytu Khata: two different things to open, one grammar.
        (
            "ఇప్పుడు మీ ఫోన్‌లో రైతు ఖాతా యాప్ ఓపెన్ చేయండి.",
            "ఇప్పుడు మీ ఫోన్‌లో క్రోమ్ బ్రౌజర్ ఓపెన్ చేయండి.",
        ),
        # A builder's site-visit call.
        (
            "మేము పంపిన మెసేజ్‌లో లొకేషన్ లింక్ ఓపెన్ చేయండి.",
            "సైట్‌కి రావడానికి మీ ఫోన్‌లో గూగుల్ మ్యాప్ ఓపెన్ చేయండి.",
        ),
    ],
)
def test_a_plain_verb_ending_is_not_a_copied_tag(lines: tuple[str, str]) -> None:
    assert same_ending_problems(_ending_script(*lines)) == []


def test_a_real_tag_before_the_verb_ending_is_still_found() -> None:
    script = _ending_script(
        "మీ ఫోన్‌లో యాప్ ఓపెన్ అయ్యాక నాకు చెప్పండి.",
        "మీ ఫోన్‌లో పేజీ సేవ్ అయ్యాక నాకు చెప్పండి.",
    )
    assert same_ending_problems(script)


# --- 13. own_letters lets a quoted screen label stand -------------------------------------


@pytest.mark.parametrize(
    "label",
    [
        '"Add to Home screen"',
        "\N{LEFT DOUBLE QUOTATION MARK}Book An Appointment Now\N{RIGHT DOUBLE QUOTATION MARK}",
    ],
)
def test_a_quoted_screen_label_may_stay_in_english(label: str) -> None:
    quoted = f"మెనూలో {label} అనే ఆప్షన్ నొక్కండి."
    bare = f"మెనూలో {label.strip(chr(34) + chr(8220) + chr(8221))} అనే ఆప్షన్ నొక్కండి."
    for line, found in ((quoted, False), (bare, True)):
        script = CallScript(
            schema_version=2, stages=[_stage("one", 1, examples={TE: StepExamples(turns=[line])})]
        )
        assert bool(script_checks.run(script, PLACED, ids=("own_letters",))) is found


# --- the whole writer on an adoption brief -------------------------------------------------


async def test_an_adoption_brief_is_written_in_the_adoption_shape(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lang = "en-IN"

    async def model(description: str, instruction: str, **kw: Any) -> JsonAnswer[Any]:
        if instruction == STEP_INSTRUCTION:
            raw = {
                "instruction": "Talk to them.",
                "procedure": [],
                "examples": {
                    lang: {
                        "turns": [f"{n} {hash(description) % 997}" for n in ("one", "two", "x")],
                        "confused": "",
                        "stuck": "",
                        "busy": "",
                    }
                },
                "qa": [],
            }
        elif instruction == step_writer.FRAME_INSTRUCTION:
            raw = {
                "identity": "Helps.",
                "goal": "They use it.",
                "business_line": "A farm app.",
                "outbound_purpose": "",
                "ending": "Thank them.",
                "objections": [],
            }
        else:
            raw = {"steps": []}
        return JsonAnswer(
            value=kw["parse"](raw), capability=AssistCapability(available=True), model="fake"
        )

    async def opening(_brief: ScriptBrief, **_kw: Any) -> JsonAnswer[WrittenOpening]:
        line = "Hello {{lead_name}}, this is Anjali from Rytu Khata. You registered. Can we talk?"
        return JsonAnswer(
            value=WrittenOpening(line=line, said=SaidNotices()),
            capability=AssistCapability(available=True),
            model="fake",
        )

    monkeypatch.setattr(step_writer, "ask_json", model)
    monkeypatch.setattr(script_writer, "ask_json", model)
    monkeypatch.setattr(script_writer, "write_opening", opening)
    brief = ScriptBrief(
        business_name="Rytu Khata", agent_name="Anjali", direction="outbound", language=lang
    )
    result = await write_script(WriteRequest("whole", _context(brief=brief), time.monotonic()))
    ids = [s.id for s in result.script.stages]
    assert ids[:3] == [CHECK_KEY, GOING_KEY, WHY_KEY]
    # Every step before the last has a way out.
    steps = [s for s in result.script.stages if s.id != GOING_KEY]
    assert all(s.branches or s.otherwise for s in steps[:-1])
