"""In-call rules from the Rytu Khata campaign call of 29 Nov 2026, for every agent.

Each rule is platform text, so it must reach every composed prompt that can need it: every
language, direction and HOW TO SPEAK form (plain, example-led, a script with its own
step-by-step lead), not only the agent the call came from.
"""

from __future__ import annotations

import pytest
from apps.api.reliability.engine_actions import ACTION_NAMES, CALLBACK, definitions
from apps.api.worker.in_call_tools import callback_booked_say
from calevate_shared import spoken_style
from calevate_shared.call_script import PROCEDURE_HEADER, PROCEDURE_LEAD, STEP_EXAMPLES_LEAD
from calevate_shared.engine import (
    CALL_BACK_TIME_RULE,
    DAYS_RULE,
    SCREEN_PLACE_RULE,
    AgentConfig,
    compose_engine_prompt,
    engine_prompt_layers,
    screen_steps_bullet,
    walks_callers_through,
)

_PLAIN = "[TASK FLOW]\nHelp them."
#: An example-led walk-through as it compiles: the action lead, then the example turns.
_EXAMPLE_LED = (
    f"[TASK FLOW]\nHelp them.\n{PROCEDURE_HEADER} {PROCEDURE_LEAD}\n{STEP_EXAMPLES_LEAD}\n"
    "1. Open it."
)
_PROCEDURE = f"[TASK FLOW]\nHelp them.\n{PROCEDURE_HEADER} {PROCEDURE_LEAD}\n1. Open it."

OPEN_QUESTION = "An open question alone, no guess; answer their reason first."
CHANGED_CHOICE = "A changed earlier choice? Redo it."
SIGHT = 'Waiting on what they see? Only their description moves on, never "OK", "done" or "next".'
ANYTHING_ELSE = '"Anything else?" once a call, at the end, if the script allows;'


def _cfg(
    language: str = "te-IN", direction: str = "outbound", script: str = _PLAIN, **kw: object
) -> AgentConfig:
    return AgentConfig(
        tenant_id="t",
        agent_id="a",
        name="A",
        business="B",
        direction=direction,
        language_primary=language,
        system_prompt=script,
        opening_line="",
        call_is_recorded=True,
        **kw,  # type: ignore[arg-type]
    )


CONFIGS = [
    _cfg("te-IN"),
    _cfg("hi-IN"),
    _cfg("en-IN"),
    _cfg("ta-IN"),
    _cfg("te-IN", direction="inbound"),
    _cfg("te-IN", direction="both"),
    _cfg("te-IN", languages_extra=["hi-IN", "en-IN"]),
    _cfg("te-IN", caller_has_screen=True),
    _cfg("te-IN", script=_EXAMPLE_LED),
    _cfg("te-IN", script=_EXAMPLE_LED, caller_has_screen=True),
    _cfg("te-IN", script=_PROCEDURE),
    _cfg("en-IN", script=_PROCEDURE, caller_has_screen=True),
]


@pytest.mark.parametrize("cfg", CONFIGS)
def test_every_conversation_rule_reaches_every_how_to_speak(cfg: AgentConfig) -> None:
    how = dict(engine_prompt_layers(cfg))["how_to_speak"]
    for rule in (OPEN_QUESTION, CHANGED_CHOICE, ANYTHING_ELSE):
        assert rule in how, rule
    assert how in compose_engine_prompt(cfg)


@pytest.mark.parametrize("cfg", CONFIGS)
def test_a_step_that_waits_for_a_sight_is_said_once_platform_or_script(cfg: AgentConfig) -> None:
    """Without a step-by-step lead a walk-through hears it from the platform; with one, the
    lead says it (`PROCEDURE_LEAD`: a bare "OK" is not a sight), never both."""
    prompt = compose_engine_prompt(cfg)
    if PROCEDURE_LEAD in (cfg.system_prompt or ""):
        assert SIGHT not in prompt
        assert 'Waits on a sight? "OK" is not it.' in PROCEDURE_LEAD
    elif walks_callers_through(cfg):
        assert SIGHT in prompt


