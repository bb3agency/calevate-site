"""Wave C lane 1 (AI rails): the draft tried on simulated callers (W3.4), sensitivity rails from
what the business does (W3.8), the per-turn counter for other languages (W3.10), facts that
keep place, areas served, calling window and opening hours apart (W3.11), and pinned "Never"
lines shown as rules (W3.17)."""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from apps.api.agents.business_fit import UNKNOWN, BusinessFit, fit_of
from apps.api.agents.business_fit_rails import (
    URGENT_STEP_KEY,
    URGENT_WAY_OUT,
    with_sensitive_rails,
    with_sensitive_steps,
)
from apps.api.agents.call_rules import (
    FACT_LABELS_RULE,
    SENSITIVE_RULES,
    URGENT_STEP_NAME,
    fact_labels_rule,
    sensitive_expect,
    sensitive_judge,
)
from apps.api.agents.script_plan import plan_from_playbook, skeleton
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.first_run import questions
from apps.api.first_run.questions import Given, QuestionWords, fact_label, written_questions
from apps.api.first_run.work import owner_statements
from apps.api.tenancy.business_copy import CLINIC_WORDS, GeneratedCopy
from apps.api.tenancy.business_profile import Profile
from apps.workers import first_run as first_run_worker
from apps.workers import script_sim_gate as gate
from apps.workers.business_copy import answer_schema
from apps.workers.call_sim.scorecard import Recording, SimTurn, recording_of
from apps.workers.chat import ChatOutcome, TokenUsage
from apps.workers.extraction import GOOGLE_PROVIDER, AssistCapability, TenantModelLeg
from apps.workers.script_writer import WriteRequest, write_script
from calevate_shared.call_script import END_OF_CALL, CallScript
from sqlalchemy import text
from tests.business_copy_test import copy_dict
from tests.first_run_test import _client, _owner, _tenant
from tests.script_writer_rebuild_2026_11_26_test import OWNER_STEPS, FakeModel, _context
from tests.script_writer_rebuild_2026_11_26_test import fake as fake

ROOT = Path(__file__).resolve().parents[1]
URGENT = BusinessFit(sensitive=frozenset({"urgent_danger", "health_advice"}))
AN_APP = BusinessFit(sensitive=frozenset())


# --- W3.8 sensitivity rails -----------------------------------------------------------------


def _copy(**changes: Any) -> GeneratedCopy:
    return GeneratedCopy.model_validate({**copy_dict(), **changes})


def test_the_fit_reads_the_judged_rails_and_a_health_business_without_them() -> None:
    assert fit_of(_copy(sensitive=["urgent_danger"])).sensitive == frozenset({"urgent_danger"})
    assert fit_of(_copy(sensitive=[])).sensitive == frozenset()
    older = _copy()
    assert older.sensitive is None
    health = older.capabilities is not None and older.capabilities.health_business.applies
    assert fit_of(older).sensitive == (frozenset({"health_advice"}) if health else None)
    assert UNKNOWN.sensitive is None


def test_the_copy_run_is_asked_for_the_rails_in_its_strict_format() -> None:
    schema: Any = answer_schema({"answer_calls": 3})["json_schema"]
    rails = schema["schema"]["properties"]["sensitive"]
    assert rails["items"]["enum"] == [r.key for r in SENSITIVE_RULES]
    assert "sensitive" in schema["schema"]["required"]


def test_writers_read_the_rails_only_for_a_business_they_fit() -> None:
    assert "never advises on" in URGENT.brief_text()
    assert URGENT_STEP_NAME in URGENT.brief_text()
    assert "advise" not in AN_APP.brief_text()
    assert UNKNOWN.brief_text() == ""


def test_the_judge_and_the_practice_callers_read_the_same_rails() -> None:
    judged = sensitive_judge(URGENT.sensitive)
    assert "no diagnosis" in judged and "emergency" in judged
    assert sensitive_judge(AN_APP.sensitive) == "" == sensitive_judge(None)
    assert "never expect a diagnosis" in sensitive_expect(URGENT.sensitive)


def test_urgent_danger_gets_a_side_step_and_an_app_gets_none() -> None:
    plan = plan_from_playbook("custom", placed=False)
    rails = with_sensitive_steps(plan, URGENT)
    assert rails.steps[1].key == URGENT_STEP_KEY and rails.steps[1].side
    assert rails.steps[1].otherwise == END_OF_CALL
    assert rails.steps[1].number == rails.steps[0].number
    assert any(
        w.when == URGENT_WAY_OUT and w.to == URGENT_STEP_KEY for w in rails.steps[0].ways_out
    )
    assert with_sensitive_steps(rails, URGENT) == rails  # once
    assert with_sensitive_steps(plan, AN_APP) == plan
    assert with_sensitive_steps(plan, UNKNOWN) == plan
    script = skeleton(rails)
    assert script.stages[1].name == URGENT_STEP_NAME
    assert script.stages[0].branches[-1].target == URGENT_STEP_KEY


