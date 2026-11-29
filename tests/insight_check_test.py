"""The deterministic check on AI-written insights (`workers/insight_check`), pinned by the
golden cases in `tests/fixtures/insight_cases/weekly_summary.json`.

1. Each case's paragraph draws exactly the problem kinds the case expects: a faithful one
   none, an invented, recomputed, re-rounded or spelled number, a rate without its base, a
   missing required fact and a provider's name each theirs.
2. The paragraph our code composes when the model's still fails passes the same check on
   every case's figures.
3. What the model is given holds every figure as the string it must appear as: whole
   percentages rounded half up from the counts, a rate below its sample left out with its
   base, no date.

No model is called.
"""

from __future__ import annotations

import json
from dataclasses import fields
from pathlib import Path
from typing import Any

import pytest
from apps.api.campaigns import weekly_summary as ws
from apps.workers import insight_check

CASES_FILE = Path(__file__).parent / "fixtures" / "insight_cases" / "weekly_summary.json"
_DATA = json.loads(CASES_FILE.read_text(encoding="utf-8"))
CASES: list[dict[str, Any]] = _DATA["cases"]


def _figures(case: dict[str, Any]) -> ws.WeekFigures:
    merged = {**_DATA["base"], **case.get("figures", {})}
    return ws.WeekFigures(**{f.name: merged[f.name] for f in fields(ws.WeekFigures)})


def _kinds(found: list[str]) -> list[str]:
    kinds = []
    for problem in found:
        if problem.startswith("These numbers are not in the facts"):
            kinds.append("unsourced")
        elif "written as words" in problem:
            kinds.append("spelled")
        elif problem.startswith("Say "):
            kinds.append(f"missing:{problem.split()[1]}")
        elif problem.startswith("When you give "):
            kinds.append(f"unpaired:{problem.split()[3].rstrip(',')}")
        elif "technology company" in problem:
            kinds.append("provider")
        else:
            kinds.append(problem)
    return sorted(kinds)


def _check(text: str, figures: ws.WeekFigures) -> list[str]:
    return insight_check.problems(
        text,
        ws.insight_facts(figures),
        required=ws.REQUIRED_FACTS,
        pairs=ws.PAIRED_FACTS,
    )


def test_the_case_set_covers_every_problem_kind() -> None:
    """FAILS IF: the golden set loses a kind of mistake it exists to catch, or its faithful
    controls."""
    seen = {kind.split(":")[0] for case in CASES for kind in case["expect"]}
    assert seen == {"unsourced", "spelled", "missing", "unpaired", "provider"}
    assert sum(1 for case in CASES if not case["expect"]) >= 4
    assert len({case["id"] for case in CASES}) == len(CASES)


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_each_golden_paragraph_draws_the_problems_it_expects(case: dict[str, Any]) -> None:
    """FAILS IF: a number the facts lack, a spelled number, a rate without its base, a
    missing required fact or a provider's name passes, or a faithful paragraph is refused."""
    assert _kinds(_check(case["paragraph"], _figures(case))) == sorted(case["expect"])


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_the_composed_paragraph_passes_its_own_check(case: dict[str, Any]) -> None:
    """FAILS IF: the fallback our code writes would itself be refused, so a week whose model
    answer failed would store a paragraph that breaks the rules."""
    figures = _figures(case)
    composed = ws.composed_summary(figures)
    assert _check(composed, figures) == [], composed
    assert len(composed) <= 1200


def test_the_facts_are_display_strings_with_their_bases() -> None:
    """FAILS IF: the model is handed a raw rate to turn into a percentage itself, a rate
    without the count it is out of, or a date whose digits would let a stray figure pass."""
    facts = ws.insight_facts(_figures({}))
    assert facts["answer_rate"] == "43%" and facts["outgoing_placed"] == "120"
    assert facts["best_goal_rate"] == "23%" and facts["best_answered"] == "40"
    assert all(isinstance(v, str) for v in facts.values())
    assert "0.4333" not in json.dumps(facts) and "week_start" not in facts
    assert "2026" not in ws.prompt_facts(_figures({}))


def test_a_rate_below_its_sample_is_left_out_with_its_base() -> None:
    quiet = _figures(
        {"figures": {"answer_rate": None, "answer_rate_pct": None, "best_goal_rate_pct": None}}
    )
    facts = ws.insight_facts(quiet)
    assert "answer_rate" not in facts and "outgoing_placed" not in facts
    assert "best_goal_rate" not in facts and "best_answered" not in facts
    assert facts["best_name"] == "Winter follow-up"


@pytest.mark.parametrize(
    ("part", "whole", "pct"),
    [(52, 120, 43), (87, 200, 44), (1, 8, 13), (9, 40, 23), (0, 25, 0), (25, 25, 100)],
)
def test_percentages_round_half_up_from_the_counts(part: int, whole: int, pct: int) -> None:
    """FAILS IF: a half rounds down (Python's `round` rounds 43.5 to 44 but 12.5 to 12), so
    the card and the paragraph could say different numbers for one week."""
    assert ws.whole_percent(part, whole) == pct


def test_a_figure_inside_a_bigger_number_is_not_said() -> None:
    facts = {"calls": "10"}
    assert insight_check.missing("Your agents had 100 calls.", facts, ["calls"]) == ["calls"]
    assert insight_check.missing("Your agents had 10 calls.", facts, ["calls"]) == []
    assert insight_check.missing("They had 10.", facts, ["calls"]) == []
