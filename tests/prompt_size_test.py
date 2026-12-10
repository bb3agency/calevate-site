"""The instructions' length, counted the way a publish sends them (D-752).

These pin: the count is the composed prompt's own length, by layer; the call rules our engines
read beside it are added to the per-turn figure; a length refusal is the owner's sentence with
the longest parts; a refused live update is shown on the agent; and the diagnosis tool prints
counts, never text.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from apps.api.agents import live_apply, prompt_size, script_builder
from apps.api.agents.engine_limits import (
    PROMPT_TOO_LONG,
    PromptTooLongError,
)
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine.fake import FakeEngine
from calevate_shared.call_script import CallScript, ScriptStep
from calevate_shared.engine import (
    CALL_INSTRUCTIONS,
    CONFIDENTIALITY_RULE,
    TRUTHFUL_ANSWER_MARKER,
    AgentConfig,
    call_instructions,
    compose_engine_prompt,
    engine_prompt_layers,
)
from sqlalchemy import text
from tests.hosted_voice_fakes import selected
from tests.publish_fixtures import _agent_with_script, bolna_fake

SECRET = "secret-staff-mobile-9876543210"


def _cfg(script: str, **kw: Any) -> AgentConfig:
    base: dict[str, Any] = {
        "tenant_id": "t",
        "agent_id": "a",
        "name": "Raghava Organics receptionist",
        "direction": "outbound",
        "language_primary": "te-IN",
        "system_prompt": script,
        "opening_line": "ఇది Raghava Organics AI assistant.",
        "call_is_recorded": True,
        "knowledge_tool": "search_knowledge",
    }
    return AgentConfig(**{**base, **kw})


SCRIPT = (
    "[BUSINESS]\nRaghava Organics\n\n[OBJECTIONS] In this spirit.\nQ: Too costly.\n"
    f"A: It is organic.\n\n[SPEAKING STYLE]\nTone: warm\nSay these names exactly like this: "
    f'chilli as "మిర్చి"\n\n[QUICK FACTS] These win.\n- {SECRET}'
)


# --- the count is the composed prompt's own length -------------------------------------


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"languages_extra": ["hi-IN", "en-IN"]},
        {"caller_memory_enabled": True},
        {"forwarded_line": True, "callbacks_offered": False},
        {"system_prompt": ""},
    ],
)
def test_the_layers_are_the_composed_prompt(extra: dict[str, Any]) -> None:
    cfg = _cfg(SCRIPT, **extra)
    prompt = compose_engine_prompt(cfg)
    assert "\n\n".join(t for _k, t in engine_prompt_layers(cfg)) == prompt
    size = prompt_size.measure(cfg, 8_000)
    assert size.total == len(prompt)
    assert sum(p.chars for p in size.layers) == len(prompt)


def test_every_layer_is_counted_and_the_script_adds_up() -> None:
    size = prompt_size.measure(_cfg(SCRIPT, languages_extra=["hi-IN"]), 8_000)
    keys = {p.key for p in size.layers}
    assert {
        "preamble",
        "how_to_speak",
        "languages",
        "spoken_register",
        "business_facts",
        "notices",
        "client_script",
        "what_you_can_do",
        "confidentiality",
        "truthful_answers",
        "separator",
    } <= keys
    script_layer = next(p.chars for p in size.layers if p.key == "client_script")
    assert sum(p.chars for p in size.script_parts) == script_layer
    labels = {p.label for p in size.script_parts}
    assert {"Objections", "Speaking style", "Names and how to say them"} <= labels
    assert "Pinned facts" in labels


def test_the_report_carries_counts_and_never_text() -> None:
    size = prompt_size.measure(_cfg(SCRIPT + ("\nmore " * 2_000)), 8_000)
    report = "\n".join(prompt_size.lines(size))
    assert "OVER by" in report and f"{size.total:,}" in report
    for leaked in (SECRET, "Raghava Organics", "Too costly", TRUTHFUL_ANSWER_MARKER):
        assert leaked not in report
    assert CONFIDENTIALITY_RULE.splitlines()[1] not in report


@pytest.mark.parametrize("engine", ["bolna", "pipecat"])
def test_our_call_rules_are_added_to_the_per_turn_figure(engine: str) -> None:
    """Bolna and our own loop read our call rules beside the prompt on every turn
    (`engine/own_stack.with_call_frame`), whatever the config says: the per-turn figure
    counts them for any config measured on such an engine, and the report names them by
    count, never by text."""
    cfg = _cfg(SCRIPT)
    size = prompt_size.measure_config(cfg, FakeEngine(name=engine))
    assert size.limit is None and size.fits
    assert size.call_rules == len(call_instructions(cfg))
    assert size.per_turn == size.total + size.call_rules
    report = prompt_size.lines(size)
    assert "plus our call rules" in "\n".join(report)
    assert report[-1].endswith(f" {size.per_turn:>6,}")
    assert CALL_INSTRUCTIONS not in "\n".join(report)
    # Nothing of ours is counted where the engine does not run our call rules.
    assert prompt_size.measure_config(cfg, FakeEngine()).call_rules == 0


# --- the refusal ----------------------------------------------------------------------


def test_the_refusal_is_the_owner_sentence_with_the_longest_parts() -> None:
    cfg = _cfg(SCRIPT + "\n\n[EXAMPLE CALL] style\n" + ("You: hello there\n" * 1_300))
    problem = PromptTooLongError(prompt_size.measure(cfg, 20_000))
    over = len(compose_engine_prompt(cfg)) - 20_000
    assert problem.code == PROMPT_TOO_LONG
    assert problem.detail == (
        f"Your script is {over:,} characters too long for the calling system; "
        "shorten it to put it live."
    )
    assert "example call" in (problem.remediation or "")
    assert SECRET not in f"{problem.detail} {problem.remediation}"
    recorded = live_apply.failure_detail(problem)
    assert recorded["over_chars"] == over and recorded["limit_chars"] == 20_000
    assert recorded["longest"][0]["label"] == "Example call"
    assert SECRET not in json.dumps(recorded)


def test_a_refused_update_reads_as_a_sentence_for_each_code() -> None:
    too_long = live_apply.held_back_from(
        {
            "code": PROMPT_TOO_LONG,
            "over_chars": 412,
            "longest": [{"label": "Objections", "chars": 900}],
        },
        None,
    )
    assert too_long.message == (
        "Your script is 412 characters too long for the calling system; shorten it to put it live."
    )
    assert too_long.longest == (("Objections", 900),)
    agreements = live_apply.held_back_from({"code": "agreements_not_accepted"}, None)
    assert "agreements" in agreements.message and "account owner accepts" in agreements.message
    other = live_apply.held_back_from({"code": "engine_rejected"}, None)
    assert other.message == live_apply.HELD_BACK_GENERIC


# --- the meter, the save and "Put it live", against the database -------------------------


def _long_script(words: int) -> CallScript:
    return CallScript(
        opening_line="Namaskaram, Raghava Organics nunchi.",
        steps=[ScriptStep(instruction="Ask what they need.")],
        end_call_extra_rules=["word " * words],
    )


async def test_the_meter_counts_what_a_publish_sends() -> None:
    tenant_id, agent_id = await _agent_with_script("Greet, then help.")
    with selected(bolna_fake()):
        async with tenant_session(tenant_id) as session:
            preview = await script_builder.compiled_preview(session, agent_id, _long_script(10))
    assert preview.size.fits and preview.instructions_limit is None
    # Everything the calling system receives, not only the client's text.
    assert preview.size.total == preview.instructions_chars > 3_000


# --- a refused live update is shown on the agent ---------------------------------------


async def test_a_recorded_refusal_is_held_back_until_the_agent_goes_live_again() -> None:
    tenant_id, agent_id = await _agent_with_script("Greet, then help.")
    failure = {
        "tenant_id": str(tenant_id),
        "agent_id": str(agent_id),
        "code": PROMPT_TOO_LONG,
        "at": "2026-10-11T10:00:00+00:00",
        "total_chars": 8_412,
        "limit_chars": 8_000,
        "over_chars": 412,
        "longest": [{"label": "Pinned facts", "chars": 1_400}],
    }
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO live_apply_runs (id, scope, reasons, status, finished_at, "
                "failed, failures) VALUES (:id, 'platform', '[\"platform_prompt:x\"]', "
                "'done', now(), 1, CAST(:f AS jsonb))"
            ),
            {"id": uuid.uuid4(), "f": json.dumps([failure])},
        )
    from datetime import UTC, datetime

    async with untenanted_session() as session:
        held = await live_apply.held_back(session, agent_id=agent_id, since=None)
        later = await live_apply.held_back(
            session, agent_id=agent_id, since=datetime(2026, 10, 11, 11, tzinfo=UTC)
        )
        other = await live_apply.held_back(session, agent_id=uuid.uuid4(), since=None)
    assert held is not None and held.over_chars == 412
    assert held.message.startswith("Your script is 412 characters too long")
    assert held.longest == (("Pinned facts", 1_400),)
    assert later is None and other is None


# --- the diagnosis tool --------------------------------------------------------------


async def test_the_tool_prints_counts_for_one_agent_and_never_text(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from scripts import prompt_size as tool

    tenant_id, agent_id = await _agent_with_script(f"[GOAL]\n{SECRET}\n" + "word " * 4_200)
    with selected(bolna_fake()):
        code = await tool.one(agent_id)
    out = capsys.readouterr().out
    assert code == 0
    assert "this engine has no limit" in out and "Your script" in out and "Goal" in out
    assert SECRET not in out and TRUTHFUL_ANSWER_MARKER not in out and "word word" not in out
    del tenant_id


async def test_the_tool_lists_live_agents_one_line_each(capsys: pytest.CaptureFixture[str]) -> None:
    from scripts import prompt_size as tool

    tenant_id, agent_id = await _agent_with_script(f"{SECRET} " + "Greet, then help.")
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET status = 'live' WHERE id = :a"), {"a": agent_id}
        )
    with selected(bolna_fake()):
        code = await tool.all_live()
    out = capsys.readouterr().out
    line = next(x for x in out.splitlines() if x.startswith(str(agent_id)))
    total, limit, headroom = line.split()[1:4]
    assert int(total) > 0 and (limit, headroom) == ("-", "-")
    assert SECRET not in out
    assert code in (0, 1, 2)
