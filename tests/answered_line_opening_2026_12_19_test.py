"""An Inbound line's script is written and checked as a call the agent answers, whatever its
agent does elsewhere (production, 19 Dec 2026: the line of an agent that also runs a campaign
opened with the caller's name, "you requested the app" and "can you talk now?").

The models are fakes at the writer's seams; `PRODUCTION` is the line as it was saved. The
database tests mint their own organisations."""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from apps.api.agents import script_checks, script_gate, script_heal
from apps.api.agents.call_rules import ANSWERED_CALL_RULE, ANSWERED_OPENING_RULE
from apps.api.agents.mistake_lints import false_history_problems
from apps.api.agents.script_lint import (
    PLACED_OPENING_BRIEF,
    CapabilityManifest,
    LintContext,
    on_calls,
)
from apps.api.agents.script_plan import plan_from_script
from apps.api.core.errors import ProblemError
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.inbound import lines
from apps.workers import answered_lines, opening_line, script_writer
from apps.workers import script_heal as heal_job
from apps.workers.extraction import AssistCapability
from apps.workers.opening_line import WrittenOpening, opening_request, write_opening
from apps.workers.script_assist import JsonAnswer, ScriptBrief, UnusableAnswerError
from apps.workers.script_context import ScriptContext, holder_context
from apps.workers.script_writer import WriteRequest, write_script
from apps.workers.step_writer import StepAsk, StepWords, frame_request, parts_request, step_request
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist, turn_pip_on_for_tests
from whyb_shared.call_script import CallScript, ConversationStage, StepExamples
from whyb_shared.opening_notices import SaidNotices

PRODUCTION = (
    "{{lead_name}} గారు, Rytu Khata నుండి Varsha మాట్లాడుతున్నాను. యాప్ కోసం రిక్వెస్ట్ చేసారు, ఇప్పుడు మాట్లాడతారా?"
)
#: The production line's meaning with no name: nothing but its meaning is at fault.
REQUESTED = "Hello, this is Varsha from Rytu Khata. You requested our app, shall we go on?"
GREETS = "Hello, this is Varsha from Rytu Khata. How can I help you today?"
STEP_FAULT = "You requested the app last week, so let us begin."
STEP_GOOD = "Tell me what you see on the screen."
LANG = "en-IN"
CAP = AssistCapability(available=True)

LINE = on_calls(
    LintContext(manifest=CapabilityManifest(direction="outbound"), language="te-IN"), placed=False
)


def _script(opening: str = GREETS, said: str = STEP_GOOD) -> CallScript:
    return CallScript(
        schema_version=2,
        opening_line=opening,
        stages=[
            ConversationStage(
                id="help",
                name="Help",
                instruction="Find out what they need with the app.",
                step=1,
                examples={LANG: StepExamples(turns=[said])},
            ),
            ConversationStage(
                id="close", name="Close", instruction="Thank them and say goodbye.", step=2
            ),
        ],
    )


def _ids(script: CallScript, lint: LintContext) -> dict[str, str]:
    ids = ("answered_opening", "answered_step", "opening_shape")
    return {f.check: f.severity for f in script_checks.run(script, lint, ids=ids)}


# --- the checks ----------------------------------------------------------------------------


def test_the_production_opening_is_held_back_on_a_line_and_not_on_a_campaign() -> None:
    assert _ids(_script(PRODUCTION), LINE) == {"answered_opening": "block"}
    placed = on_calls(LINE, placed=True)
    assert _ids(_script(PRODUCTION), placed) == {}
    # The other way round: a campaign's opening still has to ask for the person by name.
    assert _ids(_script(GREETS), placed) == {"opening_shape": "warn"}
    assert _ids(_script(GREETS), LINE) == {}


def test_an_opening_that_only_means_a_placed_call_is_found_by_the_reading() -> None:
    assert _ids(_script(REQUESTED), LINE) == {}
    read = replace(LINE, reads_placed=frozenset({REQUESTED}))
    found = script_checks.run(_script(REQUESTED), read, ids=["answered_opening"])
    assert [(f.path, f.severity) for f in found] == [("opening_line", "block")]
    assert found[0].problem.startswith("sounds like a call you place;")
    # Asking to talk is read by the words the reply checks already listen for.
    assert _ids(_script("Hello, Varsha here. Can we talk now?"), LINE) == {
        "answered_opening": "block"
    }


