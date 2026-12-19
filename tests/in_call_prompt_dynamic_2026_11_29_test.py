"""The in-call platform text follows the agent, not one client (founder, 29 Nov 2026).

What only a walk-through needs is composed for an agent that walks callers through something;
the screen frame follows the device its steps name; the rules about another script's letters
follow the agent's languages.
"""

from __future__ import annotations

from typing import Any

import pytest
from apps.api.agents.starters import starter_for
from whyb_shared.call_script import (
    OUTCOMES_HEADER,
    PROCEDURE_HEADER,
    PROCEDURE_LEAD,
    STEPS_LEAD,
    CallScript,
    ConversationStage,
    ProcedureStep,
    compile_call_script,
    walks_through,
)
from whyb_shared.engine import (
    COMPUTER_SCREEN_CALL_INSTRUCTIONS,
    SCREEN_CALL_INSTRUCTIONS,
    STUCK_SEARCH,
    AgentConfig,
    call_instructions,
    engine_prompt_layers,
    screen_steps_bullet,
    walks_callers_through,
)
from whyb_shared.spoken_guard import WRITTEN_FORM_RULE
from whyb_shared.verticals import all_keys

STEPS_RULE = '- Steps? One action a turn, then stop; never "say when done"'
ANYTHING_ELSE_ALONE = '- "Anything else?" once a call, at the end, if the script allows;'


def _cfg(script: str = "[TASK FLOW]\nHelp them.", **kw: Any) -> AgentConfig:
    fields: dict[str, Any] = {
        "tenant_id": "t",
        "agent_id": "a",
        "name": "A",
        "business": "B",
        "direction": "outbound",
        "language_primary": "te-IN",
        "system_prompt": script,
        "opening_line": "",
        "call_is_recorded": True,
        "knowledge_tool": "search_knowledge",
    }
    return AgentConfig(**{**fields, **kw})


def _layers(cfg: AgentConfig) -> dict[str, str]:
    return dict(engine_prompt_layers(cfg))


def _stage(sid: str, instruction: str, **kw: Any) -> ConversationStage:
    return ConversationStage(id=sid, name=sid.title(), instruction=instruction, **kw)


@pytest.mark.parametrize("vertical", all_keys())
@pytest.mark.parametrize("job", ["answer_calls", "call_leads"])
def test_no_starter_is_a_walk_through(vertical: str, job: str) -> None:
    script = starter_for(vertical, job).call_script(business="B", language="te-IN")  # type: ignore[arg-type]
    assert walks_through(script) is False


def test_a_script_walks_through_by_its_list_or_its_device_words() -> None:
    listed = CallScript(
        schema_version=2,
        stages=[
            _stage("one", "Help them.", procedure=[ProcedureStep(action="Tap Register.")]),
            _stage("two", "Close."),
        ],
    )
    worded = CallScript(
        schema_version=2,
        stages=[_stage("one", "Ask them to log in to the portal."), _stage("two", "Close.")],
    )
    for script in (listed, worded):
        assert walks_through(script)
        assert f"{OUTCOMES_HEADER} {STEPS_LEAD}" in compile_call_script(script)
    assert f"{PROCEDURE_HEADER} {PROCEDURE_LEAD}" in compile_call_script(listed)


def test_a_plain_agent_keeps_the_rules_every_call_needs() -> None:
    layers = _layers(_cfg())
    assert not walks_callers_through(_cfg())
    assert ANYTHING_ELSE_ALONE in layers["how_to_speak"]
    assert "Asked to repeat? Say it shorter." in layers["how_to_speak"]
    assert (
        "before answering about the business beyond the facts here or saying you do not know"
        in (layers["business_facts"])
    )


@pytest.mark.parametrize(
    "cfg",
    [
        _cfg(caller_has_screen=True),
        _cfg(f"[TASK FLOW]\nHelp them.\n{PROCEDURE_HEADER} {PROCEDURE_LEAD}\n1. Tap it."),
        _cfg("[TASK FLOW]\nHelp them install the app and log in."),
    ],
)
def test_a_walk_through_agent_carries_the_step_rules(cfg: AgentConfig) -> None:
    layers = _layers(cfg)
    assert walks_callers_through(cfg)
    assert STEPS_RULE in layers["how_to_speak"] or "- Steps: never" in layers["how_to_speak"]
    assert STUCK_SEARCH in layers["business_facts"]


def test_the_screen_frame_follows_the_device_the_steps_name() -> None:
    computer = _cfg("[TASK FLOW]\nOpen the website on your laptop.", caller_has_screen=True)
    assert call_instructions(computer) == COMPUTER_SCREEN_CALL_INSTRUCTIONS
    assert "click" in COMPUTER_SCREEN_CALL_INSTRUCTIONS
    assert "speaker" not in COMPUTER_SCREEN_CALL_INSTRUCTIONS
    assert screen_steps_bullet("te-IN", "click") in _layers(computer)["how_to_speak"]
    for script in ("[TASK FLOW]\nHelp them.", "[TASK FLOW]\nOn Android or a laptop, open it."):
        phone = _cfg(script, caller_has_screen=True)
        assert call_instructions(phone) == SCREEN_CALL_INSTRUCTIONS
        assert screen_steps_bullet("te-IN") in _layers(phone)["how_to_speak"]


def test_letters_rules_follow_the_agents_languages() -> None:
    english = _layers(_cfg(language_primary="en-IN"))["how_to_speak"]
    assert "Speak only English" in english and WRITTEN_FORM_RULE not in english
    telugu = _layers(_cfg(languages_extra=["en-IN"]))["how_to_speak"]
    assert WRITTEN_FORM_RULE in telugu
    assert "your language in English letters never switch" in telugu
    mixed = _layers(_cfg(language_primary="en-IN", languages_extra=["hi-IN"]))["how_to_speak"]
    assert WRITTEN_FORM_RULE in mixed
