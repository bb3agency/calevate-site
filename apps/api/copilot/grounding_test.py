"""Pip's number check over its golden set (`tests/fixtures/copilot_number_grounding.json`).

Offline and deterministic: no model is called. A case the check gets wrong in production
is added to the fixture with the expected result, so the set only grows."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from apps.api.copilot import grounding

_FIXTURE = Path(__file__).resolve().parents[3] / "tests/fixtures/copilot_number_grounding.json"
_CASES: list[dict[str, Any]] = json.loads(_FIXTURE.read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize("case", _CASES, ids=[case["id"] for case in _CASES])
def test_the_golden_set(case: dict[str, Any]) -> None:
    keys = grounding.grounding_keys(case["corpus"])
    assert list(grounding.ungrounded_numbers(case["answer"], keys)) == case["expect_missing"]


def test_the_golden_set_covers_both_directions() -> None:
    """A set of only passing answers would pass a check that never fires, and the reverse."""
    flagged = [case for case in _CASES if case["expect_missing"]]
    assert len(flagged) >= 6
    assert len(_CASES) - len(flagged) >= 10


def test_the_platform_rules_are_not_evidence_but_every_tool_result_and_argument_is() -> None:
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "Use at most 31 lookups."},
        {"role": "user", "content": [{"type": "text", "text": "and 77?"}, {"type": "image_url"}]},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "c", "function": {"name": "reports_find", "arguments": '{"days": 45}'}}
            ],
        },
        {"role": "tool", "tool_call_id": "c", "content": "Last 45 days: 61 calls."},
    ]
    keys = grounding.grounding_keys(grounding.corpus_of(messages, run_starts_at=2))
    assert {"45", "61", "77"} <= keys
    assert "31" not in keys


def test_this_runs_own_prose_is_not_evidence_but_earlier_answers_are() -> None:
    messages = [
        {"role": "system", "content": "rules"},
        {"role": "assistant", "content": "Earlier you had 52 leads."},
        {"role": "user", "content": "And now?"},
        {"role": "assistant", "content": "You have 64 leads."},
        {"role": "user", "content": grounding.number_check_note(["64"])},
        {"role": "tool", "tool_call_id": "c", "content": "71 leads."},
    ]
    keys = grounding.grounding_keys(grounding.corpus_of(messages, run_starts_at=3))
    assert {"52", "71"} <= keys
    assert "64" not in keys


def test_the_note_names_the_figures_and_asks_for_them_as_returned() -> None:
    note = grounding.number_check_note(["14", "27"])
    assert "14, 27" in note
    assert "exactly as a lookup returned it" in note
    assert "say you do not know" in note
