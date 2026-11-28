"""An owner's laid-out request reaches every step it describes (D-1059, second pass).

The founder regenerated the Rytu Khata check-in script (campaign 01a1dec5-38ac-7030-898e-
7c4639df7448) with a request laid out under headings: OPENING, STEP 1, HOW IT IS GOING, WHY NOT
YET with five reason -> answer pairs, ADD IT TO THE PHONE with each phone's path, SET-UP STEPS
with the button names, ANSWERS, NEVER and DETAILS TO NOTE
(`tests/fixtures/owner_layouts/rytu_khata_2026_11_28.txt`, rebuilt from the founder's summary).
What came out, kept live at 17:56 UTC on 28 Nov 2026, broke in eleven ways; each mechanism
below is run on that request and on an unrelated business (a clinic's follow-up call, a
school's fee portal), so nothing is tied to one client.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from apps.api.agents import script_checks
from apps.api.agents.owner_plan_shapes import (
    GOING_KEY,
    REASON_FIRST,
    WHY_KEY,
    acts_on_device,
    adoption_framed,
    adoption_reason_field,
    device_split,
    owner_reason_answers,
    owner_reasons,
    why_intent,
    with_noted_details,
)
from apps.api.agents.owner_plan_text import (
    device_ways,
    noted_details,
    owner_answers,
    owner_cases,
    owner_sections,
    says_first,
    section_for,
)
from apps.api.agents.script_lint import CapabilityManifest, LintContext, unbacked_offer
from apps.api.agents.script_plan import PlanStep, ScriptPlan, WayOut
from apps.workers import campaign_script, script_writer, step_writer
from apps.workers.extraction import AssistCapability
from apps.workers.field_suggestions import Inputs, shape_suggestions
from apps.workers.opening_line import WrittenOpening
from apps.workers.script_assist import JsonAnswer, ScriptBrief
from apps.workers.script_context import ScriptContext
from apps.workers.script_writer import (
    OUTLINE_INSTRUCTION,
    WriteRequest,
    owner_cases_kept,
    write_script,
)
from apps.workers.step_writer import (
    FRAME_INSTRUCTION,
    PARTS_INSTRUCTION,
    SAY_FIRST_NOTE,
    STEP_INSTRUCTION,
    StepAsk,
    StepWords,
    frame_request,
    step_request,
)
from calevate_shared.call_script import (
    CallScript,
    ConversationStage,
    FaqEntry,
    Objection,
    ProcedureStep,
    ScenarioQa,
    StepExamples,
)
from calevate_shared.opening_notices import SaidNotices

TE = "te-IN"
HI = "hi-IN"
FOUNDER = (
    Path(__file__).parent / "fixtures" / "owner_layouts" / "rytu_khata_2026_11_28.txt"
).read_text(encoding="utf-8")
RYTU_TASK = (
    "Call farmers who registered for Rytu Khata to check whether they have started using it."
)
RYTU_FACTS = "Rytu Khata is free for farmers. Based in: Hyderabad, Telangana"
RYTU = LintContext(
    manifest=CapabilityManifest(direction="outbound"),
    places_calls=True,
    agent_name="Anjali",
    business_name="Rytu Khata",
    language=TE,
    facts=f"{RYTU_FACTS}\n{FOUNDER}",
    owner_text=f"{RYTU_TASK}\n{FOUNDER}",
)
CLINIC_REQUEST = """Follow-up call for patients seen last month. Plain English.

STEP 1: first say we are calling to check whether you have booked your follow-up visit,
then ask whether they have booked it.
- Booked: go to "Confirm the day"
- Not booked: go to "Why not booked"

WHY NOT BOOKED: one open question, then only the matching answer:
- forgot -> say the doctor asked to see them again within six weeks
- no time -> say Saturday mornings are open
- feeling fine -> say the visit checks the healing even when it feels fine
- other -> offer to book now

BOOK THE VISIT: open the clinic app, tap "Appointments", tap "Book", pick the day.

