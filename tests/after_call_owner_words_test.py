"""What our code writes about a call and a lead for its owner reads in the owner's words.

The 1 Dec 2026 call page: the summary ended "The call stopped before \"Dashboard\"." on a
call that stopped at step 2 of 7 (Dashboard was the seventh), and the key moments read "Why
not using yet captured", "Details", "Suggested" and "Caller deferred installation steps to
later" (a model tag shown as written). Every case in `fixtures/after_call_owner_words.json`
runs through the code that writes or reads those sentences, and each sentence is held to
`_owner_clean`: no internal word, no field key, no id, no quoted step name.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from apps.api.crm.review_words import field_said, summary_where, with_where_sentence
from apps.api.crm.service import _moments_out, _project_event
from apps.api.crm.step_progress import StepProgress, StepReading, side_steps, with_sides
from apps.workers import step_truth
from apps.workers.step_progress import step_names
from calevate_shared.extraction import MOMENT_KINDS
from tests.post_call_truth_w3_test import _script

CASES = json.loads(
    (Path(__file__).parent / "fixtures" / "after_call_owner_words.json").read_text(encoding="utf-8")
)

#: Words that are ours, not the owner's: the pipeline's and the screen's internal names.
_INTERNAL = re.compile(
    r"\b(?:captured|suggested|extraction|goal_reached|not_reached|field_captured|hot|"
    r"derived|model|payload|null|none)\b",
    re.I,
)
_KEY = re.compile(r"\b[a-z]+_[a-z_]+\b")
_ID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)


def _owner_clean(text: str) -> None:
    assert not _INTERNAL.search(text), text
    assert not _KEY.search(text), text
    assert not _ID.search(text), text
    assert '"' not in text, f"a quoted name reads as words the caller said: {text}"


def _progress(case: dict[str, Any]) -> tuple[Any, StepProgress]:
    script = _script(case["steps"])
    names = step_names(script)
    states = {int(k): v for k, v in case["reading"].items()}
    progress = StepProgress(
        steps=tuple(
            StepReading(n, names[n], states.get(n, "unclear"), turn_idx=n * 2)  # type: ignore[arg-type]
            for n in names
        )
    )
    return script, with_sides(progress, side_steps(script))


@pytest.mark.parametrize("case", CASES["where_cases"], ids=lambda c: c["id"])
def test_the_summary_names_where_the_call_stopped(case: dict[str, Any]) -> None:
    """FAILS IF: the sentence names a later step than the one the call stopped at, or names
    a step without its number."""
    script, progress = _progress(case)
    facts = step_truth.facts_of(script, progress, [])
    sentence = step_truth.where_it_got_to(facts)
    assert sentence == case["expect"]
    _owner_clean(sentence)
    summary = step_truth.with_where_it_got_to("The caller spoke with the agent.", facts)
    assert summary == f"The caller spoke with the agent. {case['expect']}"
    # Composing again, or over a summary an earlier release wrote, says it once.
    assert step_truth.with_where_it_got_to(summary, facts) == summary
    rewritten = step_truth.with_where_it_got_to(case["old_summary"], facts)
    assert rewritten.endswith(case["expect"]) and '"' not in rewritten, rewritten


@pytest.mark.parametrize("case", CASES["where_cases"], ids=lambda c: c["id"])
def test_a_summary_stored_by_an_earlier_release_reads_right(case: dict[str, Any]) -> None:
    """FAILS IF: the call page still shows the quoted-step sentence a stored summary carries."""
    _, progress = _progress(case)
    shown = summary_where(case["old_summary"], progress)
    assert shown is not None and shown.endswith(case["expect"]), shown
    _owner_clean(shown)
    # With no reading (the call list), the old sentence goes and the prose stays.
    bare = summary_where(case["old_summary"], None)
    assert bare is not None and '"' not in bare and bare
    # A summary this release wrote is shown as stored.
    current = with_where_sentence("The caller spoke.", case["expect"])
    assert summary_where(current, progress) == current


@pytest.mark.parametrize("case", CASES["field_labels"], ids=lambda c: c["label"].strip() or "blank")
def test_a_detail_moment_is_a_sentence_about_the_caller(case: dict[str, Any]) -> None:
    said = field_said(case["label"], case["type"])
    assert said == case["expect"]
    _owner_clean(said)


@pytest.mark.parametrize("case", CASES["stored_moments"], ids=lambda c: c["id"])
def test_a_stored_moment_reads_in_the_owners_words(case: dict[str, Any]) -> None:
    """FAILS IF: a key moment shows "<label> captured" or the model's own phrasing."""
    for raw in (False, True):
        out = _moments_out([case["moment"]], raw=raw, labels=case["labels"], types=case["types"])
        assert [m.label for m in out] == [case["expect"]]
        _owner_clean(out[0].label)


def test_every_moment_kind_has_an_owner_sentence() -> None:
    for _, label in MOMENT_KINDS.values():
        _owner_clean(label)
        assert not label.lower().startswith(("caller ", "the caller")), label


def test_a_goal_verdict_names_the_step_by_its_number() -> None:
    case = CASES["where_cases"][0]
    script, progress = _progress(case)
    progress = StepProgress(steps=progress.steps, goal_step=7)
    facts = step_truth.facts_of(script, progress, [])
    from calevate_shared.extraction import ExtractionOutput, ExtractionSchemaSpec

    out, _ = step_truth.settle(
        ExtractionOutput(data={}, goal_reached="yes", valid=True, errors={}),
        facts,
        ExtractionSchemaSpec(fields=[]),
        goal=None,
        outcomes=(),
    )
    assert out.goal_reason == "The call did not get as far as step 7 of 7, Dashboard."
    _owner_clean(out.goal_reason)


def test_a_stage_the_after_call_rules_took_back_says_why() -> None:
    """FAILS IF: the lead's history says only "Moved to Interested" when a call's verdict
    took the stage back, or links nothing to hear."""
    call_id = "01a234b5-c793-7192-bee3-ffcecb2fdc9f"
    title, detail, linked = _project_event(
        "status_change",
        {
            "status": "warm",
            "by": "after_call_rules",
            "reason": "goal_not_reached",
            "call_id": call_id,
        },
        {},
    )
    assert title.startswith("Moved to ")
    assert detail == "The latest call did not reach the goal."
    assert str(linked) == call_id
    _owner_clean(f"{title} {detail}")
    title, detail, linked = _project_event("status_change", {"status": "warm"}, {})
    assert detail is None and linked is None
