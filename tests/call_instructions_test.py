"""Our call rules (D-850): the call frame `CALL_INSTRUCTIONS`, which every agent on Bolna and on
our own call loop runs on, and the opening rule our composed prompt carries. That the frame
reaches a Bolna call is `tests/bolna_adapter_test.py`'s."""

from __future__ import annotations

import pytest
from apps.api.agents import live_apply
from calevate_shared import engine as shared_engine
from calevate_shared.engine import CALL_INSTRUCTIONS, compose_engine_prompt
from tests.agent_config_fixtures import _cfg


def test_the_call_frame_is_never_blank() -> None:
    """D-856: the practice chat never reads `CALL_INSTRUCTIONS`, so only the call frame stays
    there, and blank would leave a call with no frame at all."""
    assert CALL_INSTRUCTIONS.strip()
    assert "You are on a phone call, speaking out loud" in CALL_INSTRUCTIONS
    assert "never mention lists, links, buttons or images" in CALL_INSTRUCTIONS


def test_every_agent_says_who_it_is_when_asked_then_goes_on() -> None:
    """Asked who is calling, an agent says who and why in one line and goes on to its first
    question (call of 22 Oct 2026, D-856; every direction since the call of 28 Oct 2026,
    D-912)."""
    for direction in ("inbound", "outbound", "both"):
        prompt = compose_engine_prompt(_cfg(direction=direction))
        assert shared_engine.OPENING_CONTINUES_RULE in prompt
    assert (
        "Asked who or why, or the business name said back? Both in one line, "
        "once, wait." in shared_engine.OPENING_CONTINUES_RULE
    )


def test_a_change_to_our_call_rules_republishes_every_live_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = live_apply.platform_prompt_revision()
    monkeypatch.setattr(shared_engine, "CALL_INSTRUCTIONS", f"{CALL_INSTRUCTIONS} Be brief.")
    assert live_apply.platform_prompt_revision() != before
