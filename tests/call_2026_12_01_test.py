"""The production call of 1 Dec 2026 (D-1088): Varsha, outbound, Telugu, a phone-app set-up
campaign on our own Gemini 3 model.

Each fault of that call, read off the transcript in `fixtures/call_2026_12_01_varsha.json`,
must be named by the checks we ship (`turn_checks`, `call_rules.said_line_problem`) at the
reply where it happened; and an agent like Varsha must now be published with the rule that
answers each one, the glossed words taken out of what it is shown, and the console's
temperature.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from apps.api.agents import turn_checks
from apps.api.agents.call_mistakes import LESSONS
from apps.api.agents.call_rules import said_line_problem
from apps.api.reliability import engine_actions
from apps.api.worker import in_call_tools
from calevate_shared.call_script import (
    CallScript,
    compile_call_script,
    native_steps,
    render_steps,
    without_outline,
)
from calevate_shared.calling_window import IST, Slot, offer_on_day
from calevate_shared.engine import (
    ADDRESS_RULE,
    CALL_BACK_TIME_RULE,
    THINNEST_OWN_MODEL_DEFAULT,
    TURN_START_REMINDER,
    WALK_THROUGH_REMINDER,
    AgentConfig,
    call_instructions,
    call_temperature,
    compose_engine_prompt,
    engine_prompt_layers,
)
from calevate_shared.spoken_guard import brackets_problem, said_as_read
from calevate_shared.spoken_marks import without_glosses

FIXTURE = Path(__file__).parent / "fixtures" / "call_2026_12_01_varsha.json"
CALL: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
LANGUAGE = CALL["language"]


@dataclass(frozen=True)
class _Exchange:
    said: str
    reply: str
    tools: tuple[str, ...] = field(default=())


EXCHANGES = tuple(_Exchange(e["said"], e["reply"]) for e in CALL["exchanges"])


def _kinds_at() -> list[set[str]]:
    """Each reply's kinds: its own (`turn_problems`) and those the conversation shows first
    at that reply (`conversation_problems`, each kind once, so read off growing prefixes)."""
    out: list[set[str]] = []
    before: set[str] = set()
    for i, exchange in enumerate(EXCHANGES):
        own = {
            p.kind
            for p in turn_checks.turn_problems(
                exchange.reply, caller_said=exchange.said, language=LANGUAGE, names=["Varsha"]
            )
        }
        whole = {
            p.kind
            for p in turn_checks.conversation_problems(
                EXCHANGES[: i + 1], opening=CALL["opening"], known=CALL["known"], language=LANGUAGE
            )
        }
        out.append(own | (whole - before))
        before = whole
    return out


KINDS_AT = _kinds_at()


@pytest.mark.parametrize("fault", CALL["faults"], ids=[f["fault"] for f in CALL["faults"]])
def test_each_fault_of_the_call_is_named_where_it_happened(fault: dict[str, Any]) -> None:
    assert fault["kind"] in KINDS_AT[fault["exchange"]], (
        fault,
        sorted(KINDS_AT[fault["exchange"]]),
    )


def test_every_new_kind_is_an_in_call_kind_with_words_an_owner_reads() -> None:
    for kind in ("spelled_out", "asked_answered", "restated", "invented_label", "unbacked_claim"):
        assert kind in turn_checks.IN_CALL_KINDS and kind in LESSONS
        assert kind in turn_checks.SOUND_KINDS | turn_checks.JOB_KINDS
    assert "unbacked_claim" in turn_checks.JOB_KINDS


def test_the_said_line_checks_name_the_brackets_and_the_reaction() -> None:
    glossed = said_line_problem("turn", CALL["exchanges"][2]["reply"])
    assert glossed is not None and "brackets" in glossed
    assert brackets_problem("turn", CALL["glossed"]["clean"]) is None
    reaction = said_line_problem("turn", CALL["exchanges"][7]["reply"])
    assert reaction is not None and "reaction" in reaction


def test_spelling_is_the_answer_once_the_caller_asks_for_it() -> None:
    reply = CALL["exchanges"][13]["reply"]
    kinds = {p.kind for p in turn_checks.turn_problems(reply, caller_said="please spell it")}
    assert "spelled_out" not in kinds
    assert turn_checks.spelled_out("Open the ATM page.") is None
    assert turn_checks.spelled_out("Type r y t u k h a t a dot com.") == "r y t u k h a t a"


def test_a_label_the_agent_was_given_is_not_invented() -> None:
    assert turn_checks.invented_label("Tap 'Add to Home screen' now.", CALL["known"]) is None
    assert turn_checks.invented_label("Tap 'Install now'.", CALL["known"]) == "Install now"
    assert turn_checks.invented_label("It's the farmer's app.", "") is None


# --- the glosses are taken out of what the in-call model is shown -----------------------


def test_a_gloss_in_other_letters_is_said_once() -> None:
    glossed = CALL["glossed"]
    assert without_glosses(glossed["said"]) == glossed["clean"]
    assert without_glosses(glossed["address_said"]) == glossed["address_clean"]
    assert said_as_read(glossed["said"]) == glossed["clean"]
    # A repeat in the same letters goes; an English aside that says something stays.
    assert without_glosses("Tap Add to Home screen (Add to Home screen).") == (
        "Tap Add to Home screen."
    )
    assert without_glosses("Open Play Store (Android).") == "Open Play Store (Android)."
    assert without_glosses("Hello {{lead_name}}.") == "Hello {{lead_name}}."


def _script() -> CallScript:
    return CallScript.model_validate(CALL["script"])


def _varsha(*, screen: bool = False) -> AgentConfig:
    script = _script()
    body = compile_call_script(script, languages=[LANGUAGE])
    return AgentConfig(
        tenant_id="t",
        agent_id="a",
        name="Varsha",
        business="Rytu Khata",
        direction="outbound",
        language_primary=LANGUAGE,
        system_prompt=without_outline(body),
        opening_line=script.outbound_opening_line,
        call_is_recorded=True,
        facts_in_knowledge=True,
        knowledge_tool="search_knowledge",
        script_steps=native_steps(script, languages=[LANGUAGE]),
        engine_call_instructions=True,
        caller_has_screen=screen,
        temperature=0.3,
        engine_own_model=THINNEST_OWN_MODEL_DEFAULT,
    )


@pytest.mark.parametrize("screen", [False, True])
def test_nothing_varsha_is_shown_holds_a_gloss(screen: bool) -> None:
    cfg = _varsha(screen=screen)
    shown = f"{compose_engine_prompt(cfg)}\n{render_steps(cfg.script_steps)}"
    for gloss in CALL["glossed"]["never_shown"]:
        assert gloss not in shown, gloss
    # The stored script is the owner's and keeps its words.
    assert "(Chrome)" in _script().stages[1].examples[LANGUAGE].turns[0]
    # The opening is spoken as stored.
    assert cfg.opening_line == CALL["script"]["outbound_opening_line"]


@pytest.mark.parametrize("screen", [False, True])
def test_varsha_carries_each_rule_the_call_broke(screen: bool) -> None:
    cfg = _varsha(screen=screen)
    layers = dict(engine_prompt_layers(cfg))
    frame = call_instructions(cfg)
    # Reaction openers, long turns, brackets, repeats, an answered question asked again.
    assert TURN_START_REMINDER in frame
    for rule in (
        "never with a word of agreement, thanks, praise or comfort",
        "Two short sentences at most",
        "Never write anything in brackets",
        "Never repeat a sentence of this reply or your last one",
        "ask again what they answered",
    ):
        assert rule in TURN_START_REMINDER
    # One action a turn, and only the labels the steps give.
    assert WALK_THROUGH_REMINDER in frame
    # The address said once as words, spelled only when asked; never the spelled example
    # as the way to say it.
    assert ADDRESS_RULE in layers["how_to_speak"]
    assert "Spell a word by letters only if they cannot find it" not in layers["how_to_speak"]
    # The call-back day and time asked once; a day alone gets the tool's offered time.
    assert CALL_BACK_TIME_RULE in layers["what_you_can_do"]
    assert "once" in CALL_BACK_TIME_RULE and "a day only" in CALL_BACK_TIME_RULE
    # What it does is a fact like any other.
    assert "what something is, does or needs" in layers["business_facts"]


def test_varsha_runs_at_the_console_temperature() -> None:
    assert call_temperature(_varsha()) == 0.3


# --- a day with no time gets one time to ask about ---------------------------------------


def test_a_day_alone_is_offered_the_calls_own_time_rounded_up() -> None:
    now = datetime(2026, 12, 1, 12, 17, tzinfo=IST).astimezone(UTC)
    offered = offer_on_day("2026-12-07", now=now, round_minutes=30)
    assert isinstance(offered, Slot)
    assert offered.spoken == "Monday 7 December at 12:30 PM"


def test_a_day_alone_called_late_is_offered_the_windows_opening() -> None:
    now = datetime(2026, 12, 1, 21, 40, tzinfo=IST).astimezone(UTC)
    offered = offer_on_day("2026-12-07", now=now, round_minutes=30)
    assert isinstance(offered, Slot)
    assert offered.at_ist.hour == 9 and offered.at_ist.day == 8


def test_the_tool_offers_a_time_for_a_day_and_asks_for_no_other() -> None:
    answer = in_call_tools._offer_for_day("2026-12-31")
    assert answer.status == "needs_confirmation" and answer.booked_for
    assert "Never ask for a time again" in answer.say
    assert "once" in engine_actions._CALLBACK_DESCRIPTION
    name = engine_actions.ACTION_NAMES[engine_actions.CALLBACK]
    callback = next(d for d in engine_actions.definitions("thinnest", "agent") if d.name == name)
    time_param = next(p for p in callback.parameters if p.name == "callback_time")
    assert time_param.required is False
