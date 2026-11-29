"""Offline golden set for the script writer's grounding (AI accuracy lane, 29 Nov 2026).

What it pins, each against `tests/fixtures/script_generation_accuracy/grounding_cases.json`:

- a step answer the writer returns is judged tied to the facts and sources, or not, exactly
  as the golden label says, for businesses of several kinds (`script_lint.unsupported_answer`);
- a figure is compared by value whatever script its digits are in (`unknown_figure`);
- a step's and the frame's request carry the owner's facts whole and the ones about that
  step first, so the business's own facts (D-1071) reach the writer past a long profile;
- the writer rewrites its own invented figure and its own break of an owner's rule, while
  the healer of a saved script still never does (`Check.writer_repairs`);
- the practice judge reads the business facts the agent holds.

No model is called: every check here is code.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from apps.api.agents import script_checks
from apps.api.agents.call_rules import FACT_LABELS_RULE, judge_rules
from apps.api.agents.script_lint import (
    LintContext,
    owner_prohibitions,
    unknown_figure,
    unsupported_answer,
    unsupported_answer_problems,
)
from apps.api.agents.script_plan import plan_from_script
from apps.api.agents.test_conversations import AgentBrief
from apps.workers import step_writer
from apps.workers.agent_test_ai import brief_text
from apps.workers.script_assist import ScriptBrief
from apps.workers.script_context import ScriptContext
from apps.workers.script_writer import checked
from apps.workers.step_writer import FACTS_BUDGET, StepAsk, facts_for, frame_request, step_request
from calevate_shared.call_script import (
    CallScript,
    ConversationStage,
    ScenarioQa,
    StepExamples,
)

CASES = json.loads(
    (
        Path(__file__).parent / "fixtures" / "script_generation_accuracy" / "grounding_cases.json"
    ).read_text(encoding="utf-8")
)
EN = "en-IN"


# --- step answers ----------------------------------------------------------------------


@pytest.mark.parametrize("case", CASES["answers"], ids=lambda c: c["id"])
def test_a_step_answer_is_judged_grounded_as_the_golden_label_says(case: dict[str, Any]) -> None:
    found = unsupported_answer(case["question"], case["answer"], case["grounding"])
    assert ("unsupported" if found else "supported") == case["expect"]


def test_the_answer_set_scores_full_precision_and_recall() -> None:
    """The set holds both kinds, so a guard that flags everything or nothing fails it."""
    labels = [c["expect"] for c in CASES["answers"]]
    assert labels.count("unsupported") >= 5 and labels.count("supported") >= 5
    flagged = {
        c["id"]
        for c in CASES["answers"]
        if unsupported_answer(c["question"], c["answer"], c["grounding"])
    }
    invented = {c["id"] for c in CASES["answers"] if c["expect"] == "unsupported"}
    assert flagged == invented


def test_the_business_and_agent_names_tie_no_claim() -> None:
    grounding = f"{CASES['answers'][2]['grounding']} Ravi Traders."
    said = "Ravi Traders gives free tea."
    assert unsupported_answer("Anything else?", said, grounding) is None
    assert unsupported_answer("Anything else?", said, grounding, names=("Ravi Traders",))


# --- figures ---------------------------------------------------------------------------


@pytest.mark.parametrize("case", CASES["figures"], ids=lambda c: c["id"])
def test_a_figure_is_compared_by_value_in_any_script(case: dict[str, Any]) -> None:
    assert unknown_figure(case["line"], case["facts"]) == case["expect"]


# --- the facts a request carries --------------------------------------------------------


@pytest.mark.parametrize("case", CASES["facts_selection"], ids=lambda c: c["id"])
def test_a_request_carries_whole_facts_about_its_step(case: dict[str, Any]) -> None:
    facts = case["facts"]
    # The old cut: the first FACTS_BUDGET characters of all of them, which lost these.
    assert not all(f in "; ".join(facts)[:FACTS_BUDGET] for f in case["must_include"])
    shown = facts_for(facts, case["about"])
    assert set(case["must_include"]) <= set(shown)
    assert set(shown) <= set(facts), "every fact shown is one of the owner's, whole"
    assert [f for f in facts if f in shown] == list(shown), "in the owner's order"
    assert len("; ".join(shown)) <= FACTS_BUDGET


def _context(facts: tuple[str, ...], **changes: Any) -> ScriptContext:
    base = ScriptContext(
        tenant_id=uuid4(),
        kind="line",
        holder_id=uuid4(),
        agent_id=uuid4(),
        brief=ScriptBrief(
            business_name="Sunrise Solar",
            agent_name="Meera",
            direction="inbound",
            language=EN,
            facts=facts,
        ),
        main_task="Answer callers asking about solar heaters, rooftop panels and subsidies.",
        saved=None,
        asked_from=None,
    )
    return replace(base, **changes)


def _script(*stages: ConversationStage) -> CallScript:
    return CallScript(
        schema_version=2,
        opening_line="Sunrise Solar, this is Meera. How can I help?",
        stages=list(stages),
    )


def _stage(sid: str, name: str, instruction: str, **kw: Any) -> ConversationStage:
    return ConversationStage(id=sid, name=name, instruction=instruction, **kw)


def test_a_step_request_shows_the_business_fact_its_step_needs_and_the_label_rule() -> None:
    case = CASES["facts_selection"][0]
    facts = (*case["facts"], "Serves: the city and nearby villages")
    context = _context(facts)
    script = _script(
        _stage("ask", "Subsidy question", "Explain who handles the rooftop subsidy paperwork."),
        _stage("close", "Close", "Thank them and say goodbye."),
    )
    plan = plan_from_script(script)
    ask = StepAsk(
        brief=context.written_brief(),
        plan=plan,
        step=plan.steps[0],
        languages=(EN,),
        opening=script.opening_line,
        main_task=context.main_task,
    )
    text = step_request(ask)
    assert case["must_include"][0] in text
    assert len(text) + len(step_writer.STEP_INSTRUCTION) < 5_000
    labelled = step_request(
        replace(ask, step=replace(plan.steps[0], intent="Say which villages are served."))
    )
    assert "Serves: the city and nearby villages" in labelled
    assert FACT_LABELS_RULE in labelled


def test_the_frame_request_carries_whole_facts_about_the_call() -> None:
    case = CASES["facts_selection"][1]
    context = _context(tuple(case["facts"]))
    script = _script(_stage("visit", "Breakdown visit", "Give the breakdown visit charge."))
    text = frame_request(
        context.written_brief(),
        plan_from_script(script),
        "Answer lift breakdown calls: the visit charge and how fast a technician comes.",
        "",
    )
    for fact in case["must_include"]:
        assert fact in text


# --- the writer repairs what it invented; the healer still does not --------------------


def test_the_writer_rewrites_its_invented_figure_but_the_healer_leaves_it_to_the_owner() -> None:
    script = _script(
        _stage(
            "price",
            "Price",
            "Tell them the price of the heater.",
            examples={EN: StepExamples(turns=["The heater is 21999 rupees.", "a", "b"])},
        )
    )
    lint = LintContext(language=EN, facts="Product: Solar water heater 100 litre - Rs 18500")
    path = "stages.0.examples.en-IN.turns.0"
    assert any(p.startswith(path) for p in script_checks.writer_findings(script, lint))
    assert not any(p.startswith(path) for p in script_checks.repairs(script, lint))


def test_the_writer_rewrites_its_own_break_of_an_owner_rule_but_the_healer_does_not() -> None:
    rule = "Never promise a call-back time."
    script = _script(
        _stage(
            "help",
            "Help",
            "Answer what they ask.",
            examples={EN: StepExamples(turns=["We will call you back at 5 PM today.", "a", "b"])},
        )
    )
    lint = LintContext(language=EN, facts=rule, owner_rules=owner_prohibitions([rule]))
    path = "stages.0.examples.en-IN.turns.0"
    assert any(p.startswith(path) for p in script_checks.writer_findings(script, lint))
    assert not any(p.startswith(path) for p in script_checks.repairs(script, lint))


def test_the_writer_sends_back_a_step_answer_no_fact_or_source_gives() -> None:
    case = CASES["facts_selection"][0]
    invented = ScenarioQa(question="Do you clean panels?", answer="Yes, monthly washing is free.")
    grounded = ScenarioQa(
        question="Who does the subsidy paperwork?",
        answer="The government subsidy paperwork for rooftop panels is handled for you.",
    )
    script = _script(
        _stage("ask", "Questions", "Answer their question.", qa=[grounded, invented]),
    )
    context = _context(tuple(case["facts"]))
    found = {p.partition(": ")[0] for p in checked(script, context) if "no fact or source" in p}
    assert found == {"stages.0.qa.1.answer"}
    # A saved script's own answer is the owner's: a change does not send it back.
    assert not [p for p in checked(script, context, before=script) if ".qa." in p]


def test_unsupported_answers_read_the_owner_words_too() -> None:
    script = _script(
        _stage(
            "ask",
            "Questions",
            "Answer their question.",
            qa=[ScenarioQa(question="Is pickup free?", answer="Pickup and drop come free.")],
        )
    )
    facts = (
        "Service: Full service. Service: Oil change. Service: Wheel alignment. Service: "
        "Battery check. Open: 8am to 6pm, all days. Address: Garage Lane, near the market. "
        "Booking: by phone."
    )
    bare = LintContext(language=EN, facts=facts)
    assert unsupported_answer_problems(script, bare)
    owned = replace(bare, owner_text="Pickup and drop is free with a full service.")
    assert not unsupported_answer_problems(script, owned)


# --- the practice judge reads the business facts ----------------------------------------


def test_the_practice_judge_reads_the_business_facts_the_agent_holds() -> None:
    brief = AgentBrief(
        business_name="Sunrise Solar",
        business_type="custom",
        direction="inbound",
        language=EN,
        register="",
        word_swaps=(),
        steps=(),
        opening_line="",
        ending="",
        objections=(),
        pinned_facts=(),
        knowledge_titles=(),
        lead_fields=(),
        hand_over="off",
        call_backs=False,
        call_is_recorded=True,
        business_facts=("Open: Mon-Sat 9am-7pm", "Subsidy: paperwork handled for panels"),
    )
    text = brief_text(brief)
    assert "Business facts" in text and "- Open: Mon-Sat 9am-7pm" in text
    assert "business fact" in judge_rules()
    assert "Open: Mon-Sat 9am-7pm" in brief.rules().known