def test_the_script_carries_each_rail_in_its_identity_once() -> None:
    script = CallScript(schema_version=2, identity="Answers the front desk phone.")
    railed = with_sensitive_rails(script, URGENT)
    assert railed.identity.startswith("Answers the front desk phone.")
    assert all(
        rule.in_call in railed.identity for rule in SENSITIVE_RULES if rule.key in URGENT.sensitive
    )  # type: ignore[operator]
    assert with_sensitive_rails(railed, URGENT) == railed
    assert with_sensitive_rails(script, AN_APP) == script


def test_no_trade_is_named_in_the_rails() -> None:
    words = " ".join(f"{r.judge} {r.writer} {r.expect} {r.in_call}" for r in SENSITIVE_RULES) + (
        ROOT / "apps" / "api" / "agents" / "business_fit_rails.py"
    ).read_text(encoding="utf-8")
    assert not CLINIC_WORDS.search(words)


async def test_a_whole_script_for_a_business_with_urgent_callers_has_the_urgent_step(
    fake: FakeModel,
) -> None:
    context = _context(instruction=OWNER_STEPS)
    context = replace(context, brief=replace(context.brief, fit=URGENT))
    result = await write_script(WriteRequest("whole", context))
    names = [s.name for s in result.script.stages]
    assert names[1] == URGENT_STEP_NAME
    assert "Never give health or medical advice" in result.script.identity
    plain = await write_script(WriteRequest("whole", _context(instruction=OWNER_STEPS)))
    assert URGENT_STEP_NAME not in [s.name for s in plain.script.stages]
    assert "medical" not in plain.script.identity


# --- W3.11 place, areas served, calling window, opening hours --------------------------------


@pytest.mark.parametrize(
    ("sentence", "label"),
    [
        ("We are based in Hyderabad.", "Based in"),
        ("Our office is in Madhapur.", "Based in"),
        ("We deliver to all of Telangana.", "Serves"),
        ("We serve farmers in every district.", "Serves"),
        ("We are open Monday to Saturday from 9am to 8pm.", "Open"),
        ("We are based in Hyderabad and serve all of Telangana.", None),
        ("The app is free for farmers.", None),
        ("We are an open platform.", None),
    ],
)
def test_each_fact_gets_its_own_label_or_none(sentence: str, label: str | None) -> None:
    assert fact_label(sentence) == label


def test_the_first_run_pins_labelled_facts_and_the_calling_window() -> None:
    brief = (
        "We are Rytu Khata, an app for farmers. We are based in Hyderabad. The app is free for "
        "farmers. Call only between 9am and 6pm. Never ask for an OTP."
    )
    pinned = [a for _q, a in owner_statements(SimpleNamespace(brief=brief, answers=[]))]
    assert "Based in: We are based in Hyderabad." in pinned
    assert "The app is free for farmers." in pinned
    assert "Calls between: 9am and 6pm" in pinned
    assert "Never ask for an OTP." in pinned
    assert not any(a.startswith("Open:") for a in pinned)


def test_the_writer_is_told_what_the_labels_mean_only_when_a_fact_has_one() -> None:
    assert fact_labels_rule(["Based in: We are based in Hyderabad."]) == FACT_LABELS_RULE
    assert fact_labels_rule(["The app is free for farmers."]) == ""
    assert "never who it serves" in FACT_LABELS_RULE


def test_an_areas_question_filed_as_the_address_is_dropped() -> None:
    raw = [
        {
            "prompt": "Which areas do you serve?",
            "hint": "So the agent knows.",
            "kind": "address",
            "options": [],
            "maps_to": "location",
        },
        {
            "prompt": "Which areas do you deliver to?",
            "hint": "The towns or districts.",
            "kind": "text",
            "options": [],
            "maps_to": "facts",
        },
    ]
    kept = written_questions(raw, Profile(tenant_id=uuid.uuid4()), QuestionWords(), Given())
    assert [q.prompt for q in kept] == ["Which areas do you deliver to?"]


def test_the_question_writer_keeps_place_and_areas_apart() -> None:
    told = first_run_worker.QUESTIONS_INSTRUCTION
    assert "two different questions" in told and "maps_to facts" in told