DETAILS TO NOTE: reason not booked; preferred day (Weekday / Saturday)
"""
CLINIC = LintContext(
    manifest=CapabilityManifest(direction="outbound"),
    places_calls=True,
    agent_name="Meera",
    business_name="Sunrise Clinic",
    language="en-IN",
    facts="Sunrise Clinic, Kukatpally, Hyderabad. Open 9am to 7pm. Saturday mornings are open.",
    owner_text=CLINIC_REQUEST,
)


def _step(key: str, name: str, intent: str, number: int, **kw: Any) -> PlanStep:
    return PlanStep(key=key, name=name, intent=intent, number=number, **kw)


def _ids(script: CallScript, context: LintContext, check: str) -> list[str]:
    return [f.path for f in script_checks.run(script, context, ids=(check,))]


# --- reading the owner's layout ------------------------------------------------------------


def test_the_founder_layout_is_read_part_by_part() -> None:
    sections = owner_sections(FOUNDER)
    names = [s.name for s in sections]
    assert names[:4] == ["OPENING", "STEP 1 (Usage check)", "HOW IT IS GOING", "WHY NOT YET"]
    assert {"ADD IT TO THE PHONE", "SET-UP STEPS", "ANSWERS", "NEVER", "DETAILS TO NOTE"} <= set(
        names
    )
    step_one = section_for(sections, "Check usage", "ask whether they use it", number=1)
    assert step_one is not None
    assert says_first(step_one.body) == (
        "we are calling to check whether they have started using Rytu Khata"
    )
    phone = section_for(sections, "Add it to the phone", "ask Android or iPhone")
    assert phone is not None and phone.name == "ADD IT TO THE PHONE"
    ways = device_ways(phone.body)
    assert "three dots" in ways["android"] and '"Add to Home screen"' in ways["android"]
    assert '"Share"' in ways["ios"] and "Chrome" not in ways["ios"]
    assert owner_answers(FOUNDER) == (
        ("free", "Rytu Khata is free for farmers"),
        ("where to download", "it is not in the store; open rytukhata.com"),
        ("data safe", "say we will find out; promise nothing"),
    )


def test_a_clinic_layout_is_read_the_same_way() -> None:
    sections = owner_sections(CLINIC_REQUEST)
    why = section_for(sections, "Why not booked", "")
    assert why is not None
    assert owner_cases(why.body)[0] == (
        "forgot",
        "say the doctor asked to see them again within six weeks",
    )
    assert says_first(sections[0].body).startswith("we are calling to check whether")


def test_a_request_with_no_headings_has_no_parts() -> None:
    assert owner_sections("Make the opening warmer and shorter, please.") == ()
    assert owner_sections("") == ()


# --- 1. the first step says why it calls --------------------------------------------------


def _live_outline() -> ScriptPlan:
    """The outline the 28 Nov regeneration followed: the owner's names, its own status step
    first, "How it is going" after the set-up, a generic install beside the phone step."""
    return ScriptPlan(
        steps=(
            _step(
                "check-usage",
                "Check usage",
                "Ask whether they have added Rytu Khata to their phone home screen and use it.",
                1,
                ways_out=(
                    WayOut("They use it already", GOING_KEY),
                    WayOut("They have not added it", WHY_KEY),
                ),
                owners=True,
            ),
            _step(WHY_KEY, "Why not yet", "Ask why they have not started.", 2, owners=True),
            _step(
                "add-it-to-the-phone",
                "Add it to the phone",
                "Ask Android or iPhone, then give only that phone's steps to add Rytu Khata to "
                "the home screen from rytukhata.com.",
                3,
                owners=True,
            ),
            _step(
                "guided-install",
                "Guided install",
                "Guide them to open the browser, type rytukhata.com and tap Add to Home screen.",
                4,
                owners=True,
            ),
            _step("sign-in", "Sign in", "Guide them to tap the icon and log in.", 5, owners=True),
            _step(GOING_KEY, "How it is going", "Ask how it is going.", 6, owners=True),
            _step("close", "Close", "Thank them and say goodbye.", 7, owners=True),
        ),
        source="outline",
    )


def test_an_outline_with_its_own_check_steps_is_shaped_in_place() -> None:
    reasons = owner_reasons(FOUNDER)
    answers = owner_reason_answers(FOUNDER)
    plan = adoption_framed(
        _live_outline(), reason_label="Why not using yet", reasons=reasons, answers=answers
    )
    keys = [s.key for s in plan.steps]
    # "How it is going" sits right after the first step, as its side step, and goes on to the
    # close: it is no longer asked after the set-up (the `order` warning of 28 Nov 2026).
    assert keys[:3] == ["check-usage", GOING_KEY, WHY_KEY]
    going = plan.step(GOING_KEY)
    assert going is not None and going.side and going.otherwise == "close"
    first = plan.steps[0]
    assert first.intent.startswith(REASON_FIRST)
    why = plan.step(WHY_KEY)
    assert why is not None and why.collect == ("Why not using yet",)
    assert "remind in one sentence what Rytu Khata does" in why.intent
    assert "it isn't in the store, we add it from rytukhata.com" in why.intent
    # No step is laid twice.
    assert len(keys) == len(set(keys)) == len(_live_outline().steps)


def _ask(plan: ScriptPlan, key: str, *, owner_words: str = "") -> StepAsk:
    step = plan.step(key)
    assert step is not None
    return StepAsk(
        brief=ScriptBrief(business_name="X", direction="outbound", language=TE),
        plan=plan,
        step=step,
        languages=(TE,),
        opening="",
        owner_words=owner_words,
    )


@pytest.mark.parametrize(
    ("request_text", "name"),
    [(FOUNDER, "Check usage"), (CLINIC_REQUEST, "Check the visit")],
)
def test_a_step_the_owner_says_to_open_with_the_reason_is_told_so(
    request_text: str, name: str
) -> None:
    plan = ScriptPlan(
        steps=(
            _step("one", name, "Ask whether they have done it.", 1),
            _step("close", "Close", "Thank them.", 2),
        ),
        source="outline",
    )
    section = section_for(owner_sections(request_text), name, "", number=1)
    assert section is not None
    text = step_request(_ask(plan, "one", owner_words=section.body))
    said = says_first(section.body)
    assert SAY_FIRST_NOTE.format(said=said) in text
    assert "first SAY" in text or "first say" in text


@pytest.mark.parametrize(
    ("context", "asking", "stating"),
    [
        (
            RYTU,
            "మీరు రైతు ఖాతా వాడటం మొదలుపెట్టారా?",
            "మీరు రైతు ఖాతా వాడటం మొదలుపెట్టారో లేదో తెలుసుకోవడానికి కాల్ చేశాను. మొదలుపెట్టారా?",
        ),
        (
            CLINIC,
            "Have you booked your follow-up visit?",
            "I am calling to check whether you have booked your follow-up. Have you booked it?",
        ),
    ],
)
def test_a_first_step_that_asks_before_saying_why_is_flagged(
    context: LintContext, asking: str, stating: str
) -> None:
    tag = context.language

    def script(turn: str, instruction: str) -> CallScript:
        return CallScript(
            schema_version=2,
            stages=[
                ConversationStage(
                    id="one",
                    name="Where they are",
                    instruction=instruction,
                    step=1,
                    examples={tag: StepExamples(turns=[turn])},
                ),
            ],
        )

    bare = script(asking, "Ask whether they have started.")
    assert set(_ids(bare, context, "reason_unstated")) == {
        "stages.0.instruction",
        f"stages.0.examples.{tag}.turns.0",
    }
    said = script(stating, "Say this call is to check whether they have started, then ask.")
    assert _ids(said, context, "reason_unstated") == []
    # The writer repairs it: the finding is one its rounds rewrite.
    assert any("asks before saying why" in f for f in script_checks.writer_findings(bare, context))


# --- 2. the owner's cases survive into the step --------------------------------------------


def test_the_owners_reasons_and_answers_are_read_from_their_own_why_part() -> None:
    assert owner_reasons(FOUNDER) == (
        "forgot",
        "don't understand",
        "didn't know how to start",
        "looked in the Play Store or App Store",
    )
    intent = why_intent(owner_reasons(FOUNDER), owner_reason_answers(FOUNDER))
    assert '"forgot": remind in one sentence what Rytu Khata does.' in intent
    assert '"didn\'t know how to start": say "we\'ll do it together now".' in intent
    clinic = owner_reasons(CLINIC_REQUEST)
    assert clinic == ("forgot", "no time", "feeling fine")


def test_the_reason_detail_offers_the_owners_reasons() -> None:
    field = adoption_reason_field(FOUNDER)
    assert field.enum_values == [
        "Forgot",
        "Don't understand",
        "Didn't know how to start",
        "Looked in the Play Store or App Store",
        "Other",
    ]


@pytest.mark.parametrize("request_text", [FOUNDER, CLINIC_REQUEST])
def test_each_owner_case_is_laid_into_the_step_in_their_words(request_text: str) -> None:
    section = next(s for s in owner_sections(request_text) if s.name.startswith("WHY"))
    model_said = StepWords(
        instruction="Ask why.",
        qa=(ScenarioQa(question="forgot", answer="Tell them about it."),),
    )
    laid = owner_cases_kept(section.body, model_said)
    cases = owner_cases(section.body)
    assert [(q.question, q.answer) for q in laid.qa] == [(when, said) for when, said in cases]
    # A case that only routes the call is a way out, never an answer.
    step_one = owner_sections(request_text)[1 if request_text is FOUNDER else 0]
    assert owner_cases_kept(step_one.body, model_said) == model_said


# --- 3. device paths: only a step that acts, each complete, no twin ------------------------


def test_a_status_step_is_never_split_and_the_acting_step_gets_the_owners_paths() -> None:
    plan = device_split(_live_outline(), f"{RYTU_TASK} {FOUNDER}", owner_text=FOUNDER)
    keys = [s.key for s in plan.steps]
    assert not any(k.startswith("check-usage-") for k in keys)
    assert "guided-install" not in keys
    android = plan.step("add-it-to-the-phone-android")
    ios = plan.step("add-it-to-the-phone-ios")
    assert android is not None and ios is not None
    assert "three dots at the top right" in android.intent
    assert '"Add to Home screen"' in android.intent and "Safari" not in android.intent
    assert '"Share" at the bottom' in ios.intent
    # The way to the merged generic step goes to the step that holds its task.
    assert not any(w.to == "guided-install" for s in plan.steps for w in s.ways_out)


def test_a_school_portal_split_uses_the_platform_way_to_its_end() -> None:
    plan = ScriptPlan(
        steps=(
            _step("check", "Check payment", "Check whether they have paid the term fee.", 1),
            _step(
                "add-portal",
                "Add the portal",
                "Help them add the fee portal to the home screen.",
                2,
            ),
            _step("close", "Close", "Thank them.", 3),
        ),
        source="outline",
    )
    split = device_split(plan, "Parents use Android phones and iPhones.")
    assert not acts_on_device(plan.steps[0])
    android = split.step("add-portal-android")
    assert android is not None and '"Add to Home screen"' in android.intent
    assert "go on until its last action is done" in android.intent


@pytest.mark.parametrize(
    ("context", "name", "procedure", "short"),
    [
        (
            RYTU,
            "Add it to the phone on Android phone",
            ["Open Chrome", "Type rytukhata.com"],
            True,
        ),
        (
            RYTU,
            "Add it to the phone on Android phone",
            [
                "Open Chrome",
                "Type rytukhata.com",
                "Tap the three dots at the top right",
                'Tap "Add to Home screen"',
            ],
            False,
        ),
        (
            replace(CLINIC, owner_text=""),
            "Add the portal on iPhone",
            ["Open Safari", "Open the portal"],
            True,
        ),
    ],
)
def test_a_device_path_that_stops_early_is_flagged(
    context: LintContext, name: str, procedure: list[str], short: bool
) -> None:
    script = CallScript(
        schema_version=2,
        stages=[
            ConversationStage(
                id="dev",
                name=name,
                instruction="Add it to the home screen.",
                step=1,
                procedure=[ProcedureStep(action=a) for a in procedure],
            )
        ],
    )
    assert bool(_ids(script, context, "device_path_short")) is short


# --- 4 and 9. invented answers in Telugu, Hindi and romanised quick facts ------------------

LIVE_FREE = ("దీనికి ఏమైనా డబ్బులు కట్టాలా?", "ఇది ఒక ఫ్రీ సపోర్ట్ సర్వీస్")
LIVE_SAFE = ("నా డేటా సేఫ్ గానే ఉంటుందా?", "అవునండి, మీ డేటా చాలా సేఫ్ గా ఉంటుంది")
LIVE_FAQS = [
    FaqEntry(
        question="Na data safe gaane untundha?", answer="Avunandi, me data chala safe ga untundi."
    ),
    FaqEntry(question="App free na?", answer="Idhi free ga use chesukovachhu andi."),
]


def test_the_two_live_telugu_answers_are_caught() -> None:
    script = CallScript(
        schema_version=2,
        objections=[
            Objection(objection=LIVE_FREE[0], response=LIVE_FREE[1]),
            Objection(objection=LIVE_SAFE[0], response=LIVE_SAFE[1]),
        ],
    )
    # The owner's own words are among the facts, "data safe -> say we will find out" included:
    # naming the question backs no reassurance.
    assert _ids(script, RYTU, "unbacked_offer") == ["objections.0.response"]
    assert _ids(script, RYTU, "unbacked_assurance") == ["objections.1.response"]


def test_the_hindi_forms_are_caught_too() -> None:
    hindi = replace(RYTU, language=HI)
    script = CallScript(
        schema_version=2,
        objections=[
            Objection(objection="क्या पैसे लगेंगे?", response="यह एक फ्री सर्विस है।"),
            Objection(objection="मेरा डेटा सुरक्षित है?", response="हाँ जी, आपका डेटा पूरी तरह सेफ है।"),
        ],
    )
    assert _ids(script, hindi, "unbacked_offer") == ["objections.0.response"]
    assert _ids(script, hindi, "unbacked_assurance") == ["objections.1.response"]


def test_a_fact_that_states_it_backs_it() -> None:
    backed = replace(RYTU, facts="Your data is kept safe and never shared.")
    script = CallScript(
        schema_version=2, objections=[Objection(objection=LIVE_SAFE[0], response=LIVE_SAFE[1])]
    )
    assert _ids(script, backed, "unbacked_assurance") == []
    # Naming a team is not offering support; only a fact that offers it backs it.
    assert unbacked_offer(LIVE_FREE[1], "Our team will call you back.") is not None
    assert unbacked_offer(LIVE_FREE[1], "Free support for every farmer.") is None


def test_the_live_quick_facts_are_checked_like_push_back_answers() -> None:
    script = CallScript(schema_version=2, faqs=LIVE_FAQS)
    assert _ids(script, RYTU, "unbacked_assurance") == ["faqs.0.answer"]
    # "free" is backed by the fact that it is free for farmers, so only the letters are wrong.
    assert _ids(script, RYTU, "unbacked_offer") == []
    romanised = {f.path for f in script_checks.run(script, RYTU) if f.path.startswith("faqs.")}
    assert romanised >= {"faqs.0.answer", "faqs.1.answer"}
    assert all(
        f.path.startswith("faqs.")
        for f in script_checks.run(script, RYTU, ids=("romanised_instruction",))
    )


def test_the_frame_writer_is_told_the_owners_answers() -> None:
    text = frame_request(
        ScriptBrief(business_name="Rytu Khata", direction="outbound", language=TE),
        _live_outline(),
        RYTU_TASK,
        "",
        owner_answers(FOUNDER),
    )
    assert '"data safe": say we will find out; promise nothing' in text
    assert "never a street address or PIN code" in FRAME_INSTRUCTION
    assert "never the task it will do" in FRAME_INSTRUCTION


# --- 5. screen names: the owner's are theirs, a step's lines keep to its own ---------------


def _language_step(turn: str, tag: str = TE) -> CallScript:
    return CallScript(
        schema_version=2,
        stages=[
            ConversationStage(
                id="language",
                name="Language",
                instruction="Set the language.",
                step=1,
                procedure=[
                    ProcedureStep(action='Tap "Profile"'),
                    ProcedureStep(action='Tap "Select Language"'),
                    ProcedureStep(action='Tap "Telugu"', wait_for="The app shows Telugu"),
                ],
                examples={tag: StepExamples(turns=[turn])},
            )
        ],
    )


def test_the_owners_own_screen_names_are_not_unknown() -> None:
    script = _language_step('ఇప్పుడు "Profile" నొక్కండి.')
    assert _ids(script, RYTU, "unknown_label") == []
    # Without the owner's request the same names are unknown: the request is what names them.
    bare = replace(RYTU, facts=RYTU_FACTS, owner_text="")
    assert "stages.0.procedure.0.action" in _ids(script, bare, "unknown_label")


@pytest.mark.parametrize(
    ("turn", "tag", "flagged"),
    [
        ("ఇప్పుడు Settings ఓపెన్ చేయండి.", TE, True),
        ('ఇప్పుడు "Settings" నొక్కండి.', TE, True),
        ('ఇప్పుడు "Profile" నొక్కండి.', TE, False),
        ("Rytu Khata లో Profile నొక్కండి.", TE, False),
        ("Now tap Reports at the top.", "en-IN", False),
        ('Now tap the "Reports" button.', "en-IN", True),
    ],
)
def test_a_line_naming_another_screen_than_its_actions_is_flagged(
    turn: str, tag: str, flagged: bool
) -> None:
    found = _ids(_language_step(turn, tag), RYTU, "label_mismatch")
    assert bool(found) is flagged


# --- 6. details to note --------------------------------------------------------------------


def _inputs(purpose: str) -> Inputs:
    return Inputs(context="", fields=[], purpose=purpose)


def test_the_founders_details_to_note_are_offered_typed() -> None:
    offered = shape_suggestions("campaign", _inputs(f"{RYTU_TASK}\n{FOUNDER}"))
    by_label = {s.field_label: s for s in offered}
    assert set(by_label) == {"Why not using yet", "Which phone", "How far they got"}
    assert by_label["Which phone"].values == ["Android", "iPhone", "Other"]
    assert by_label["How far they got"].field is not None
    assert by_label["How far they got"].field.type == "text"
    assert by_label["Why not using yet"].values[0] == "Forgot"


def test_a_clinics_details_to_note_are_offered_on_a_line_too() -> None:
    offered = shape_suggestions("line", _inputs(CLINIC_REQUEST))
    assert [(s.field_label, s.values) for s in offered] == [
        ("Reason not booked", []),
        ("Preferred day", ["Weekday", "Saturday", "Other"]),
    ]
    assert noted_details("Make it warmer.") == ()


def test_an_accepted_detail_is_collected_by_the_step_that_asks_it() -> None:
    plan = device_split(_live_outline(), f"{RYTU_TASK} {FOUNDER}", owner_text=FOUNDER)
    noted = with_noted_details(plan, ("Which phone", "How far they got"))
    phone = noted.step("add-it-to-the-phone")
    assert phone is not None and phone.collect == ("Which phone",)
    assert not any("How far they got" in s.collect for s in noted.steps)
    assert noted.close is not None and noted.close.collect == ()


# --- 7. "I will note it, do it" ------------------------------------------------------------

LIVE_MIXED = "మీరు అమ్మిన పంట విలువను అక్కడ note చేసుకుంటాను చేయండి"


@pytest.mark.parametrize(
    ("line", "tag", "mixed"),
    [
        (LIVE_MIXED, TE, True),
        ("మీరు అమ్మిన పంట విలువను అక్కడ ఎంటర్ చేయండి.", TE, False),
        ("నేను మీ వివరాలు నోట్ చేసుకుంటాను.", TE, False),
        ("अब मैं नोट करूँगा कीजिए", HI, True),
        ("अब राशि दर्ज कीजिए।", HI, False),
    ],
)
def test_a_line_mixing_i_will_and_you_do_is_flagged_and_repaired(
    line: str, tag: str, mixed: bool
) -> None:
    script = CallScript(
        schema_version=2,
        stages=[
            ConversationStage(
                id="sale",
                name="Sale",
                instruction="Enter the sale.",
                step=1,
                examples={tag: StepExamples(turns=[line])},
            )
        ],
    )
    context = replace(RYTU, language=tag)
    assert bool(_ids(script, context, "mixed_person")) is mixed
    if mixed:
        assert any("says both" in f for f in script_checks.writer_findings(script, context))


# --- 8. size: the writer's own repetition goes first ---------------------------------------


def test_repetition_is_trimmed_before_any_example_the_call_needs() -> None:
    turns = ["మీ ఫోన్ లో యాప్ ఓపెన్ చేయండి.", "మీ ఫోన్ లో యాప్ ఓపెన్ చేయండి అండి.", "ఐకాన్ నొక్కండి."]
    script = CallScript(
        schema_version=2,
        objections=[Objection(objection="Is it free?", response="Yes, free for farmers.")],
        stages=[
            ConversationStage(
                id="talk",
                name="Talk",
                instruction="Ask how it is going.",
                step=1,
                examples={TE: StepExamples(turns=turns, confused=turns[0], stuck="చిన్న సూచన.")},
                qa=[
                    ScenarioQa(question="Is it free?", answer="Yes."),
                    ScenarioQa(question="Where is it?", answer="On the web."),
                ],
            )
        ],
    )
    trimmed = campaign_script.trimmed_repetition(script, 10_000)
    assert trimmed is not None
    stage = trimmed.stages[0]
    said = stage.examples[TE]
    assert said.turns == [turns[0], turns[2]]
    assert said.confused == "" and said.stuck == ""
    assert [q.question for q in stage.qa] == ["Where is it?"]
    # Nothing repeated: nothing taken.
    assert campaign_script.trimmed_repetition(trimmed, 10_000) is None


# --- 10 and 11. why it calls, and where the business is ------------------------------------

LIVE_PURPOSE = (
    "I am calling to help you install the Rytu Khata application on your phone so you can "
    "easily track your farm expenses and sales."
)


@pytest.mark.parametrize(
    ("context", "purpose", "flagged"),
    [
        (RYTU, LIVE_PURPOSE, True),
        (RYTU, "We are checking whether you have started using Rytu Khata.", False),
        (CLINIC, "I am calling to get you set up on our patient app.", True),
        (CLINIC, "We are checking whether you have booked your follow-up visit.", False),
    ],
)
def test_the_reason_for_calling_is_the_reason_not_the_task(
    context: LintContext, purpose: str, flagged: bool
) -> None:
    script = CallScript(schema_version=2, outbound_purpose=purpose)
    found = script_checks.run(script, context, ids=("task_first_opening",))
    assert [(f.path, f.severity) for f in found] == (
        [("outbound_purpose", "block")] if flagged else []
    )


def test_a_place_the_owner_did_not_name_and_a_street_address_are_flagged() -> None:
    live = CallScript(
        schema_version=2,
        business_line="Rytu Khata is a farm accounts app located in Guntur 522007.",
    )
    assert _ids(live, RYTU, "place_conflict") == ["business_line"]
    assert _ids(live, RYTU, "business_address") == ["business_line"]
    same = CallScript(schema_version=2, business_line="A farm accounts app from Hyderabad.")
    assert _ids(same, RYTU, "place_conflict") == []
    assert _ids(same, RYTU, "business_address") == []
    clinic = CallScript(schema_version=2, business_line="A family clinic in Kukatpally.")
    clinic_context = replace(CLINIC, owner_text="Follow-up call for patients in Kukatpally.")
    assert _ids(clinic, clinic_context, "place_conflict") == []
    asked = replace(RYTU, owner_text=f"{FOUNDER}\nSay our address on calls.")
    assert _ids(live, asked, "business_address") == []


def test_a_place_conflict_is_the_owners_to_settle() -> None:
    assert not script_checks.BY_ID["place_conflict"].heals
    live = CallScript(schema_version=2, business_line="An app located in Guntur.")
    assert not any(
        f.startswith("business_line") and "same place" in f
        for f in script_checks.writer_findings(live, RYTU)
    )


# --- the whole writer on the founder's request ---------------------------------------------

_OUTLINE = {
    "steps": [
        {
            "name": "Check usage",
            "does": "First say we are calling to check whether they have started using Rytu "
            "Khata, then ask whether they have added it to their phone home screen",
            "outcome": "They said whether they use it",
            "ways_out": [
                {"when": "They use it already", "to": "How it is going"},
                {"when": "They have not added it", "to": "Why not yet"},
            ],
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
            "name": "Add to phone",
            "does": "Ask Android or iPhone, then give only that phone's steps to add it to "
            "the home screen",
            "outcome": "The icon is on the home screen",
            "ways_out": [],
            "tasks": [],
        },
        {
            "name": "Guided install",
            "does": "Guide them to open the browser, type rytukhata.com and tap Add to Home screen",
            "outcome": "It is installed",
            "ways_out": [],
            "tasks": [],
        },
        {
            "name": "Language",
            "does": "Guide them to set the language to Telugu",
            "outcome": "The app is in Telugu",
            "ways_out": [],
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
            "name": "Close",
            "does": "Thank them and say goodbye",
            "outcome": "The call is over",
            "ways_out": [],
            "tasks": [],
        },
    ]
}


def _step_answer(description: str) -> dict[str, Any]:
    name = re.search(r'THIS STEP: "([^"]+)"', description)
    step = name.group(1) if name else ""
    again = "Write the step again" in description
    procedure: list[dict[str, str]] = []
    turns = ["సరే అండి, చూద్దాం.", "ఇప్పుడు మొదలుపెడదాం.", "ఒక్క నిమిషం అండి."]
    instruction = f"Do {step.casefold()}."
    if step == "Check usage":
        if again:
            instruction = "Say this call is to check whether they have started, then ask."
            turns = [
                "మీరు రైతు ఖాతా వాడుతున్నారో లేదో తెలుసుకోవడానికి కాల్ చేశాను. వాడుతున్నారా?",
                "మీరు మొదలుపెట్టారో లేదో తెలుసుకోవడానికి కాల్ చేశాను. మొదలుపెట్టారా?",
                "వాడుతున్నారో తెలుసుకోవడానికి కాల్ చేశాను. వాడుతున్నారా?",
            ]
        else:
            instruction = "Ask whether they have started using it."
            turns = ["మీరు రైతు ఖాతా వాడుతున్నారా?", "మొదలుపెట్టారా అండి?", "వాడుతున్నారా?"]
    elif step == "Language":
        procedure = [
            {"action": 'Tap "Profile"', "wait_for": ""},
            {"action": 'Tap "Select Language"', "wait_for": ""},
            {"action": 'Tap "Telugu"', "wait_for": "The app shows Telugu"},
        ]
        first = 'ఇప్పుడు "Profile" నొక్కండి.' if again else "ఇప్పుడు Settings ఓపెన్ చేయండి."
        turns = [first, '"Profile" నొక్కండి అండి.', 'పైన "Profile" నొక్కండి.']
    return {
        "instruction": instruction,
        "procedure": procedure,
        "examples": {TE: {"turns": turns, "confused": "", "stuck": "", "busy": ""}},
        "qa": [],
    }


_FIXED_PARTS = {
    "outbound_purpose": "We are checking whether you have started using Rytu Khata.",
    "business_line": "Rytu Khata is a farm accounts app for farmers.",
    "objections.0.response": "రైతు ఖాతా రైతులకు ఉచితం.",
    "objections.1.response": "దాని గురించి వివరాలు నా దగ్గర లేవు అండి.",
}


async def test_the_founders_request_is_written_to_the_owners_layout(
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
                "business_line": "Rytu Khata is a farm accounts app located in Guntur 522007.",
                "outbound_purpose": LIVE_PURPOSE,
                "ending": "Thank them and say goodbye.",
                "objections": [
                    {"objection": LIVE_FREE[0], "response": LIVE_FREE[1]},
                    {"objection": LIVE_SAFE[0], "response": LIVE_SAFE[1]},
                ],
            }
        elif instruction == PARTS_INSTRUCTION:
            paths = re.findall(r"^([\w.]+): ", description, re.MULTILINE)
            raw = {"parts": [{"path": p, "text": _FIXED_PARTS.get(p, "Fixed.")} for p in paths]}
        else:
            raw = {"steps": []}
        return JsonAnswer(
            value=kw["parse"](raw), capability=AssistCapability(available=True), model="fake"
        )

    async def opening(_brief: ScriptBrief, **_kw: Any) -> JsonAnswer[WrittenOpening]:
        line = (
            "{{lead_name}} గారు, Rytu Khata నుండి Anjali మాట్లాడుతున్నాను. మీరు మా దగ్గర నమోదు "
            "చేసుకున్నారు. ఇప్పుడు మాట్లాడటానికి వీలుగా ఉందా?"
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
            agent_name="Anjali",
            direction="outbound",
            language=TE,
            facts=tuple(RYTU_FACTS.split(". ")),
        ),
        main_task=RYTU_TASK,
        saved=None,
        asked_from=None,
        instruction=FOUNDER,
    )
    result = await write_script(WriteRequest("whole", context, time.monotonic()))
    script = result.script
    ids = [s.id for s in script.stages]
    # 1: how it is going right after the first step; the first step says why it calls.
    assert ids[:3] == ["check-usage", GOING_KEY, WHY_KEY]
    first = script.stages[0]
    assert "తెలుసుకోవడానికి" in first.examples[TE].turns[0]
    # 2: the why step carries the owner's answers in their words.
    why = script.stages[2]
    assert ("forgot", "remind in one sentence what Rytu Khata does") in [
        (q.question, q.answer) for q in why.qa
    ]
    # 3: no split usage check, no generic install; each phone's own path.
    assert not any(i.startswith("check-usage-") for i in ids)
    assert "guided-install" not in ids
    assert {"add-to-phone-android", "add-to-phone-ios"} <= set(ids)
    step_asks = [d for i, d in asked if i == STEP_INSTRUCTION]
    android = next(d for d in step_asks if 'THIS STEP: "Add to phone on Android' in d)
    assert "three dots" in android and "Safari" not in android.split("THIS STEP")[1]
    # 5: each step is shown its own part of the request; the language step's lines keep to
    # its actions after one round.
    language = next(d for d in step_asks if 'THIS STEP: "Language"' in d)
    assert '"Select Language"' in language
    stage = next(s for s in script.stages if s.id == "language")
    assert all("Settings" not in t for t in stage.examples[TE].turns)
    # 4, 10, 11: the frame's invented answers, task-first purpose and address are repaired.
    assert script.outbound_purpose == _FIXED_PARTS["outbound_purpose"]
    assert script.business_line == _FIXED_PARTS["business_line"]
    assert [o.response for o in script.objections] == [
        _FIXED_PARTS["objections.0.response"],
        _FIXED_PARTS["objections.1.response"],
    ]
    frame = next(d for i, d in asked if i == FRAME_INSTRUCTION)
    assert '"free": Rytu Khata is free for farmers' in frame
    # None of these blocks the script from going live any more (the fake's own filler turns
    # are not under test).
    ours = ("unbacked_offer", "unbacked_assurance", "task_first_opening", "later_promise")
    found = script_checks.run(script, script_writer.writer_lint(context), ids=ours)
    assert found == []
    json.dumps(script.model_dump(mode="json"))
