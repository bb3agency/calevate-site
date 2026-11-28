"""Invented offers, the owner's reasons, and the regenerated Rytu Khata script (D-1059).

The founder regenerated the Rytu Khata check-in campaign script on 0.6.3 (campaign
01a1dec5-38ac-7030-898e-7c4639df7448). Its steps were where-they-are, how-it-is-going,
why-not-yet, check-installation, guided-install ("Open browser / Type rytukhata.com / Tap Add
to Home screen"), login, language-setup ("Settings → Profile"), setup-farms, enter-expense,
enter-sale, check-dashboard and a closing that read "Thank the user for their time and
conclude the call, reminding them of the free support available from our Hyderabad team",
from the facts "free for farmers" and "based in Hyderabad". Each mechanism below is run on
that script's lines and on an unrelated business (a clinic, a builder), so nothing is tied
to one client.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from apps.api.agents import script_checks
from apps.api.agents.call_rules import reason_redone_problems
from apps.api.agents.owner_plan_shapes import (
    CHECK_INTENT,
    CHECK_KEY,
    CHECK_TURN_NOTE,
    WHY_KEY,
    adoption_framed,
    adoption_reason_field,
    device_split,
    owner_reasons,
    reason_answer,
)
from apps.api.agents.script_lint import CapabilityManifest, LintContext
from apps.api.agents.script_plan import PlanStep, ScriptPlan, with_required_ways
from apps.workers import step_writer
from apps.workers.field_suggestions import Inputs, shape_suggestions
from apps.workers.script_assist import ScriptBrief
from apps.workers.step_writer import (
    CLOSE_NOTE,
    FRAME_INSTRUCTION,
    OFFER_RULE,
    STEP_INSTRUCTION,
    StepAsk,
    frame_request,
    parsed_frame,
    step_request,
)
from calevate_shared.call_script import (
    SPECIAL_TARGETS,
    CallScript,
    ConversationStage,
    Objection,
    ProcedureStep,
    ScenarioQa,
    StepExamples,
)

TE = "te-IN"
RYTU_FACTS = "Rytu Khata is free for farmers. Based in: Hyderabad, Telangana"
RYTU = LintContext(
    manifest=CapabilityManifest(direction="outbound"),
    places_calls=True,
    agent_name="Anjali",
    business_name="Rytu Khata",
    language=TE,
    facts=RYTU_FACTS,
)
CLINIC = LintContext(
    manifest=CapabilityManifest(direction="outbound"),
    places_calls=True,
    agent_name="Meera",
    business_name="Sunrise Clinic",
    language="en-IN",
    facts="Free parking at the clinic. Open 9am to 7pm. Sunrise Clinic, Kukatpally.",
)
BUILDER = LintContext(
    manifest=CapabilityManifest(direction="outbound"),
    places_calls=True,
    agent_name="Ravi",
    business_name="Green Acres Homes",
    language="en-IN",
    facts="Site visits on weekends. Office in Gachibowli. Call us on +91 98480 12345.",
)
LIVE_CLOSING = (
    "Thank the user for their time and conclude the call, reminding them of the free support "
    "available from our Hyderabad team."
)
RYTU_TASK = (
    "Call farmers who registered for Rytu Khata to check if they are using it. The reasons "
    "farmers are not using it: 1. they registered but forgot; 2. they don't fully understand "
    "what the app does; 3. they have a starting problem; 4. they look for it in the "
    "Android/Apple app stores and cannot find it, because it is a web app added to the home "
    "screen. Guide them to install it based on whether it is Android or iphone, and tell how "
    "using it will benefit them."
)


def _close(instruction: str, **kw: object) -> ConversationStage:
    return ConversationStage(id="close", name="Close", instruction=instruction, step=2, **kw)


def _script(*stages: ConversationStage, **kw: object) -> CallScript:
    first = ConversationStage(id="one", name="One", instruction="Talk to them.", step=1)
    return CallScript(schema_version=2, stages=[first, *stages], **kw)


def _ids(script: CallScript, context: LintContext, check: str) -> list[str]:
    return [f.path for f in script_checks.run(script, context, ids=(check,))]


# --- task 2: an offer only one fact states -------------------------------------------------


def test_the_live_closing_is_an_invented_offer_and_blocks() -> None:
    script = _script(_close(LIVE_CLOSING), ending=LIVE_CLOSING)
    found = script_checks.run(script, RYTU, ids=("unbacked_offer",))
    assert {(f.path, f.severity) for f in found} == {
        ("stages.1.instruction", "block"),
        ("ending", "block"),
    }
    assert "unbacked_offer" in script_checks.BLOCKING
    # Each fact alone is fine: the product is free, and the business is in Hyderabad.
    plain = _script(
        _close("Thank them and say goodbye."),
        ending="Thank them and say goodbye.",
        objections=[Objection(objection="Is it free?", response="Yes, Rytu Khata is free.")],
    )
    assert _ids(plain, RYTU, "unbacked_offer") == []


def test_a_clinic_fact_backs_its_own_offer_and_nothing_else() -> None:
    backed = _script(_close("Remind them there is free parking at the clinic, then say bye."))
    assert _ids(backed, CLINIC, "unbacked_offer") == []
    invented = _script(_close("Say our support team will help them with any question."))
    assert _ids(invented, CLINIC, "unbacked_offer") == ["stages.1.instruction"]
    # Free parking does not make a free check-up.
    free_visit = _script(_close("Tell them the first check-up is free of cost."))
    assert _ids(free_visit, CLINIC, "unbacked_offer") == ["stages.1.instruction"]


@pytest.mark.parametrize(
    "line",
    [
        "I will pass your details to the team.",
        "When you are free, we can go on.",
        "If they ask whether it is free, say what the facts say.",
        "We do not have a support team for this.",
    ],
)
def test_lines_that_offer_nothing_pass(line: str) -> None:
    assert _ids(_script(_close(line)), CLINIC, "unbacked_offer") == []


def test_a_telugu_offer_is_read_and_a_spoken_line_is_repaired() -> None:
    turn = "మా హైదరాబాద్ సపోర్ట్ టీమ్ ఎప్పుడైనా సహాయం చేస్తుంది. ధన్యవాదాలు."
    script = _script(_close("Thank them.", examples={TE: StepExamples(turns=[turn])}))
    assert _ids(script, RYTU, "unbacked_offer") == ["stages.1.examples.te-IN.turns.0"]
    # The heal pass and the writer's rounds both clear a spoken line; only the writer may
    # rewrite the instruction it wrote itself (0.5.94).
    lined = _script(
        _close(LIVE_CLOSING, examples={TE: StepExamples(turns=[turn])}), ending=LIVE_CLOSING
    )
    heal = script_checks.repairs(lined, RYTU)
    heal_paths = {f.partition(": ")[0] for f in heal if "offers" in f}
    assert heal_paths == {"stages.1.examples.te-IN.turns.0", "ending"}
    written = {
        f.partition(": ")[0] for f in script_checks.writer_findings(lined, RYTU) if "offers" in f
    }
    assert written == heal_paths | {"stages.1.instruction"}


def test_every_writer_is_told_not_to_invent_an_offer() -> None:
    assert OFFER_RULE in STEP_INSTRUCTION and OFFER_RULE in FRAME_INSTRUCTION
    assert "never fuse two facts into a new claim" in OFFER_RULE
    assert "never that a team there helps" in FRAME_INSTRUCTION
    assert "only thanks them and says goodbye" in CLOSE_NOTE
    assert "offering nothing" in FRAME_INSTRUCTION


# --- 7. asking them to call: only where a fact gives the way --------------------------------


def test_an_invitation_to_contact_us_needs_a_way_to_reach() -> None:
    ending = "Thank them; they can reach out to us anytime if they have questions."
    telugu = "ఏమైనా సందేహాలుంటే ఎప్పుడైనా మాకు కాల్ చేయండి."
    script = _script(_close("Thank them.", examples={TE: StepExamples(turns=[telugu])}))
    script = script.model_copy(update={"ending": ending})
    assert set(_ids(script, RYTU, "later_promise")) == {
        "ending",
        "stages.1.examples.te-IN.turns.0",
    }
    builder = _script(_close("Thank them; they can call us any time to book a visit."))
    assert _ids(builder, BUILDER, "later_promise") == []
    clinic = _script(_close("Thank them; they can call us any time."))
    assert _ids(clinic, CLINIC, "later_promise") == ["stages.1.instruction"]


# --- 1. the check step says why it calls ---------------------------------------------------


def _plan(*steps: tuple[str, str]) -> ScriptPlan:
    built = tuple(
        PlanStep(key=f"s{n}", name=name, intent=intent, number=n, owners=True)
        for n, (name, intent) in enumerate(steps, 1)
    )
    return with_required_ways(ScriptPlan(built, "outline"))


LIVE_OUTLINE = _plan(
    ("Check Installation", "Ask whether they have installed Rytu Khata on their phone."),
    ("Guided install", "Guide them to install it from rytukhata.com to the home screen."),
    ("Login", "Guide them to log in with their mobile number."),
    ("Enter expense", "Guide them to record their first expense."),
    ("Close", "Thank them and say goodbye."),
)
CLINIC_OUTLINE = _plan(
    ("Confirm booking status", "Ask whether they have booked their follow-up visit."),
    ("Book on the portal", "Help them open the portal and pick a slot."),
    ("Close", "Thank them."),
)


def test_the_check_step_says_the_reason_and_is_not_a_repeat_of_the_opening() -> None:
    assert "this call is to check whether they have started using" in CHECK_INTENT
    plan = with_required_ways(adoption_framed(LIVE_OUTLINE))
    brief = ScriptBrief(business_name="Rytu Khata", direction="outbound", language=TE)
    ask = StepAsk(brief=brief, plan=plan, step=plan.steps[0], languages=(TE,), opening="")
    assert CHECK_TURN_NOTE in step_request(ask)
    other = StepAsk(brief=brief, plan=plan, step=plan.steps[-1], languages=(TE,), opening="")
    assert CHECK_TURN_NOTE not in step_request(other)
    script = CallScript(
        schema_version=2,
        outbound_opening_line="Hello {{lead_name}}, this is Anjali from Rytu Khata. Can we talk?",
        stages=[ConversationStage(id=CHECK_KEY, name="Where they are", instruction=CHECK_INTENT)],
    )
    assert reason_redone_problems(script, RYTU) == []


# --- 3. the status is asked once ----------------------------------------------------------


@pytest.mark.parametrize(
    ("outline", "dropped", "after_why"),
    [
        (LIVE_OUTLINE, "Check Installation", "Guided install"),
        (CLINIC_OUTLINE, "Confirm booking status", "Book on the portal"),
    ],
)
def test_a_later_step_asking_the_status_again_is_dropped(
    outline: ScriptPlan, dropped: str, after_why: str
) -> None:
    plan = with_required_ways(adoption_framed(outline))
    names = [s.name for s in plan.steps]
    assert dropped not in names
    numbered = [s for s in plan.steps if not s.side]
    assert [s.number for s in numbered] == list(range(1, len(numbered) + 1))
    # Not set up: why not, then the set-up step.
    why_at = [s.key for s in numbered].index(WHY_KEY)
    assert numbered[why_at + 1].name == after_why
    keys = set(plan.keys) | SPECIAL_TARGETS
    assert all(w.to in keys for s in plan.steps for w in s.ways_out)


# --- 2. the owner's reasons ----------------------------------------------------------------


def test_the_owners_reasons_are_read_and_each_gets_its_answer() -> None:
    reasons = owner_reasons(RYTU_TASK)
    assert reasons == (
        "they registered but forgot",
        "they don't fully understand what the app does",
        "they have a starting problem",
        "they look for it in the Android/Apple app stores and cannot find it, because it is a "
        "web app added to the home screen.",
    )
    answers = [reason_answer(r) for r in reasons]
    assert answers[0].startswith("remind them")
    assert answers[1].startswith("say in one line what it does")
    assert answers[2].startswith("offer to do it together now")
    assert "where it is found" in answers[3] and "device" in answers[3]
    plan = adoption_framed(LIVE_OUTLINE, reasons=reasons)
    why = plan.step(WHY_KEY)
    assert why is not None
    for reason in reasons:
        assert reason.rstrip(".") in why.intent
    assert "Never an answer or benefit the owner's words do not give" in why.intent


def test_a_clinics_reasons_are_read_the_same_way_and_steps_are_not_reasons() -> None:
    task = (
        "Call patients who have not booked their follow-up. Why they have not booked: "
        "1. they forgot the date. 2. they cannot find the booking page."
    )
    reasons = owner_reasons(task)
    assert reasons == ("they forgot the date.", "they cannot find the booking page.")
    assert reason_answer(reasons[0]).startswith("remind them")
    steps = "Call buyers. 1. Confirm the site visit. 2. Share the location. 3. Thank them."
    assert owner_reasons(steps) == ()


def test_the_reason_field_offers_the_owners_reasons() -> None:
    field = adoption_reason_field(RYTU_TASK)
    assert field.enum_values == [
        "They registered but forgot",
        "They don't fully understand what the app does",
        "They have a starting problem",
        "They look for it in the Android/Apple app stores and cannot find it",
        "Other",
    ]
    offered = shape_suggestions("campaign", Inputs(context="", fields=[], purpose=RYTU_TASK))
    assert offered and offered[0].values == field.enum_values
    # No reasons listed: the general choices.
    plain = adoption_reason_field("Check whether farmers have started using the app.")
    assert "Did not know how to start" in (plain.enum_values or [])


# --- 4. device paths on Pip's own steps ---------------------------------------------------


def test_device_paths_split_pip_planned_steps_and_keep_the_owners() -> None:
    plan = adoption_framed(LIVE_OUTLINE)
    split = device_split(plan, RYTU_TASK)
    install = next(s for s in split.steps if s.name == "Guided install")
    sides = [s for s in split.steps if s.side and s.number == install.number]
    assert [s.key.rsplit("-", 1)[-1] for s in sides] == ["android", "ios"]
    clinic = device_split(CLINIC_OUTLINE, "Patients book on an Android phone or an iPhone.")
    assert any(s.key.endswith("-ios") for s in clinic.steps)
    owners = replace(LIVE_OUTLINE, source="owner")
    assert device_split(owners, RYTU_TASK) == owners


def test_one_line_for_two_devices_is_found() -> None:
    stuck = "Open Google Chrome or Safari and type the address."
    script = _script(_close("Thank them.", examples={"en-IN": StepExamples(stuck=stuck)}))
    assert _ids(script, CLINIC, "two_devices") == ["stages.1.examples.en-IN.stuck"]
    asks = _script(_close("Do you use an Android phone or an iPhone?"))
    assert _ids(asks, CLINIC, "two_devices") == []


# --- 5. screen names only from the owner's words ------------------------------------------


def test_an_invented_screen_path_is_flagged_and_the_owners_kept() -> None:
    step = ConversationStage(
        id="lang",
        name="Language",
        instruction="Help them pick Telugu.",
        step=2,
        procedure=[ProcedureStep(action="Open Settings → Profile", wait_for="They see Profile")],
    )
    assert _ids(_script(step), RYTU, "unknown_label") == ["stages.1.procedure.0.action"]
    told = replace(RYTU, facts=f"{RYTU_FACTS}. Language is changed under Settings, then Profile.")
    assert _ids(_script(step), told, "unknown_label") == []
    clinic = _script(_close('Tap the "Book Now" button.'))
    assert _ids(clinic, CLINIC, "unknown_label") == ["stages.1.instruction"]
    # The platforms' own ways are known labels.
    home = _script(_close('Tap "Add to Home screen".'))
    assert _ids(home, CLINIC, "unknown_label") == []
    assert "name no other, guide in plain words" in STEP_INSTRUCTION


# --- 6. answers from the facts, in the call language --------------------------------------


def test_an_answer_that_ignores_a_fact_is_flagged() -> None:
    script = _script(
        objections=[
            Objection(objection="Is the app free?", response="I do not have that detail."),
            Objection(objection="Do I have to pay?", response="Yes, you have to pay a fee."),
            Objection(objection="Where are you?", response="We are in Hyderabad."),
        ]
    )
    assert _ids(script, RYTU, "ignored_fact") == [
        "objections.0.response",
        "objections.1.response",
    ]
    clinic = _script()
    clinic.stages[0].qa.append(
        ScenarioQa(question="Is there parking?", answer="I don't have that information.")
    )
    assert _ids(clinic, CLINIC, "ignored_fact") == ["stages.0.qa.0.answer"]


def test_a_push_back_answer_is_said_in_the_call_language() -> None:
    english = _script(objections=[Objection(objection="Is it free?", response="Yes, it is free.")])
    assert _ids(english, RYTU, "own_letters") == ["objections.0.response"]
    telugu = _script(
        objections=[Objection(objection="Is it free?", response="అవునండి, రైతులకు ఉచితం.")]
    )
    assert _ids(telugu, RYTU, "own_letters") == []
    assert _ids(english, CLINIC, "own_letters") == []
    # The frame writer is told the language, and keeps an answer written in it.
    brief = ScriptBrief(business_name="Rytu Khata", direction="outbound", language=TE)
    assert f"Call language: {TE}" in frame_request(brief, LIVE_OUTLINE, "Check in.", "")
    frame = parsed_frame(
        {
            "identity": "Helps farmers.",
            "goal": "They use it.",
            "business_line": "A farm app.",
            "outbound_purpose": "Check in.",
            "ending": "Thank them.",
            "objections": [{"objection": "Is it free?", "response": "అవునండి, ఉచితం."}],
        },
        placed=True,
    )
    assert [o.response for o in frame.objections] == ["అవునండి, ఉచితం."]
    assert "where a fact answers it the answer says that fact" in step_writer.FRAME_INSTRUCTION
