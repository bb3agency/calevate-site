"""A request said as "not X, Y" asks for Y (founder's test call, 29 Nov 2026, 15:00).

The caller told the agent "not this slow, a bit faster" during an app walkthrough, and the
post-call extraction filed the lead's free-text notes field as "The caller asked for a
slower pace". The only word for pace in the caller's sentence sat inside the negation, and
the extraction prompt said what a denial of a question means but nothing about a request
phrased as a negation followed by what the caller does want.

These tests hold the instruction as an artefact, the way `tests/extraction_prompt_test.py`
holds the others, and pin the golden-transcript case the regression harness scores the
same shape with (`scripts/eval.py`; a model filing the turned-down value is a
`capture_wrong`, which no baseline can waive).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from calevate_shared.extraction import (
    ExtractionSchemaSpec,
    MomentsBrief,
    build_extraction_prompt,
)
from calevate_shared.lead_fields import with_core

FIXTURES = Path(__file__).parent / "fixtures" / "golden_transcripts.json"
CASE_ID = "re_not_that_far_wants_the_other_side"

TRANSCRIPT = (
    "agent: Let me show you how to add an expense.\n"
    "caller: Not this slow, a bit faster please.\n"
    "agent: Sure, I will go faster."
)


def _prompts() -> list[str]:
    """Every shape the pipeline and the harness send: the harness's bare prompt, and the
    pipeline's outbound prompt with key moments and a campaign goal."""
    spec = ExtractionSchemaSpec(fields=with_core([]))
    return [
        build_extraction_prompt(spec, TRANSCRIPT),
        build_extraction_prompt(
            spec,
            TRANSCRIPT,
            moments=MomentsBrief(),
            languages=("te-IN",),
            goal="Get the app set up",
            direction="outbound",
        ),
    ]


def test_a_negated_request_is_recorded_as_what_the_caller_wants() -> None:
    for prompt in _prompts():
        rules = prompt.split("Transcript:\n", 1)[0]
        denial = rules.split("A DENIAL IS NOT A CONFIRMATION.", 1)[1].split("ABSENT MEANS NULL.")[0]
        assert "asks for the second thing" in denial
        assert "in every field, the summary and every reason" in denial
        assert "never the word they turned down" in denial
        assert '"slow" inside "not this slow" means they want it faster, not slower' in denial


def test_a_request_whose_direction_is_unclear_is_left_out() -> None:
    for prompt in _prompts():
        rules = prompt.split("Transcript:\n", 1)[0]
        assert "When you cannot tell which way the caller wanted something to change" in rules
        assert "rather than choose a direction for it" in rules


def _case() -> dict[str, Any]:
    payload = json.loads(FIXTURES.read_text(encoding="utf-8"))
    return next(c for c in payload["cases"] if c["id"] == CASE_ID)


def test_the_golden_case_scores_the_wanted_value_not_the_turned_down_one() -> None:
    case = _case()
    wanted = case["expect"]["preferred_location"]
    caller = [t for t in case["transcript"] if t.startswith("caller:")]
    negated = next(t for t in caller if wanted in t)
    # The turned-down place and the wanted one are in the same caller sentence, the
    # turned-down one first, so a model that reads the first place named files it wrong.
    turned_down = negated.split(":", 1)[1].split()[0]
    assert turned_down != wanted
    assert negated.index(turned_down) < negated.index(wanted)
    assert "preferred_location" not in case["expect_absent"]
