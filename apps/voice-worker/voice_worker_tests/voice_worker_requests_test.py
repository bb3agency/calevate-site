"""What is asked of the model: in a shape Google takes, and again beside an answer that is slow."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.adapters.llm.services.gemini_adapter import GeminiLLMAdapter
from voice_worker.gemini_turns import ALLOWANCE, Allowance, Asking, GeminiTurns, Plan
from voice_worker.measure import Options, measure, summary
from voice_worker.providers import Thinking
from voice_worker.shapes import check_shapes, requests_made, shapes_report, shapes_table
from whyb_shared import voice_lines
from whyb_shared.engine import COPILOT_PLANNING_MODEL_DEFAULT, IN_CALL_MODEL_DEFAULT
from whyb_shared.voice_session import MeasureRequest, VoiceSession

from voice_worker_tests.conftest import OPENING, Stand, report_of, said_by, worker_settings
from voice_worker_tests.doubles import CallWorld, Reply, refused_by_google
from voice_worker_tests.fake_carrier import FakePhone

BESIDE = {"second_after_ms": 600, "second_share_pct": 100}
OTHER = COPILOT_PLANNING_MODEL_DEFAULT
SAY_AGAIN = voice_lines.said("say_again", "te-IN").text


@pytest.fixture(autouse=True)
def _an_allowance_of_its_own() -> None:
    """The process's own is shared by every call in these tests."""
    ALLOWANCE.__init__()  # type: ignore[misc]


def _declared(adapter: GeminiLLMAdapter, *tools: FunctionSchema) -> dict[str, Any]:
    made = adapter.to_provider_tools_format(ToolsSchema(standard_tools=list(tools)))
    return {"tools": made, "contents": [{"role": "user", "parts": [{"text": "hello"}]}]}


NOTHING = FunctionSchema("end_call", "Hang up.", {}, [])
SOMETHING = FunctionSchema(
    "book_visit", "Book.", {"day": {"type": "string", "description": "The day"}}, ["day"]
)


def test_an_action_that_takes_nothing_is_declared_without_an_empty_object() -> None:
    pipecats = refused_by_google(IN_CALL_MODEL_DEFAULT, _declared(GeminiLLMAdapter(), NOTHING))
    assert pipecats is not None and "should be non-empty for OBJECT type" in pipecats
    ours = _declared(GeminiTurns(), NOTHING, SOMETHING)
    assert refused_by_google(IN_CALL_MODEL_DEFAULT, ours) is None
    bare, whole = ours["tools"][0]["function_declarations"]
    assert bare == {"name": "end_call", "description": "Hang up."}
    assert whole["parameters"]["required"] == ["day"]


@pytest.mark.parametrize(
    ("fault", "why"),
    [
        ({"parameters": {"type": "object", "properties": {}}}, "non-empty"),
        ({"parameters": {"type": "object", "properties": {"a": {"$ref": "x"}}}}, "Unknown name"),
        (
            {"parameters": {"type": "object", "properties": {"a": {}}, "required": ["b"]}},
            "required",
        ),
        ({"name": "book visit"}, "invalid name"),
        ({"description": ""}, "invalid name or description"),
    ],
)
def test_the_stand_in_refuses_what_google_does(fault: dict[str, Any], why: str) -> None:
    tool = {"name": "a", "description": "b", **fault}
    body = {"tools": [{"functionDeclarations": [tool]}], "contents": []}
    assert why in str(refused_by_google(IN_CALL_MODEL_DEFAULT, body))


def test_the_stand_in_refuses_turns_out_of_order() -> None:
    call, answer = {"functionCall": {"name": "a"}}, {"functionResponse": {"name": "a"}}
    user, model = {"role": "user"}, {"role": "model"}
    text = {"text": "hello"}

    def asked(*contents: dict[str, Any], on: str = IN_CALL_MODEL_DEFAULT) -> str | None:
        return refused_by_google(on, {"contents": list(contents)})

    said = {**model, "parts": [text]}
    asks = {**user, "parts": [text]}
    assert asked(said, asks, {**model, "parts": [text, call]}, {**user, "parts": [answer]}) is None
    assert "function call turn" in str(asked(asks, said, {**model, "parts": [call]}))
    assert "function response turn" in str(asked(asks, {**model, "parts": [call]}, asks))
    assert asked(asks, said) is None
    assert "ending with a model turn" in str(asked(asks, said, on=OTHER))


