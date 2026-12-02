"""Offline golden checks over the in-call prompt of several neutral businesses.

Each case in `tests/fixtures/in_call_golden_businesses.json` is a business type, a job, its
languages and its facts. The agent is built the way a publish builds it: the starter's
script compiled with the type's fields, the owner's quick facts spliced in, the known facts
spliced by `hot_facts.with_known_facts` for ThinnestAI, then composed. No model is called.

What is checked is what a model must never get wrong and the prompt alone decides:

* every fact the business gave reaches the call whole, in the client's words;
* the facts are read before the rules that govern them, and the rules last (D-1061);
* our own text names no trade, whatever the business is;
* the language rules are the agent's: its languages named, its registers only, no letters
  of a script it does not speak, the written-form rule only where a script needs it;
* the instructions box keeps the owner's room.

The checkers return problems rather than assert, so `test_the_checks_catch_*` can break a
prompt on purpose and see each one fail.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from apps.api.agents import hot_facts
from apps.api.agents.prompt_size import measure
from apps.api.agents.starters import captured_fields, starter_for
from apps.api.engine.thinnest import INSTRUCTIONS_MAX_CHARS, ThinnestEngine
from calevate_shared.call_script import (
    KNOWN_FACTS_LEAD,
    QUICK_FACTS_LEAD,
    CollectField,
    compile_call_script,
    native_steps,
    splice_quick_facts,
    without_outline,
)
from calevate_shared.engine import (
    ADDRESS_RULE,
    CLIENT_SCRIPT_CLOSE,
    CLIENT_SCRIPT_OPEN,
    TURN_START_REMINDER,
    WALK_THROUGH_REMINDER,
    AgentConfig,
    PromptLayer,
    call_instructions,
    engine_prompt_layers,
    walks_callers_through,
)
from calevate_shared.languages import built_languages, find_language
from calevate_shared.spoken_guard import WRITTEN_FORM_RULE
from tests.agent_prompt_budget_test import OWNER_RESERVE
from tests.platform_prompt_trade_words_test import _found

FIXTURE = Path(__file__).parent / "fixtures" / "in_call_golden_businesses.json"

#: The order the model reads (D-1061): context first, then the rules over it, hard rule 5's
#: answers after every other rule, and the per-call values last for the engine's cache.
READ_ORDER: tuple[PromptLayer, ...] = (
    "preamble",
    "languages",
    "notices",
    "caller_memory",
    "client_script",
    "business_facts",
    "how_to_speak",
    "spoken_register",
    "what_you_can_do",
    "confidentiality",
    "truthful_answers",
    "this_call",
)

_QUOTED = re.compile(r'"[^"]*"')


@cache
def _cases() -> tuple[dict[str, Any], ...]:
    return tuple(json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"])


def _case(case_id: str) -> dict[str, Any]:
    return next(case for case in _cases() if case["id"] == case_id)


IDS = [case["id"] for case in _cases()]


@dataclass(frozen=True)
class Composed:
    cfg: AgentConfig
    layers: tuple[tuple[PromptLayer, str], ...]

    @property
    def prompt(self) -> str:
        return "\n\n".join(text for _layer, text in self.layers)

    def layer(self, name: PromptLayer) -> str:
        return dict(self.layers).get(name, "")


def _one_line(value: str) -> str:
    return " ".join(value.split())


def _agent(case: dict[str, Any], *, facts: bool = True) -> AgentConfig:
    starter = starter_for(case["vertical"], case["job"])
    script = starter.call_script(business=case["business"], language=case["language"])
    collect = [
        CollectField(label=field["label"], required=bool(field.get("required")))
        for field in captured_fields(case["vertical"])
    ]
    body = compile_call_script(script, collect=collect)
    if facts:
        body = splice_quick_facts(body, [tuple(pair) for pair in case["quick_facts"]])
    cfg = AgentConfig(
        tenant_id="t",
        agent_id="a",
        name=f"{case['business']} agent",
        business=case["business"],
        direction="inbound" if case["job"] == "answer_calls" else "outbound",
        language_primary=case["language"],
        languages_extra=list(case["extra_languages"]),
        system_prompt=without_outline(body),
        opening_line=script.opening_line,
        call_is_recorded=True,
        facts_in_knowledge=True,
        knowledge_tool="search_knowledge",
        script_steps=native_steps(script),
        engine_call_instructions=True,
        caller_has_screen=bool(case.get("caller_has_screen", False)),
    )
    if not facts:
        return cfg
    return hot_facts.with_known_facts(
        cfg, case["known_facts"], ThinnestEngine(api_key="ta_live_test")
    )


def _composed(case: dict[str, Any]) -> Composed:
    cfg = _agent(case)
    return Composed(cfg=cfg, layers=engine_prompt_layers(cfg))


# --- the checkers ------------------------------------------------------------------------


def fact_problems(case: dict[str, Any], composed: Composed) -> list[str]:
    """Each quick fact and known fact inside the client fence, whole and once."""
    script = composed.layer("client_script")
    fenced = script.removeprefix(CLIENT_SCRIPT_OPEN).removesuffix(CLIENT_SCRIPT_CLOSE)
    flat = _one_line(fenced)
    problems = [
        f"quick fact missing or cut: {part[:40]}"
        for pair in case["quick_facts"]
        for part in pair
        if _one_line(part) not in flat
    ]
    lines = fenced.splitlines()
    for fact in case["known_facts"]:
        if lines.count(f"- {_one_line(fact)}") != 1:
            problems.append(f"known fact missing, cut or repeated: {fact[:40]}")
    if case["quick_facts"] and QUICK_FACTS_LEAD not in fenced:
        problems.append("no quick facts section")
    if case["known_facts"] and KNOWN_FACTS_LEAD not in fenced:
        problems.append("no known facts section")
    return problems


def order_problems(composed: Composed) -> list[str]:
    """The layers present, in `READ_ORDER`."""
    names = [layer for layer, _text in composed.layers]
    expected = [layer for layer in READ_ORDER if layer in names]
    return [] if names == expected else [f"layers read as {names}, not {expected}"]


def trade_problems(composed: Composed) -> list[str]:
    """Trade words in the text we write: every layer but the client's script, with the
    client's own words quoted in the notices and the business's own name taken out, and our
    call rules."""
    ours = [
        _QUOTED.sub(" ", text) if layer == "notices" else text
        for layer, text in composed.layers
        if layer != "client_script"
    ]
    ours.append(call_instructions(composed.cfg))
    return sorted(_found("\n".join(ours).replace(composed.cfg.business, " ")))


def _scripts_of(tags: Sequence[str]) -> set[str]:
    rows = [find_language(tag) for tag in tags]
    return {row.script.iso15924 for row in rows if row is not None}


def language_problems(composed: Composed) -> list[str]:
    cfg = composed.cfg
    tags = (cfg.language_primary, *cfg.languages_extra)
    names = [row.english_name for tag in tags if (row := find_language(tag)) is not None]
    problems: list[str] = []
    languages = composed.layer("languages")
    if cfg.languages_extra and not all(name in languages for name in names):
        problems.append("the languages layer does not name every language")
    register = composed.layer("spoken_register").splitlines()[1:]
    strays = [line for line in register if not line.startswith(tuple(f"{n}:" for n in names))]
    problems += [f"register line for another language: {line[:30]}" for line in strays]
    spoken = _scripts_of(tags)
    whole = "\n".join(
        [composed.prompt, call_instructions(cfg), *(s.detail for s in cfg.script_steps)]
    )
    for row in built_languages():
        pattern = row.script.char_class
        if row.script.iso15924 in spoken or pattern is None:
            continue
        if re.search(pattern, whole):
            problems.append(f"{row.script.english_name} letters on a call that never uses them")
    latin_only = spoken == {"Latn"}
    if latin_only == (WRITTEN_FORM_RULE in composed.layer("how_to_speak")):
        problems.append("the written-form rule does not follow the agent's scripts")
    return problems


# --- the golden set ----------------------------------------------------------------------


@pytest.mark.parametrize("case_id", IDS)
def test_every_fact_reaches_the_call_whole(case_id: str) -> None:
    case = _case(case_id)
    assert fact_problems(case, _composed(case)) == []


@pytest.mark.parametrize("case_id", IDS)
def test_the_facts_are_read_before_the_rules_that_govern_them(case_id: str) -> None:
    composed = _composed(_case(case_id))
    assert order_problems(composed) == []
    prompt = composed.prompt
    assert prompt.index(KNOWN_FACTS_LEAD) < prompt.index("--- BUSINESS FACTS ---")
    assert prompt.index("--- BUSINESS FACTS ---") < prompt.index("--- HOW TO SPEAK ---")


@pytest.mark.parametrize("case_id", IDS)
def test_our_text_names_no_trade(case_id: str) -> None:
    assert trade_problems(_composed(_case(case_id))) == []


@pytest.mark.parametrize("case_id", IDS)
def test_the_language_rules_are_the_agents(case_id: str) -> None:
    assert language_problems(_composed(_case(case_id))) == []


@pytest.mark.parametrize("case_id", IDS)
def test_the_grounding_and_turn_rules_reach_every_call(case_id: str) -> None:
    composed = _composed(_case(case_id))
    facts = composed.layer("business_facts")
    assert "never a guess" in facts and "before saying you do not know" in facts
    assert "one question a turn" in composed.layer("how_to_speak").casefold()
    assert "No answer after searching" in composed.layer("what_you_can_do")
    assert TURN_START_REMINDER in call_instructions(composed.cfg)
    # D-1088: what a business does or needs is a fact; the reply rules read last on a call
    # cap a reply, forbid brackets and repeats; a walk-through's frame says one action.
    assert "what something is, does or needs" in facts
    frame = call_instructions(composed.cfg)
    assert "Two short sentences at most" in frame and "in brackets" in frame
    assert (WALK_THROUGH_REMINDER in frame) == walks_callers_through(composed.cfg)
    if composed.cfg.caller_has_screen:
        assert ADDRESS_RULE in composed.layer("how_to_speak")


@pytest.mark.parametrize("case_id", IDS)
def test_the_instructions_box_keeps_the_owners_room(case_id: str) -> None:
    """The bare starter leaves `OWNER_RESERVE` for every business type and language, and
    the agent with its facts fits the box."""
    case = _case(case_id)
    bare = measure(_agent(case, facts=False), INSTRUCTIONS_MAX_CHARS)
    print(f"{case_id}: starter {bare.total} chars, {bare.headroom} free")
    assert bare.total <= INSTRUCTIONS_MAX_CHARS - OWNER_RESERVE, (case_id, bare.total)
    assert measure(_composed(case).cfg, INSTRUCTIONS_MAX_CHARS).fits


# --- the checks catch what they guard ----------------------------------------------------


def _with_layer(composed: Composed, name: PromptLayer, text: str) -> Composed:
    return Composed(
        cfg=composed.cfg,
        layers=tuple((layer, text if layer == name else body) for layer, body in composed.layers),
    )


def test_the_checks_catch_a_cut_or_missing_fact() -> None:
    case = _case("restaurant_hindi_and_english_answers")
    composed = _composed(case)
    script = composed.layer("client_script")
    known = _one_line(case["known_facts"][0])
    cut = _with_layer(composed, "client_script", script.replace(known, known[:30]))
    assert fact_problems(case, cut)
    answer = case["quick_facts"][0][1]
    dropped = _with_layer(composed, "client_script", script.replace(answer, ""))
    assert fact_problems(case, dropped)


def test_the_checks_catch_the_rules_read_before_the_script() -> None:
    composed = _composed(_case("salon_english_answers"))
    layers = dict(composed.layers)
    old = ("preamble", "how_to_speak", "business_facts", "notices", "client_script")
    moved = Composed(
        cfg=composed.cfg,
        layers=tuple((name, layers[name]) for name in old if name in layers),
    )
    assert order_problems(moved)


def test_the_checks_catch_a_trade_word_and_a_stray_script() -> None:
    composed = _composed(_case("salon_english_answers"))
    facts = composed.layer("business_facts")
    assert trade_problems(_with_layer(composed, "business_facts", f"{facts} Check the stock."))
    telugu = find_language("te-IN")
    assert telugu is not None and telugu.script.block is not None
    stray = chr(telugu.script.block[0] + 0x15)
    assert language_problems(_with_layer(composed, "business_facts", f"{facts} {stray}"))