@pytest.mark.parametrize("cfg", CONFIGS)
def test_no_blanket_bare_ok_rule_so_a_plain_tap_is_not_questioned(cfg: AgentConfig) -> None:
    """(a) Only a step that waits for a sight needs their description (founder, 29 Nov)."""
    how = dict(engine_prompt_layers(cfg))["how_to_speak"]
    assert 'A bare "OK" is not done.' not in how
    assert 'Anything else?" once, when the task is done' not in how


@pytest.mark.parametrize("cfg", [c for c in CONFIGS if c.caller_has_screen])
def test_a_screen_agent_never_places_a_button_it_was_not_told_of(cfg: AgentConfig) -> None:
    how = dict(engine_prompt_layers(cfg))["how_to_speak"]
    assert SCREEN_PLACE_RULE in how
    assert "Ask what they see, guide from that." in SCREEN_PLACE_RULE
    assert SCREEN_PLACE_RULE in screen_steps_bullet(cfg.language_primary)


@pytest.mark.parametrize("script", [_EXAMPLE_LED, _PROCEDURE])
def test_a_walk_through_without_the_screen_switch_carries_it_too(script: str) -> None:
    """Platform text, so it reaches an owner who wrote no such rule."""
    prompt = compose_engine_prompt(_cfg(script=script))
    assert prompt.count(SCREEN_PLACE_RULE) == 1
    assert (
        compose_engine_prompt(_cfg(script=script, caller_has_screen=True)).count(SCREEN_PLACE_RULE)
        == 1
    )


def test_an_agent_that_walks_nobody_through_a_screen_carries_no_screen_place_rule() -> None:
    assert SCREEN_PLACE_RULE not in compose_engine_prompt(_cfg())


@pytest.mark.parametrize("direction", ["inbound", "outbound", "both"])
def test_a_call_back_is_the_callers_own_day_and_time(direction: str) -> None:
    layer = dict(engine_prompt_layers(_cfg(direction=direction)))["what_you_can_do"]
    assert CALL_BACK_TIME_RULE in layer
    assert "Ask the day and time once" in CALL_BACK_TIME_RULE
    assert "Book only what they say or agree to." in CALL_BACK_TIME_RULE
    assert DAYS_RULE in layer
    assert "offer the soonest" not in DAYS_RULE


def test_a_trial_agent_gets_no_call_back_rule() -> None:
    layer = dict(engine_prompt_layers(_cfg(callbacks_offered=False)))["what_you_can_do"]
    assert CALL_BACK_TIME_RULE not in layer


def test_the_call_back_tool_offers_a_time_for_a_day_and_books_only_what_was_agreed() -> None:
    action = next(d for d in definitions("thinnest", "agt_x") if d.name == ACTION_NAMES[CALLBACK])
    # D-1088: a day alone gets the tool's offered time, asked once, not "what time?" again.
    assert "Given a day only, call it with that day and the time left empty" in (action.description)
    assert "Book only what they said or agreed to" in action.description
    assert "resolve it yourself" not in action.description


def test_the_booked_answer_says_it_once_with_one_goodbye() -> None:
    class _Slot:
        spoken = "Tuesday, 1 December, at 10 am"

    say = callback_booked_say(_Slot())  # type: ignore[arg-type]
    # The caller heard the time at the read-back; a time in this answer was said again.
    assert _Slot.spoken not in say
    assert "Never say the day or time again" in say
    assert "say goodbye once" in say


def test_bookish_profit_and_loss_and_sales_are_swapped_for_the_english_people_say() -> None:
    """For the writers and the checks; not quoted in the in-call prompt (budget)."""
    style = spoken_style.style_for("te-IN")
    assert style is not None
    swaps = dict(style.word_swaps)
    assert swaps["లాభనష్టాలు"] == "profit, loss"
    assert swaps["అమ్మకాలు"] == "sales"