async def _one_turn(stand: Stand, call: CallWorld, key: str, quiet_s: float = 1.0) -> FakePhone:
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_stops(quiet_s=quiet_s)
    return phone


async def test_words_and_the_action_after_them_are_one_turn_of_the_models(stand: Stand) -> None:
    """With the agent's own, the platform's that takes nothing, and the waiting line of a
    business's action: no request of the call is one Google would refuse."""
    key, call = stand.call(
        Reply(["I will look at that now for you. "], calls=[("cancel_return_call", {})]),
        Reply(calls=[("book_visit", {"day": "Friday"})]),
        "It is booked.",
        words=("cancel the call back", "book friday"),
    )
    tool = {
        "description": "Do it.",
        "url": f"{stand.doubles}/tools/{key}/x",
        "headers": {"X-Agent-Secret": "s"},
    }
    call.session["tools"] = [
        {**tool, "name": "cancel_return_call", "properties": {}, "required": []},
        {
            **tool,
            "name": "book_visit",
            "properties": {"day": {"type": "string", "description": "The day"}},
            "required": ["day"],
            "say_before": "One minute, booking it.",
        },
    ]
    call.replies.insert(1, Reply(["Done. "]))
    phone = await _one_turn(stand, call, key)
    phone.say(0.6)
    await phone.until_agent_stops(quiet_s=1.5)
    await phone.hang_up()
    report = await report_of(call)
    assert call.refused == []
    after_the_first = call.asked[1]["contents"]
    assert [sorted(next(iter(p)) for p in c["parts"]) for c in after_the_first[2:4]] == [
        ["functionCall", "text"],
        ["functionResponse"],
    ]
    # The waiting line was heard, and the request after it ends on what the action answered.
    assert "One minute, booking it." in said_by(report, "agent")[-1]
    assert report["fillers"] == ["One minute, booking it."]
    assert "functionResponse" in call.asked[3]["contents"][-1]["parts"][0]
    assert "One minute" not in json.dumps(call.asked[3]["contents"])


# -- a second request ------------------------------------------------------------------------


async def test_a_slow_answer_is_asked_for_again_beside_it(stand: Stand) -> None:
    key, call = stand.call(
        Reply(["The first one speaks late."], wait_s=2.5),
        Reply(["Nine to six."], wait_s=0.2),
        words=("when are you open",),
        thinking=BESIDE,
    )
    call.asked_beside = True
    phone = await _one_turn(stand, call, key, quiet_s=2.5)
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING, "Nine to six."], "and the late one is never heard"
    assert len(call.asked) == 2 and call.asked[0]["contents"] == call.asked[1]["contents"]
    assert report["timings"][0]["first_token_ms"] < 2000
    assert (report["second_requests"], report["second_requests_won"]) == (1, 1)
    # A request dropped before its first piece is not billed.
    assert report["spend"]["input_tokens"] == 1000
    assert report["service_spend"]["input_tokens"] == 1000


async def test_off_a_slow_answer_is_given_up_after_three_seconds(stand: Stand) -> None:
    key, call = stand.call(
        Reply(["The first one speaks late."], wait_s=6),
        "Nine to six.",
        words=("when are you open",),
        thinking={"second_after_ms": 0},
    )
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_speaks(8)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING, "Nine to six."]
    assert 2900 < report["timings"][0]["first_token_ms"] < 4200