def test_a_step_that_means_a_placed_call_warns_and_only_the_writer_rewrites_it() -> None:
    script = _script(said=STEP_FAULT)
    read = replace(LINE, reads_placed=frozenset({STEP_FAULT}))
    assert _ids(script, read) == {"answered_step": "warn"}
    path = f"stages.0.examples.{LANG}.turns.0: sounds like"
    assert any(f.startswith(path) for f in script_checks.writer_findings(script, read))
    assert not any("sounds like" in f for f in script_checks.repairs(script, read))


def test_a_claimed_enquiry_is_mended_by_what_each_call_can_say() -> None:
    script = _script("Hello, Varsha here. You enquired with us. What do you need?")
    assert "ask how you can help" in false_history_problems(script, LINE)[0]
    placed = on_calls(LINE, placed=True)
    assert "say why you are calling" in false_history_problems(script, placed)[0]


def test_a_holder_decides_the_direction_and_not_its_agent() -> None:
    def line_of(direction: str) -> str:
        return CapabilityManifest(direction=direction).on_calls(placed=False).direction

    assert [line_of(d) for d in ("outbound", "inbound", "both")] == ["inbound", "inbound", "both"]
    assert CapabilityManifest(direction="both").on_calls(placed=True).direction == "outbound"
    assert on_calls(LintContext(), placed=True).manifest is None
    bare = ScriptBrief(direction="outbound").on_calls(placed=False)
    assert bare.capabilities is None and bare.answers_calls() and not bare.places_calls()


# --- what the writers are told ---------------------------------------------------------------


def _brief(*, placed: bool, direction: str = "outbound") -> ScriptBrief:
    return ScriptBrief(
        business_name="Rytu Khata",
        agent_name="Varsha",
        direction=direction,
        language=LANG,
        capabilities=CapabilityManifest(direction=direction),
    ).on_calls(placed=placed)


def test_the_opening_writer_is_told_which_call_it_opens() -> None:
    asked = opening_request(_brief(placed=False))
    assert PLACED_OPENING_BRIEF not in asked
    assert ANSWERED_CALL_RULE in asked and ANSWERED_OPENING_RULE in asked
    introduced = opening_request(replace(_brief(placed=False), introduced=True))
    assert ANSWERED_CALL_RULE in introduced and ANSWERED_OPENING_RULE not in introduced
    placed = opening_request(_brief(placed=True), placed_rules=True)
    assert PLACED_OPENING_BRIEF in placed and ANSWERED_CALL_RULE not in placed
    # The line of a "both" voice also opens its call-backs, which are placed.
    both = opening_request(_brief(placed=False, direction="both"), placed=True)
    assert ANSWERED_CALL_RULE not in both