def test_a_calling_window_reads_as_clock_words() -> None:
    from datetime import time

    assert (
        questions.calling_window_fact(time(9, 30), time(18, 0)) == "Calls between: 9:30am and 6pm"
    )
    assert (
        questions.calling_window_fact(time(12, 0), time(20, 15)) == "Calls between: 12pm and 8:15pm"
    )


# --- W3.17 rules on What it knows ------------------------------------------------------------


async def test_what_it_knows_marks_a_pinned_never_line_as_a_rule() -> None:
    from apps.api.teach.pinned import pin_pairs

    tenant_id = await _tenant()
    headers = await _owner(tenant_id)
    async with tenant_session(tenant_id) as session:
        await pin_pairs(
            session,
            tenant_id=tenant_id,
            pairs=[("", "Never promise a time for a call back."), ("", "We open at 9am.")],
            created_by=None,
        )
    async with _client() as http:
        got = await http.get("/v1/kb/knows", headers=headers)
    assert got.status_code == 200, got.text
    rules = {f["text"]: f["is_rule"] for f in got.json()["facts"]}
    assert rules == {"Never promise a time for a call back.": True, "We open at 9am.": False}


# --- W3.10 the per-turn counter ---------------------------------------------------------------


def _labels() -> dict[str, Any]:
    return json.loads(
        (ROOT / "tests" / "fixtures" / "turn_counts" / "rytu_0048.json").read_text(encoding="utf-8")
    )


def _evidence() -> Recording:
    raw = json.loads((ROOT / _labels()["recording"]).read_text(encoding="utf-8"))
    return recording_of(raw)


def _counts_as_labelled(turns: list[int], bundled: set[int], report: set[int]) -> str:
    return json.dumps(
        {
            "turns": [
                {"turn": t, "actions": 2 if t in bundled else 1, "report_back": t in report}
                for t in turns
            ]
        }
    )


class _Ask:
    """A model answering each count request from the labels, and each other request with a
    fixed line."""

    def __init__(self, labels: dict[str, Any]) -> None:
        self.bundled = set(labels["bundled"])
        self.report = set(labels["report_back"])
        self.requests: list[str] = []

    async def __call__(self, messages: Any, max_tokens: int, tools: Any) -> ChatOutcome:
        asked = messages[-1]["content"]
        self.requests.append(asked)
        if messages[0]["content"] == gate.COUNT_INSTRUCTION:
            turns = [int(m) for m in re.findall(r"^(\d+)\. ", asked, flags=re.MULTILINE)]
            content = _counts_as_labelled(turns, self.bundled, self.report)
        else:
            content = "Okay."
        return ChatOutcome(content=content, usage=TokenUsage(100, 20))


async def test_the_counter_is_asked_about_every_agent_turn_after_the_opening() -> None:
    from apps.workers.call_sim.simulate import Spend

    labels = _labels()
    rec = _evidence()
    ask = _Ask(labels)
    counted = await gate.with_counts(rec, ask, Spend(), "m")
    lines = [n for n, t in enumerate(rec.turns, 1) if t.speaker == "agent"][1:]
    assert re.findall(r"^(\d+)\. ", ask.requests[0], flags=re.MULTILINE) == [str(n) for n in lines]
    assert dict(counted.counted) == {"several_actions": 10, "asks_when_done": 36}
    english = replace(rec, language="en-IN")
    assert await gate.with_counts(english, ask, Spend(), "m") == english


def test_calibration_names_misses_and_false_flags() -> None:
    labels = _labels()
    exact = {
        t: gate.TurnCount(2 if t in labels["bundled"] else 1, t in labels["report_back"])
        for t in range(4, 45, 2)
    }
    assert gate.calibration(
        exact, bundled=labels["bundled"], report_back=labels["report_back"]
    ).clean
    off = {**exact, 14: gate.TurnCount(3, False), 36: gate.TurnCount(2, False)}
    found = gate.calibration(off, bundled=labels["bundled"], report_back=labels["report_back"])
    assert found.false_bundled == (14,) and found.missed_report_back == (36,)
    assert not found.clean


def test_the_counter_answer_is_held_to_the_turns_asked() -> None:
    raw = {
        "turns": [
            {"turn": 4, "actions": 2, "report_back": False},
            {"turn": 99, "actions": 5, "report_back": True},
            {"turn": 6, "actions": "two", "report_back": True},
            {"turn": True, "actions": 1, "report_back": False},
        ]
    }
    assert gate.parsed_counts(raw, frozenset({4, 6})) == {4: gate.TurnCount(2, False)}
    assert gate.parsed_counts("no", frozenset({4})) == {}