async def test_an_action_wanted_by_both_runs_once(stand: Stand) -> None:
    wanted = [("book_visit", {"day": "Friday"})]
    key, call = stand.call(
        # The stand-in gives the second the same answer, so both want it.
        Reply(calls=wanted, wait_s=0.9),
        "It is booked.",
        words=("book friday",),
        thinking=BESIDE,
        turn_taking={"early_answers": False},
    )
    call.asked_beside = True
    call.session["tools"] = [
        {
            "name": "book_visit",
            "description": "Book.",
            "properties": {"day": {"type": "string", "description": "The day"}},
            "required": ["day"],
            "url": f"{stand.doubles}/tools/{key}/book_visit",
            "headers": {},
        }
    ]
    phone = await _one_turn(stand, call, key, quiet_s=2.0)
    await phone.hang_up()
    report = await report_of(call)
    assert len(call.asked) == 3 and len(call.tools) == 1
    assert said_by(report, "agent") == [OPENING, "It is booked."]


@pytest.mark.parametrize("status", [429, 503])
async def test_another_model_answers_where_the_first_fails(stand: Stand, status: int) -> None:
    key, call = stand.call(
        "Nine to six.", words=("when are you open",), thinking={**BESIDE, "second_model": OTHER}
    )
    first = call.session["thinking"]["model"]
    call.model_fails[first] = [status]
    phone = await _one_turn(stand, call, key)
    await phone.hang_up()
    report = await report_of(call)
    assert [a["model"] for a in call.asked] == [first, OTHER]
    assert said_by(report, "agent") == [OPENING, "Nine to six."]
    assert (report["failed_provider"], report["second_model"]) == ("", OTHER)
    # At its own price, so apart from the agent's own model's, on both counts of it.
    spend = report["spend"]
    assert (spend["input_tokens"], spend["second_model_input_tokens"]) == (0, 1000)
    assert (spend["second_model_cached_tokens"], spend["second_model_output_tokens"]) == (600, 10)
    assert report["service_spend"]["input_tokens"] == 0
    assert call.asked[1]["generationConfig"]["thinkingConfig"] == {"thinking_level": "MINIMAL"}


async def test_neither_answers_and_the_caller_is_asked_once(stand: Stand) -> None:
    key, call = stand.call(
        Reply(status=503),
        Reply(status=503),
        words=("when are you open",),
        thinking=BESIDE,
    )
    phone = await _one_turn(stand, call, key)
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING, SAY_AGAIN]
    assert len(call.asked) == 2, "asked twice, and not twice over"


def test_second_requests_are_a_share_of_the_first() -> None:
    now = [0.0]
    allowed = Allowance(now=lambda: now[0])
    given = 0
    for _ in range(40):
        allowed.asked(0.25)
        given += allowed.take()
    assert given == 11, "one to begin on, and a quarter"
    for _ in range(40):
        allowed.asked(0.25)
    assert [allowed.take() for _ in range(5)] == [True, True, True, False, False]
    for _ in range(40):
        allowed.asked(0.25)
    allowed.busy()
    assert not allowed.take()
    now[0] = 31.0
    assert allowed.take()


def _piece(text: str) -> Any:
    part = SimpleNamespace(text=text, thought=False, function_call=None)
    content = SimpleNamespace(parts=[part])
    return SimpleNamespace(candidates=[SimpleNamespace(content=content)], usage_metadata=None)


async def test_busy_without_another_model_waits_and_asks_once() -> None:
    class BusyError(Exception):
        status_code = 429

    asked: list[float] = []

    async def ask(_model: str) -> Any:
        asked.append(time.monotonic())
        if len(asked) == 1:
            raise BusyError

        async def stream() -> Any:
            yield _piece("Hello.")

        return stream()

    allowed = Allowance()
    plan = Plan("a", None, 0.2, 100, first_words_s=3, last_chance_s=4, next_words_s=4)
    asking = Asking(ask, plan, allowed)
    heard = [chunk.candidates[0].content.parts[0].text async for chunk in asking.answer()]
    assert heard == ["Hello."] and len(asked) == 2 and asked[1] - asked[0] >= 0.75
    allowed.asked(1)
    assert not allowed.take(), "and nothing is asked beside a slow one for a while"