async def test_the_opening_writer_takes_a_greeting_and_sends_a_placed_opening_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Before the fix the check asked an Inbound line's opening for the caller's name, so the
    greeting was refused and the placed opening was what passed."""
    said = {"line": GREETS}

    async def ask(_request: str, _instruction: str, **kw: Any) -> JsonAnswer[Any]:
        raw = {"opening_line": said["line"], "ai_notice_words": "", "recording_notice_words": ""}
        return JsonAnswer(value=kw["parse"](raw), capability=CAP, model="fake")

    monkeypatch.setattr(opening_line, "ask_json", ask)
    assert (await write_opening(_brief(placed=False))).value.line == GREETS
    said["line"] = "Hello {{lead_name}}, Varsha from Rytu Khata here. Can we talk now?"
    with pytest.raises(UnusableAnswerError, match="sounds like a call you place"):
        await write_opening(_brief(placed=False))


def _context(**changes: Any) -> ScriptContext:
    base = ScriptContext(
        tenant_id=uuid4(),
        kind="line",
        holder_id=uuid4(),
        agent_id=uuid4(),
        brief=_brief(placed=False),
        main_task="People call this number for help with the app. Ask what they need.",
        saved=None,
        asked_from=None,
    )
    return replace(base, **changes)


def test_every_request_for_a_lines_script_says_the_caller_rang() -> None:
    plan = plan_from_script(_script())
    for placed in (False, True):
        context = _context(kind="campaign" if placed else "line", brief=_brief(placed=placed))
        brief = context.written_brief()
        requests = [
            step_request(
                StepAsk(brief=brief, plan=plan, step=plan.steps[1], opening="", languages=(LANG,))
            ),
            frame_request(brief, plan, context.main_task, ""),
            script_writer.outline_request(context, None, plan),
            parts_request([("ending", "Bye.", ["x"])], LANG, answered=not placed),
        ]
        assert [ANSWERED_CALL_RULE in r for r in requests] == [not placed] * 4
    opening = parts_request([("opening_line", "Hi.", ["x"])], LANG, answered=True)
    assert ANSWERED_OPENING_RULE in opening


# --- the reading ---------------------------------------------------------------------------


def test_the_lines_read_are_the_ones_an_answered_call_hears() -> None:
    script = _script().model_copy(
        update={"outbound_opening_line": "Calling you back.", "outbound_purpose": "To help."}
    )
    read = answered_lines.lines_to_read(script)
    assert read[0] == GREETS and STEP_GOOD in read
    assert "Find out what they need with the app." in read
    assert not {"Calling you back.", "To help."} & set(read)
    assert answered_lines.lines_to_read(CallScript(schema_version=2, raw_override="Help.")) == []


async def test_the_reading_names_lines_by_number(monkeypatch: pytest.MonkeyPatch) -> None:
    async def ask(request: str, instruction: str, **kw: Any) -> JsonAnswer[Any]:
        assert instruction == answered_lines.READ_INSTRUCTION
        assert request == "1. one\n2. two"
        assert kw["parse"]({"other": []}) is None
        return JsonAnswer(
            value=kw["parse"]({"placed": [2, 9, 0, "1"]}), capability=CAP, model="fake"
        )

    monkeypatch.setattr(answered_lines, "ask_json", ask)
    found = await answered_lines.read_placed(
        ["one", "two"], tenant_leg=None, quota_exhausted=False, timeout_s=20
    )
    assert found.value == frozenset({"two"})


# --- the writer ----------------------------------------------------------------------------


class _Seams:
    """The writer's model calls: each opening and step it writes is right the second time."""

    def __init__(self, opening: str, said: str) -> None:
        self.openings = [opening, GREETS]
        self.said = [said, STEP_GOOD]
        self.faults = frozenset({REQUESTED, STEP_FAULT})
        self.asked: list[dict[str, Any]] = []
        self.refuse_reading = False
        self.refuse_opening = False

    async def write_opening(self, brief: ScriptBrief, **kw: Any) -> JsonAnswer[WrittenOpening]:
        self.asked.append({"direction": brief.direction, **kw})
        if self.refuse_opening:
            raise ProblemError.business_rule("no_answer", "No answer.")
        line = "Hello, calling you back." if kw["placed"] else self.openings.pop(0)
        return JsonAnswer(
            value=WrittenOpening(line=line, said=SaidNotices()), capability=CAP, model="fake"
        )

    async def write_step(self, ask: StepAsk, **_kw: Any) -> JsonAnswer[StepWords]:
        line = STEP_GOOD
        if ask.step.name == "Help":
            line = self.said.pop(0) if len(self.said) > 1 else self.said[0]
        else:
            line = "Thank you for calling, goodbye."
        words = StepWords(
            instruction=ask.step.intent,
            procedure=(),
            examples={LANG: StepExamples(turns=[line])},
            qa=(),
        )
        return JsonAnswer(value=words, capability=CAP, model="fake")

    async def read_placed(self, read: list[str], **_kw: Any) -> JsonAnswer[frozenset[str]]:
        if self.refuse_reading:
            raise ProblemError.business_rule("no_answer", "No answer.")
        return JsonAnswer(value=self.faults & set(read), capability=CAP, model="fake")


def _seams(
    monkeypatch: pytest.MonkeyPatch, opening: str = REQUESTED, said: str = STEP_FAULT
) -> _Seams:
    seams = _Seams(opening, said)
    monkeypatch.setattr(script_writer, "write_opening", seams.write_opening)
    monkeypatch.setattr(script_writer, "write_step", seams.write_step)
    monkeypatch.setattr(script_writer, "read_placed", seams.read_placed)
    return seams


def _turn(script: CallScript) -> str:
    return script.stages[0].examples[LANG].turns[0]


async def test_a_drafts_opening_and_steps_are_written_again_when_they_mean_a_placed_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seams = _seams(monkeypatch)
    base = _script("")
    context = _context(
        brief=replace(_brief(placed=False, direction="both")), asked_from=base, saved=base
    )
    result = await write_script(WriteRequest("whole", context, time.monotonic(), base=base))
    assert result.script.opening_line == GREETS
    assert _turn(result.script) == STEP_GOOD
    # A "both" voice's `opening_line` is said on answered calls alone, and is asked for as one.
    answered = [a for a in seams.asked if not a["placed"]]
    assert [a["direction"] for a in answered] == ["inbound", "inbound"]
    assert "sounds like a call you place" in answered[1]["problems"][0]


async def test_an_owners_own_opening_is_warned_about_and_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seams = _seams(monkeypatch, said=STEP_GOOD)
    base = _script(REQUESTED)
    context = _context(asked_from=base, saved=base)
    result = await write_script(WriteRequest("whole", context, time.monotonic(), base=base))
    assert result.script.opening_line == REQUESTED and not seams.asked
    assert any(p.part == "opening_line" and "call you place" in p.rule for p in result.left_out)


