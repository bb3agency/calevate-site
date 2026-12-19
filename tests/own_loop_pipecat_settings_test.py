"""The console settings for Pipecat's own machinery in our call loop reach every call's session,
with Pipecat's documented defaults."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from apps.api.core.errors import ProblemError
from apps.api.core.platform_config import LIVE, applies_rule
from apps.api.core.settings import get_settings
from apps.api.engine.voice_records import HeldAgent
from apps.api.engine.voice_sessions import SessionCall, build_session
from apps.api.ops.config_catalog import FIELD_META
from apps.api.ops.config_service import validated_value
from whyb_shared.engine import AgentConfig
from whyb_shared.voice_session import CameBack, VoiceSession

#: Each setting, its default, a value inside its range and one outside.
SETTINGS = (
    ("own_loop_voicemail_quiet_ms", 1000, 1500, 200),
    ("own_loop_voicemail_message_wait_ms", 2000, 3000, 400),
    ("own_loop_keypad_wait_ms", 2000, 3000, 400),
    ("own_loop_speculation_timeout_ms", 5000, 3000, 400),
    ("own_loop_idle_seconds", 300, 0, 7201),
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