def test_the_scorecard_merges_counted_kinds() -> None:
    from apps.workers.call_sim.scorecard import score_recording

    rec = Recording(
        persona="cooperative",
        holder="t",
        language="te-IN",
        direction="outbound",
        source="test",
        turns=(SimTurn("agent", "Hello."), SimTurn("caller", "Yes."), SimTurn("agent", "Ok.")),
        counted=(("several_actions", 3),),
    )
    assert score_recording(rec).kinds.get("several_actions") == 3


# --- W3.4 the draft tried on three callers ---------------------------------------------------


def _draft_script() -> CallScript:
    rec = _evidence()
    step_line = rec.turns[9].text  # the agent's turn 10, which bundled two actions
    return CallScript.model_validate(
        {
            "schema_version": 2,
            "opening_line": rec.turns[1].text,
            "stages": [
                {
                    "id": "install",
                    "name": "Install",
                    "instruction": "Help them install it.",
                    "sounds_like": step_line,
                },
                {"id": "close", "name": "Close", "instruction": "Thank them and end the call."},
            ],
        }
    )


def test_a_finding_is_traced_to_the_step_whose_words_the_agent_said() -> None:
    script = _draft_script()
    rec = replace(_evidence(), persona="cooperative")
    assert gate.traced_stage(script, rec.turns[9].text) == "install"
    assert gate.traced_stage(script, "Okay.") is None
    findings = gate.findings_of(script, [(rec, {"several_actions": 10, "formal_words": 4})])
    assert [(f.kind, f.turn, f.stage_id) for f in findings] == [("several_actions", 10, "install")]
    notes = gate.step_notes(findings)
    assert set(notes) == {"install"} and "one thing to do" in notes["install"]
    warned = gate.finding_warnings(script, findings, tries=3, rewritten=frozenset({"install"}))
    assert warned[0].part == "stages.install" and warned[0].unfixed
    assert warned[0].rule.startswith("Tried it 3 ways: 1 problem. With a caller who follows along")
    assert "Pip wrote this step again" in warned[0].rule


def test_three_callers_per_direction() -> None:
    assert gate.personas_for_try("outbound", None) == ("cooperative", "stuck", "stops_early")
    assert gate.personas_for_try("inbound", None)[2] == "business_question"
    assert gate.personas_for_try("inbound", frozenset({"urgent_danger"}))[2] == gate.URGENT_TRY
    from apps.workers.call_sim.personas import BY_KEY

    assert all(k in BY_KEY for keys in gate.TRIES.values() for k in keys)


async def _campaign_with_draft(script: CallScript) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    tenant_id = await _tenant()
    headers = await _owner(tenant_id)
    async with _client() as http:
        made = await http.put(
            "/v1/first-run/agent",
            headers=headers,
            json={"name": "Anjali", "language_primary": "te-IN", "languages_extra": []},
        )
        assert made.status_code == 200, made.text
    agent_id = uuid.UUID(made.json()["agent_id"])
    campaign_id, proposal_id = uuid7(), uuid7()
    draft = {
        "id": str(proposal_id),
        "status": "ready",
        "script": script.model_dump(mode="json"),
        "left_out": [],
    }
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification, status, "
                "script_proposal) VALUES (:id, :t, :a, 'Set-up', 'service', 'draft', "
                "CAST(:p AS jsonb))"
            ),
            {"id": campaign_id, "t": tenant_id, "a": agent_id, "p": json.dumps(draft)},
        )
    return tenant_id, campaign_id, proposal_id


async def test_queue_try_only_for_a_draft_waiting_for_review() -> None:
    tenant_id, campaign_id, proposal_id = await _campaign_with_draft(_draft_script())
    async with tenant_session(tenant_id) as session:
        queued = await gate.queue_try(
            session,
            kind="campaign",
            tenant_id=tenant_id,
            holder_id=campaign_id,
            proposal_id=proposal_id,
        )
        other = await gate.queue_try(
            session,
            kind="campaign",
            tenant_id=tenant_id,
            holder_id=campaign_id,
            proposal_id=uuid7(),
        )
    assert queued and not other
    async with tenant_session(tenant_id) as session:
        rows = (
            (
                await session.execute(
                    text(
                        "SELECT payload FROM outbox_messages WHERE job = :j "
                        "AND payload->>'holder_id' = :h"
                    ),
                    {"j": gate.TRY_JOB, "h": str(campaign_id)},
                )
            )
            .scalars()
            .all()
        )
    assert len(rows) == 1