async def test_a_one_part_ask_is_read_too(monkeypatch: pytest.MonkeyPatch) -> None:
    _seams(monkeypatch)
    base = _script()
    context = _context(asked_from=base, saved=base)
    step = await write_script(
        WriteRequest("steps", context, time.monotonic(), base=base, step_ids=("help",))
    )
    assert _turn(step.script) == STEP_GOOD
    opening = await write_script(WriteRequest("opening", context, time.monotonic(), base=base))
    assert opening.script.opening_line == GREETS


def _edit_seams(monkeypatch: pytest.MonkeyPatch, said: str) -> None:
    """An edit whose map names the opening, which the parts writer answers with `said`."""

    async def edit_map(*_args: Any) -> JsonAnswer[Any]:
        mapped = script_writer.EditMap(parts={"opening_line": "fix it"})
        return JsonAnswer(value=mapped, capability=CAP, model="fake")

    async def write_parts(*_args: Any, **kw: Any) -> JsonAnswer[dict[str, str]]:
        assert kw["answered"] is True
        return JsonAnswer(value={"opening_line": said}, capability=CAP, model="fake")

    monkeypatch.setattr(script_writer, "edit_map", edit_map)
    monkeypatch.setattr(script_writer, "write_parts", write_parts)


async def test_let_pip_fix_it_leaves_no_placed_opening(monkeypatch: pytest.MonkeyPatch) -> None:
    seams = _seams(monkeypatch)
    seams.openings = [GREETS]
    _edit_seams(monkeypatch, REQUESTED)
    base = _script(PRODUCTION)
    context = _context(asked_from=base, saved=base, instruction="Fix the opening line.")
    request = WriteRequest("edit", context, time.monotonic(), base=base)
    result = await write_script(request)
    assert result.script.opening_line == GREETS
    assert result.script.stages == base.stages
    assert not result.left_out


async def test_a_fix_pip_could_not_make_is_said(monkeypatch: pytest.MonkeyPatch) -> None:
    seams = _seams(monkeypatch)
    seams.refuse_opening = seams.refuse_reading = True
    still = "Hello, Varsha here. Can we talk now?"
    _edit_seams(monkeypatch, still)
    base = _script(PRODUCTION)
    context = _context(asked_from=base, saved=base, instruction="Fix the opening line.")
    result = await write_script(WriteRequest("edit", context, time.monotonic(), base=base))
    assert result.script.opening_line == still
    assert [p.part for p in result.left_out] == ["opening_line"]


# --- against the database --------------------------------------------------------------------


async def _account(direction: str, *, pip_on: bool = True) -> tuple[UUID, UUID]:
    created = await create_org_with_receptionist(
        name="Rytu Khata",
        slug=f"rytu-{uuid.uuid4().hex[:10]}",
        vertical_template="real_estate",
        billing_email=None,
        language=LANG,
        created_by=None,
    )
    tenant_id, agent_id = UUID(str(created["id"])), UUID(str(created["agent_id"]))
    if pip_on:
        await turn_pip_on_for_tests(tenant_id)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET direction = :d WHERE id = :a"),
            {"d": direction, "a": agent_id},
        )
    return tenant_id, agent_id


async def _line(tenant_id: UUID, agent_id: UUID, script: CallScript) -> UUID:
    async with tenant_session(tenant_id) as session:
        return await lines.create_line(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            name="Calls to your number",
            main_task="People call this number for help with the Rytu Khata app.",
            script=script,
            created_by=None,
        )


async def test_a_line_and_a_campaign_of_one_agent_are_each_read_as_their_own_call() -> None:
    tenant_id, agent_id = await _account("outbound")
    line_id = await _line(tenant_id, agent_id, _script())
    campaign_id = uuid7()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification, script) "
                "VALUES (:id, :t, :a, 'Installs', 'service', CAST(:s AS jsonb))"
            ),
            {"id": campaign_id, "t": tenant_id, "a": agent_id, "s": _script().model_dump_json()},
        )
        saved_line = await script_heal.holder_lint_context(session, "line", line_id, agent_id)
        saved_campaign = await script_heal.holder_lint_context(
            session, "campaign", campaign_id, agent_id
        )
    line = await holder_context(tenant_id, "line", line_id)
    campaign = await holder_context(tenant_id, "campaign", campaign_id)
    for lint in (line.lint(), saved_line):
        assert lint.manifest is not None and lint.manifest.direction == "inbound"
        assert lint.answers_calls and not lint.places_calls
    for lint in (campaign.lint(), saved_campaign):
        assert lint.manifest is not None and lint.manifest.direction == "outbound"
        assert lint.places_calls and not lint.answers_calls
    assert PLACED_OPENING_BRIEF not in line.brief.user_message()
    assert PLACED_OPENING_BRIEF in campaign.brief.user_message()


