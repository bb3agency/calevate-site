"""The shared generation layer (D-1074): every task's settings are stated, each vendor gets
its own spelling of thinking, and the offline harness scores every recorded case.

No real model: the harness's transport answers only from `tests/fixtures/ai_task_cases`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from apps.workers import background_leg, chat, generation
from apps.workers.generation import TASKS, GenerationRecord
from scripts import eval_ai_tasks

ROOT = Path(__file__).resolve().parent.parent
_TASK_NAME_RE = re.compile(r"""\btask(?:: str)?\s*=\s*"([a-z0-9_]+)\"""")
#: `gemini_native.embed(task=...)` names an embedding task, not a generation one.
_EMBEDDING_TASKS = frozenset({"document", "query"})


def _named_tasks() -> set[str]:
    names: set[str] = set()
    for folder in ("apps", "scripts"):
        for path in (ROOT / folder).rglob("*.py"):
            if path.name.endswith("_test.py"):
                continue
            names |= set(_TASK_NAME_RE.findall(path.read_text(encoding="utf-8")))
    return names - _EMBEDDING_TASKS


@pytest.mark.parametrize("case", eval_ai_tasks.load_cases(), ids=lambda c: c["id"])
async def test_every_recorded_case_passes(case: dict[str, Any]) -> None:
    """FAILS IF: the ladder stops asking a leg for its strict schema, sends the wrong thinking
    or temperature, repairs a malformed answer more or less than once, or the standby loses
    its schema or its thinking-off."""
    result = await eval_ai_tasks.run_case(case)
    assert result.passed, result.failures


def test_every_task_a_call_site_names_has_stated_settings_and_none_is_unused() -> None:
    """FAILS IF: a call site names a task with no settings (it would raise at run time), or
    the registry keeps settings for a task nothing asks for."""
    named = _named_tasks()
    assert named - set(TASKS) == set()
    assert set(TASKS) - named == set()


def test_every_task_states_a_reason_and_a_temperature_in_range() -> None:
    for name, settings in TASKS.items():
        assert settings.reason.strip(), name
        assert 0.0 <= settings.temperature <= 1.0, name


def test_an_unknown_task_raises_rather_than_running_on_a_default() -> None:
    with pytest.raises(KeyError, match=r"not in workers/generation\.TASKS"):
        generation.task_settings("no_such_task")


def _leg(dialect: chat.ChatDialect, model: str) -> chat.ChatLeg:
    return chat.ChatLeg(
        url="https://provider.test/v1", api_key="k", wire_model=model, dialect=dialect
    )


@pytest.mark.parametrize(
    ("dialect", "model", "effort", "wire"),
    [
        ("google", "gemini-3.1-flash-lite", "off", "minimal"),
        ("google", "gemini-3.1-flash-lite", "low", "low"),
        ("google", "gemini-2.5-flash-lite", "off", "none"),
        ("google", "gemini-2.5-flash-lite", "minimal", "low"),
        ("google", "gemini-2.5-pro", "off", "low"),
        ("sarvam", "sarvam-105b", "off", None),
        ("sarvam", "sarvam-105b", "minimal", "low"),
        ("sarvam", "sarvam-105b", "medium", "medium"),
    ],
)
def test_thinking_is_spelled_the_way_each_vendor_reads_it(
    dialect: chat.ChatDialect, model: str, effort: chat.ReasoningEffort, wire: object
) -> None:
    body = chat._request_body(
        _leg(dialect, model),
        [],
        temperature=None,
        response_format=None,
        tools=None,
        tool_choice=None,
        stream=False,
        reasoning_effort=effort,
    )
    assert body["reasoning_effort"] == wire


def test_azure_is_never_sent_a_thinking_level() -> None:
    """FAILS IF: a GPT-4-class Azure deployment is sent `reasoning_effort`, a key for
    reasoning models only."""
    body = chat._request_body(
        _leg("openai", "prod-gpt-4o-mini"),
        [],
        temperature=0.2,
        response_format=None,
        tools=None,
        tool_choice=None,
        stream=False,
        reasoning_effort="low",
    )
    assert "reasoning_effort" not in body


async def test_a_background_job_on_gemini_3_sends_no_temperature_and_its_thinking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FAILS IF: a background job lowers Gemini 3's temperature, which Google warns can loop,
    or leaves its thinking to the vendor default."""
    sent: list[dict[str, Any]] = []

    async def _complete(leg: chat.ChatLeg, messages: Sequence[Any], **kw: Any) -> Any:
        sent.append(kw)
        return chat.ChatOutcome(content="gloss", finish_reason="stop")

    monkeypatch.setattr(chat, "complete", _complete)
    leg = background_leg.BackgroundLeg(
        _leg("google", "gemini-3.1-flash-lite"), "gemini-3.1-flash-lite"
    )
    await leg.complete(
        [{"role": "system", "content": "Gloss it."}], task="kb_gloss", timeout_s=5, max_tokens=50
    )
    assert sent[0]["temperature"] is None
    assert sent[0]["reasoning_effort"] == "minimal"
    assert sent[0]["max_tokens"] == 50


async def test_a_background_job_on_azure_keeps_its_stated_temperature(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[dict[str, Any]] = []

    async def _complete(leg: chat.ChatLeg, messages: Sequence[Any], **kw: Any) -> Any:
        sent.append(kw)
        return chat.ChatOutcome(content="{}", finish_reason="stop")

    monkeypatch.setattr(chat, "complete", _complete)
    leg = background_leg.BackgroundLeg(_leg("openai", "prod-gpt-4o-mini"), "gpt-4o-mini")
    await leg.complete(
        [{"role": "system", "content": "Sum up."}],
        task="weekly_summary",
        timeout_s=5,
        max_tokens=50,
    )
    assert sent[0]["temperature"] == TASKS["weekly_summary"].temperature


def test_the_generation_record_names_settings_and_never_text() -> None:
    record = GenerationRecord(
        task="lead_fields_draft",
        prompt=generation.prompt_fingerprint("List the details."),
        provider="google",
        model="gemini-3.1-flash-lite",
        thinking="minimal",
        temperature="default",
        output_format="json_schema",
        repairs=1,
    )
    assert record.meta() == {
        "task": "lead_fields_draft",
        "prompt_id": generation.prompt_fingerprint("List the details."),
        "thinking": "minimal",
        "temperature": "default",
        "output_format": "json_schema",
        "repairs": "1",
    }
    assert generation.prompt_fingerprint("List the details.") != generation.prompt_fingerprint(
        "List the details!"
    )


def test_thinking_above_minimal_gets_headroom_only_on_gemini() -> None:
    judge = TASKS["agent_test_judge"]
    headroom = generation.THINKING_HEADROOM_TOKENS
    assert generation.ceiling(judge, 1_000, gemini=True) == 1_000 + headroom
    assert generation.ceiling(judge, 1_000, gemini=False) == 1_000
    assert generation.ceiling(TASKS["business_type"], 1_000, gemini=True) == 1_000
