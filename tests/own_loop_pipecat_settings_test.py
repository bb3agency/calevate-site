"""The console settings for Pipecat's own machinery in our call loop reach every call's session,
with Pipecat's documented defaults."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from apps.api.agents import llm_models, own_model
from apps.api.core.errors import ProblemError
from apps.api.core.platform_config import LIVE, applies_rule
from apps.api.core.settings import get_settings
from apps.api.engine.pipecat import _second_model
from apps.api.engine.voice_parts import one_report
from apps.api.engine.voice_records import HeldAgent
from apps.api.engine.voice_sessions import SessionCall, build_session
from apps.api.ops.config_catalog import FIELD_META
from apps.api.ops.config_service import validated_value
from whyb_shared.engine import AgentConfig
from whyb_shared.voice_session import CallReport, CallSpend, CameBack, VoiceSession

OTHER_MODEL = "gemini-3.5-flash-lite"

#: Each setting, its default, a value inside its range and one outside.
SETTINGS = (
    ("own_loop_voicemail_quiet_ms", 1000, 1500, 200),
    ("own_loop_voicemail_message_wait_ms", 2000, 3000, 400),
    ("own_loop_keypad_wait_ms", 2000, 3000, 400),
    ("own_loop_speculation_timeout_ms", 5000, 3000, 400),
    ("own_loop_idle_seconds", 300, 0, 7201),
    ("own_loop_second_request_ms", 1200, 0, 3000),
    ("own_loop_second_request_share_pct", 25, 50, 101),
    ("own_loop_lookup_filler_ms", 2200, 3000, 900),
    ("own_loop_stall_seconds", 10, 0, 601),
    ("own_loop_ask_after_quiet_ms", 0, 120, 1010),
)
SWITCHES = (
    ("own_loop_voicemail_hold_opening", True),
    ("own_loop_voicemail_message", False),
    ("own_loop_voice_failover", True),
    ("own_loop_opening_ahead", True),
)


def session(
    direction: str = "outbound", *, part: int = 0, came_back: CameBack | None = None, **over: Any
) -> VoiceSession:
    values: dict[str, Any] = {
        "tenant_id": "0192f0c1-0000-7000-8000-000000000001",
        "agent_id": "0192f0c1-0000-7000-8000-000000000002",
        "name": "Varsha",
        "direction": direction,
        "language_primary": "te-IN",
        "system_prompt": "Answer the phone.",
        "opening_line": "Hello, this is the shop.",
        "engine_voice_id": "sarvam-v3-priya",
        "detect_machines": True,
        **over,
    }
    agent = HeldAgent(
        ref="pipecat:t:a",
        config=AgentConfig(**values),
        tools=(),
        override=None,
        forward=None,
        updated_at=datetime.now(UTC),
    )
    call = SessionCall(
        ref="pipecat:t:c",
        direction=direction,
        time_limit_s=600,
        values={},  # type: ignore[arg-type]
        part=part,
        came_back=came_back,
    )
    return build_session(agent, call)


@pytest.mark.parametrize(("key", "default", "inside", "outside"), SETTINGS)
def test_each_number_is_a_live_console_setting(
    key: str, default: int, inside: int, outside: int
) -> None:
    assert getattr(get_settings(), key) == default
    validated_value(key, inside)
    with pytest.raises(ProblemError):
        validated_value(key, outside)
    assert applies_rule(key).applies == LIVE
    assert key in FIELD_META


@pytest.mark.parametrize(("key", "default"), SWITCHES)
def test_each_switch_is_a_live_console_setting(key: str, default: bool) -> None:
    assert getattr(get_settings(), key) is default
    assert applies_rule(key).applies == LIVE
    assert key in FIELD_META


def test_the_defaults_reach_a_call_as_the_loop_reads_them() -> None:
    sent = session()
    manners, loop = sent.manners, sent.loop
    assert manners.leave_on_voicemail and manners.voicemail_hold_opening
    assert (manners.voicemail_quiet_ms, manners.voicemail_message_wait_ms) == (1000, 2000)
    assert manners.voicemail_message is False
    assert sent.turn_taking.keypad_wait_ms == 2000
    assert (loop.speculation_timeout_ms, loop.idle_seconds, loop.heartbeat_seconds) == (
        5000,
        300,
        10,
    )
    assert loop.voice_failover is True
    assert sent.turn_taking.ask_after_quiet_ms == 0


def test_a_change_in_the_console_reaches_the_next_call(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in {
        "own_loop_voicemail_hold_opening": False,
        "own_loop_voicemail_quiet_ms": 1500,
        "own_loop_voicemail_message": True,
        "own_loop_voicemail_message_wait_ms": 3000,
        "own_loop_keypad_wait_ms": 4000,
        "own_loop_speculation_timeout_ms": 2500,
        "own_loop_idle_seconds": 0,
        "own_loop_stall_seconds": 0,
        "own_loop_voice_failover": False,
        "own_loop_ask_after_quiet_ms": 150,
    }.items():
        monkeypatch.setattr(get_settings(), name, value)
    sent = session()
    manners, loop = sent.manners, sent.loop
    assert not manners.voicemail_hold_opening and manners.voicemail_message
    assert (manners.voicemail_quiet_ms, manners.voicemail_message_wait_ms) == (1500, 3000)
    assert sent.turn_taking.keypad_wait_ms == 4000
    assert (loop.speculation_timeout_ms, loop.idle_seconds, loop.heartbeat_seconds) == (
        2500,
        0,
        0,
    )
    assert loop.voice_failover is False
    assert sent.turn_taking.ask_after_quiet_ms == 150


def test_a_call_that_rings_in_is_never_checked_for_a_mailbox() -> None:
    assert session(direction="inbound").manners.leave_on_voicemail is False


def test_only_the_first_part_of_a_placed_call_is_checked_for_a_mailbox() -> None:
    """A later part goes on with whoever was already talking to the agent."""
    assert session().manners.leave_on_voicemail is True
    back = CameBack(note="They were put through and nobody picked up.", began_ms=40_000)
    assert session(part=1, came_back=back).manners.leave_on_voicemail is False
    assert session(part=1).manners.leave_on_voicemail is False


def test_how_a_slow_answer_is_asked_for_again_reaches_a_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = session()
    assert (sent.thinking.second_after_ms, sent.thinking.second_share_pct) == (1200, 25)
    assert sent.thinking.second_model is None and sent.manners.lookup_filler_after_ms == 2200
    monkeypatch.setattr(get_settings(), "own_loop_second_request_ms", 0)
    monkeypatch.setattr(get_settings(), "own_loop_lookup_filler_ms", 3000)
    sent = session()
    assert (sent.thinking.second_after_ms, sent.manners.lookup_filler_after_ms) == (0, 3000)


def _priced(monkeypatch: pytest.MonkeyPatch, *models: str) -> None:
    monkeypatch.setattr(llm_models, "llm_price_is_billable", lambda model: model in models)
    monkeypatch.setattr(llm_models, "installed_llm_providers", lambda: frozenset({"google"}))


async def test_another_model_is_asked_only_once_its_price_is_attested(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _priced(monkeypatch)
    with pytest.raises(ProblemError) as refused:
        await own_model.assert_second_model_offerable(OTHER_MODEL)
    assert refused.value.code == "own_model_not_offered"
    monkeypatch.setattr(get_settings(), "own_loop_second_model", OTHER_MODEL)
    assert session().thinking.second_model is None, "nor on a call, whatever was saved"

    _priced(monkeypatch, OTHER_MODEL)
    await own_model.assert_second_model_offerable(OTHER_MODEL)
    assert session().thinking.second_model == OTHER_MODEL
    assert session(engine_own_model=OTHER_MODEL).thinking.second_model is None, "not itself"
    await own_model.assert_second_model_offerable(None)


async def test_a_model_google_keeps_from_our_project_is_never_the_second(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _priced(monkeypatch, "gemini-2.5-flash-lite")
    with pytest.raises(ProblemError):
        await own_model.assert_second_model_offerable("gemini-2.5-flash-lite")


def _report(**spend: int) -> CallReport:
    now = datetime.now(UTC)
    return CallReport(
        engine_call_id="pipecat:t:c",
        carrier_call_id="c",
        end_reason="agent_finished",
        answered_at=now,
        ended_at=now,
        prompt_sha256="",
        second_model=OTHER_MODEL if spend else "",
        spend=CallSpend(input_tokens=5000, **spend),
    )


def test_what_the_second_model_used_is_metered_at_its_own_price() -> None:
    used = _second_model(
        _report(
            second_model_input_tokens=4000,
            second_model_cached_tokens=1000,
            second_model_output_tokens=60,
        )
    )
    assert [(u.component, u.provider, u.model) for u in used] == [("model", "google", OTHER_MODEL)]
    assert (used[0].input_tokens, used[0].cached_input_tokens, used[0].output_tokens) == (
        4000,
        1000,
        60,
    )
    assert _second_model(_report()) == [] == _second_model(None)


def test_a_call_in_two_parts_counts_the_second_model_of_both() -> None:
    first = _report(second_model_input_tokens=100, second_model_output_tokens=5)
    whole = one_report(
        [first.model_copy(update={"second_requests": 2, "second_requests_won": 1}), _report()]
    )
    assert (whole.second_model, whole.second_requests, whole.second_requests_won) == (
        OTHER_MODEL,
        2,
        1,
    )
    assert whole.spend.second_model_input_tokens == 100