async def test_the_production_line_does_not_go_live() -> None:
    tenant_id, agent_id = await _account("outbound")
    line_id = await _line(tenant_id, agent_id, _script(PRODUCTION))
    async with tenant_session(tenant_id) as session:
        with pytest.raises(ProblemError) as refused:
            await script_gate.refuse_if_blocked(session, "line", line_id)
    assert refused.value.code == script_gate.SCRIPT_NEEDS_FIX


async def _heal(
    monkeypatch: pytest.MonkeyPatch, tenant_id: UUID, line_id: UUID, seams: _Seams
) -> list[Any]:
    metered: list[Any] = []

    async def meter(_session: Any, _tenant: Any, spends: Any) -> None:
        metered.extend(spends)

    monkeypatch.setattr(heal_job, "meter", meter)
    monkeypatch.setattr(heal_job, "read_placed", seams.read_placed)
    async with tenant_session(tenant_id) as session:
        await script_heal.queue_now(session, "line", line_id, tenant_id=tenant_id)
        await session.execute(
            text("UPDATE inbound_lines SET script_heal_at = now() - interval '5 minutes'"),
        )
    payload = {"tenant_id": str(tenant_id), "line_id": str(line_id)}
    await heal_job.repair_holder_script({}, payload)
    return metered


async def _checks(tenant_id: UUID, line_id: UUID) -> script_gate.ScriptChecksOut:
    async with tenant_session(tenant_id) as session:
        return await script_gate.holder_checks(session, "line", line_id)


async def test_a_saved_opening_is_read_by_meaning_held_back_and_never_rewritten(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id = await _account("outbound")
    script = _script(REQUESTED)
    line_id = await _line(tenant_id, agent_id, script)
    assert not (await _checks(tenant_id, line_id)).blocks_live

    assert len(await _heal(monkeypatch, tenant_id, line_id, _Seams("", ""))) == 1

    checks = await _checks(tenant_id, line_id)
    assert checks.blocks_live
    found = [f for f in checks.findings if f.check == "answered_opening"]
    assert [f.line for f in found] == [REQUESTED]
    assert found[0].detail.startswith("sounds like a call you place;")
    async with tenant_session(tenant_id) as session:
        assert (await lines.read_line(session, line_id)).script == script
        # The finding is the old line's: a changed opening is not judged by it.
        await lines.save_script(session, line_id, _script(GREETS), author="owner")
    assert not (await _checks(tenant_id, line_id)).blocks_live


async def test_an_unread_script_keeps_its_last_reading(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id, agent_id = await _account("outbound")
    line_id = await _line(tenant_id, agent_id, _script(REQUESTED))
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE inbound_lines SET script_heal_fixed = CAST(:f AS jsonb) WHERE id = :h"),
            {"f": json.dumps({script_heal.READS_PLACED_KEY: [REQUESTED]}), "h": line_id},
        )
    seams = _Seams("", "")
    seams.refuse_reading = True
    metered = await _heal(monkeypatch, tenant_id, line_id, seams)
    assert len(metered) == 1 and isinstance(metered[0], ProblemError)
    assert (await _checks(tenant_id, line_id)).blocks_live


async def test_with_pip_off_no_model_reads_the_lines(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id, agent_id = await _account("outbound", pip_on=False)
    line_id = await _line(tenant_id, agent_id, _script(REQUESTED))
    assert await _heal(monkeypatch, tenant_id, line_id, _Seams("", "")) == []
    assert not (await _checks(tenant_id, line_id)).blocks_live


async def test_the_call_page_still_reads_when_a_mistake_was_repaired() -> None:
    """The reading sits beside the repair instants in one column and is never read as one."""
    tenant_id, agent_id = await _account("outbound")
    line_id = await _line(tenant_id, agent_id, _script())
    fixed = {script_heal.READS_PLACED_KEY: ["x"], "brackets": datetime.now(UTC).isoformat()}
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE inbound_lines SET script_heal_fixed = CAST(:f AS jsonb) WHERE id = :h"),
            {"f": json.dumps(fixed), "h": line_id},
        )
        states = await script_heal.call_fix_states(
            session,
            campaign_id=None,
            inbound_line_id=line_id,
            call_started_at=None,
            kinds=["brackets"],
        )
    assert states == {"brackets": "repaired"}
