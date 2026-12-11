"""Each platform rule is said once (27 Nov 2026): the business line is said once, inside the
client fence, a script's own step lead and ending replace HOW TO SPEAK's versions, and the
placed-call claim rule leaves a step's example turns their weight."""

from __future__ import annotations

from calevate_shared.call_script import (
    BUSINESS_HEADER,
    PROCEDURE_HEADER,
    PROCEDURE_LEAD,
)
from calevate_shared.engine import (
    CALL_REASON_RULE,
    CLIENT_SCRIPT_OPEN,
    VOICE_STYLE_GUIDANCE,
    AgentConfig,
    compose_engine_prompt,
    fenced_script,
)

LINE = "An organic produce shop in Kukatpally."
BODY = f"{BUSINESS_HEADER}\n{LINE}\n\n[GOAL]\nHelp them.\n\n[ENDING]\nThank them and say bye."


def _cfg(body: str) -> AgentConfig:
    return AgentConfig(
        tenant_id="t",
        agent_id="a",
        name="A",
        business="Raghava Organics",
        direction="inbound",
        language_primary="te-IN",
        system_prompt=body,
        opening_line="",
        call_is_recorded=True,
    )


def test_the_business_line_is_said_once_inside_the_fence() -> None:
    assert fenced_script(BODY) == BODY
    prompt = compose_engine_prompt(_cfg(BODY))
    assert prompt.count(LINE) == 1
    assert prompt.index(CLIENT_SCRIPT_OPEN) < prompt.index(LINE)


def test_a_script_ending_replaces_the_platform_close() -> None:
    prompt = compose_engine_prompt(_cfg(BODY))
    assert "- Close as [ENDING] says, in one line, no recap, then one goodbye" in prompt
    assert "- Close: what happens next" in compose_engine_prompt(_cfg("[GOAL]\nHelp them."))


def test_a_scripts_step_lead_replaces_the_platform_step_walk() -> None:
    body = f"[GOAL]\nHelp.\n\n{PROCEDURE_HEADER} {PROCEDURE_LEAD}\nInstall: put the app on."
    prompt = compose_engine_prompt(_cfg(body))
    assert prompt.count("One action a turn") == 1
    assert '- Steps: never "done?" or "understood?"; to check, ask what they see.' in prompt
    assert "- Steps? One action a turn" in VOICE_STYLE_GUIDANCE


def test_the_claim_rule_holds_even_against_a_steps_line() -> None:
    assert "even if a step's line says it" in CALL_REASON_RULE
