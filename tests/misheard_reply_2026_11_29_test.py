"""The Rytu Khata call of 29 Nov 2026: after a step, the recogniser turned the caller's "I
pressed it" into "no, why?", and the agent took it as a refusal. A "no" or "why" that does not
fit the step is checked once; a clear no is still honoured.

The rule rides in the screen call frame, which a guided call reads last and which is counted
apart from the agent prompt, so it takes nothing from the room kept for the owner's script.
"""

from __future__ import annotations

from calevate_shared.engine import (
    CALL_INSTRUCTIONS,
    SCREEN_CALL_INSTRUCTIONS,
    SCREEN_STEP_REMINDER,
    AgentConfig,
    compose_engine_prompt,
)

#: ThinnestAI's `voice.callInstructions` limit (openapi.json, D-850).
CALL_INSTRUCTIONS_LIMIT = 4_000

MISHEARD = 'A "no" or "why" that does not fit the step you just gave may be misheard'


def test_an_out_of_place_no_after_a_step_is_checked_once_and_a_clear_no_honoured() -> None:
    assert MISHEARD in SCREEN_STEP_REMINDER
    assert "ask once if it is done, and honour a clear no." in SCREEN_STEP_REMINDER
    assert SCREEN_CALL_INSTRUCTIONS.endswith(SCREEN_STEP_REMINDER)
    assert MISHEARD not in CALL_INSTRUCTIONS


def test_a_real_refusal_still_ends_the_ask() -> None:
    prompt = compose_engine_prompt(
        AgentConfig(
            tenant_id="t",
            agent_id="a",
            name="A",
            business="B",
            direction="outbound",
            language_primary="te-IN",
            system_prompt="Help them set up the app.",
            opening_line="",
            call_is_recorded=True,
            caller_has_screen=True,
        )
    )
    assert "Hesitant or not interested? Offer once, then close politely." in prompt


def test_the_call_frames_stay_within_the_engine_limit() -> None:
    for frame in (CALL_INSTRUCTIONS, SCREEN_CALL_INSTRUCTIONS):
        assert len(frame) <= CALL_INSTRUCTIONS_LIMIT