async def test_a_second_model_that_refuses_us_does_not_end_the_call() -> None:
    """A refusal is taken for permanent and closes the line; the agent's own model was only busy."""

    class BusyError(Exception):
        status_code = 503

    class RefusedError(Exception):
        status_code = 400

    async def ask(model: str) -> Any:
        raise BusyError if model == "a" else RefusedError

    plan = Plan("a", "b", 0.2, 100, first_words_s=3, last_chance_s=4, next_words_s=4)
    with pytest.raises(BusyError):
        async for _ in Asking(ask, plan, Allowance()).answer():
            raise AssertionError


async def test_with_no_allowance_left_the_first_is_given_up_before_another_is_asked() -> None:
    open_now, most = 0, 0

    async def ask(_model: str) -> Any:
        async def stream() -> Any:
            nonlocal open_now, most
            open_now += 1
            most = max(most, open_now)
            try:
                await asyncio.sleep(0.6 if most == 1 and open_now == 1 else 0)
                yield _piece("Hello.")
            finally:
                open_now -= 1

        return stream()

    allowed = Allowance()
    while allowed.take():
        pass
    plan = Plan("a", None, 0.1, 0, first_words_s=0.3, last_chance_s=2, next_words_s=2)
    asking = Asking(ask, plan, allowed)
    async for _ in asking.answer():
        pass
    assert asking.asked_second and most == 1


async def test_nobody_answers_in_time() -> None:
    async def ask(_model: str) -> Any:
        await asyncio.sleep(60)

    plan = Plan("a", None, 0.1, 100, first_words_s=0.2, last_chance_s=0.2, next_words_s=1)
    asking = Asking(ask, plan, Allowance())
    with pytest.raises(TimeoutError):
        async for _ in asking.answer():
            raise AssertionError
    assert len(asking.given_up) == 2


# -- the same, asked of the real model ---------------------------------------------------------


async def test_every_shape_of_request_is_asked_about_and_a_refusal_said(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, call = stand.call(thinking={"second_model": OTHER})
    call.session["tools"] = [
        {
            "name": "cancel_return_call",
            "description": "Cancel it.",
            "properties": {},
            "required": [],
            "url": f"{stand.doubles}/tools/{key}/x",
            "headers": {},
        }
    ]
    session = VoiceSession.model_validate(call.session)
    cfg = worker_settings(stand.doubles)
    found = await check_shapes(cfg, session)
    names = {shape.name for shape in found}
    assert {f"tool {t}" for t in ("end_call", "voicemail_reached", "cancel_return_call")} <= names
    assert len(found) == requests_made(session)
    assert {shape.model for shape in found} == {session.thinking.model, OTHER}
    assert all(shape.accepted for shape in found), shapes_table(shapes_report(found))
    assert call.tools == [], "declared and never run"

    # As it was: Pipecat's own declaration of a tool that takes nothing.
    monkeypatch.setattr(Thinking, "adapter_class", GeminiLLMAdapter)
    broken = shapes_report(await check_shapes(cfg, session))
    assert broken["refused"] > 0
    assert "should be non-empty for OBJECT type" in shapes_table(broken)


async def test_the_command_says_what_it_asks_and_spends_nothing_unconfirmed(stand: Stand) -> None:
    key, call = stand.call()
    stand.world.measured = key
    notes: list[str] = []

    async def say(text: str) -> None:
        notes.append(text)

    cfg = worker_settings(stand.doubles)
    request = MeasureRequest(tools=True)
    options = Options(request=request, shapes=True, network=False)
    assert await measure(cfg, options, say) is None
    assert call.asked == [] and "Nothing was spent" in notes[-1]
    assert "none of the business's tools" in notes[1]
    assert stand.world.measure_asked[-1] == {"tools": True}
    result = await measure(cfg, replace(options, confirmed=True), say)
    assert result is not None and "accepted." in summary(result)