async def test_the_job_attaches_findings_rewrites_the_step_once_and_meters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = _draft_script()
    tenant_id, campaign_id, proposal_id = await _campaign_with_draft(script)
    rec = _evidence()
    tried = [replace(rec, persona=key) for key in ("cooperative", "stuck", "stops_early")]
    ask = _Ask(_labels())
    metered: list[Any] = []
    rewrites: list[dict[str, str]] = []
    agent = SimpleNamespace(direction="outbound", known="", language="te-IN")

    async def fake_agent(*_a: Any) -> tuple[Any, None]:
        return agent, None

    async def fake_tried(*_a: Any) -> list[Recording]:
        return tried

    async def fake_rewritten(_t: Any, _k: Any, _h: Any, base: CallScript, notes: dict[str, str]):  # type: ignore[no-untyped-def]
        rewrites.append(notes)
        stage = base.stages[0].model_copy(update={"sounds_like": "Open the browser."})
        return base.model_copy(update={"stages": [stage, *base.stages[1:]]}), ["spent"], []

    async def fake_meter(_s: Any, _t: Any, spend: Any, writes: Any, _c: Any) -> None:
        metered.append((dict(spend.by_model), list(writes)))

    leg = TenantModelLeg(
        model="gemini-test",
        provider=GOOGLE_PROVIDER,
        serves_dashboard=True,
        blocked_reason=None,
        account_chose_model=False,
    )
    monkeypatch.setattr(gate, "_agent", fake_agent)
    monkeypatch.setattr(gate, "_tried", fake_tried)
    monkeypatch.setattr(gate, "_rewritten", fake_rewritten)
    monkeypatch.setattr(gate, "_meter", fake_meter)
    monkeypatch.setattr(gate, "google_leg_for", lambda _m: leg)
    monkeypatch.setattr(
        gate,
        "assist_capability",
        lambda **_k: AssistCapability(available=True, provider=GOOGLE_PROVIDER),
    )
    monkeypatch.setattr(
        gate,
        "get_settings",
        lambda: SimpleNamespace(gemini_api_key="k", thinnest_own_model_default="gemini-test"),
    )
    import apps.workers.call_sim.simulate as simulate

    monkeypatch.setattr(simulate, "google_ask", lambda *_a, **_k: ask)
    payload = {
        "tenant_id": str(tenant_id),
        "kind": "campaign",
        "holder_id": str(campaign_id),
        "proposal_id": str(proposal_id),
    }

    assert await gate.try_script_draft({}, payload) == "done"
    assert await gate.try_script_draft({}, payload) == "not_pending"  # claimed once

    async with tenant_session(tenant_id) as session:
        draft = (
            await session.execute(
                text("SELECT script_proposal FROM campaigns WHERE id = :c"), {"c": campaign_id}
            )
        ).scalar_one()
    tried_state = draft["tried"]
    assert tried_state["state"] == "done" and tried_state["tries"] == 3
    assert tried_state["rewritten"] == ["install"]
    assert {f["kind"] for f in tried_state["found"]} >= {"several_actions", "asks_when_done"}
    assert all(set(f) == {"persona", "turn", "kind", "step"} for f in tried_state["found"])
    assert draft["script"]["stages"][0]["sounds_like"] == "Open the browser."
    assert draft["left_out"][0]["rule"].startswith("Tried it 3 ways:")
    assert len(rewrites) == 1 and set(rewrites[0]) == {"install"}
    assert len(metered) == 1 and metered[0][0]["gemini-test"][0] > 0 and metered[0][1] == ["spent"]


async def test_the_job_skips_a_draft_once_the_allowance_is_spent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, campaign_id, proposal_id = await _campaign_with_draft(_draft_script())

    async def spent(*_a: Any, **_k: Any) -> Any:
        return SimpleNamespace(at_ceiling=True, platform_paused=False)

    monkeypatch.setattr(gate, "read_ai_quota", spent)
    payload = {
        "tenant_id": str(tenant_id),
        "kind": "campaign",
        "holder_id": str(campaign_id),
        "proposal_id": str(proposal_id),
    }
    assert await gate.try_script_draft({}, payload) == "skipped_allowance"
    async with tenant_session(tenant_id) as session:
        state = (
            await session.execute(
                text("SELECT script_proposal->'tried'->>'state' FROM campaigns WHERE id = :c"),
                {"c": campaign_id},
            )
        ).scalar_one()
    assert state == "skipped_allowance"
