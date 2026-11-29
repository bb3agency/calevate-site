"""Offline golden set for the AI drafts and suggestions an owner accepts with one tap.

Each case in `tests/fixtures/draft_suggestion_cases/` holds what the model reads, a recorded
model answer (a hand-written stand-in until a live run is imported) and what must be offered
of it. The real cleaners run over the answer: `lead_fields_draft.draft_fields`,
`business_outcomes_draft.draft_outcomes`, `field_suggestions.suggestions_from_model` and
`teach_questions.parse_draft`. No model is called.

Two kinds of assertion, both deterministic (an LLM judge would add position and verbosity
bias to a gate that has a right answer, OpenAI's evaluation guide and Zheng et al. 2023):

* **the case's own expectation**: exactly what is kept, so a cleaner that starts keeping a
  repeat or dropping a good detail fails here;
* **the properties every offered item must have, in every case**: no personal data, a short
  label that names something, no repeat of another item or of what every call records, a
  valid type and distinct choices, nothing that judges the call, and for a new detail
  evidence found in what it cites. A new case is checked against all of them for free.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from apps.api.agents.draft_checks import (
    MAX_LABEL_WORDS,
    asks_sensitive,
    carries_personal_data,
    figures,
    is_filler,
    normalise,
)
from apps.api.teach import questions
from apps.workers import business_outcomes_draft, field_suggestions, lead_fields_draft
from apps.workers import teach_questions as teach_draft
from apps.workers.business_outcomes_draft import _SYSTEM_MEANING
from apps.workers.script_assist import UnusableAnswerError
from calevate_shared.business_outcomes import LEAD_MOVES, RESERVED_KEYS
from calevate_shared.extraction import ExtractionField, call_level_detail
from calevate_shared.lead_fields import CORE_LEAD_FIELDS, core_meaning

CASES_DIR = Path(__file__).parent / "fixtures" / "draft_suggestion_cases"
CASES = sorted(CASES_DIR.glob("*.json"))
_FIELD_TYPES = {"text", "number", "bool", "enum", "date"}


def _case(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _of_kind(kind: str) -> list[Path]:
    return [path for path in CASES if _case(path)["kind"] == kind]


def test_the_golden_set_covers_every_draft_kind() -> None:
    kinds = {_case(path)["kind"] for path in CASES}
    assert kinds == {"lead_fields", "outcomes", "field_suggestions", "teach_answers"}
    for path in CASES:
        case = _case(path)
        assert case["id"] == path.stem
        assert case["source"] in {"stand-in", "live"}


def _assert_a_good_label(label: str) -> None:
    assert label and not is_filler(label), label
    assert len(label.split()) <= MAX_LABEL_WORDS, label
    assert not carries_personal_data(label), label
    assert not asks_sensitive(label), label


def _assert_good_fields(fields: list[ExtractionField]) -> None:
    core = {normalise(f.label) for f in CORE_LEAD_FIELDS}
    labels = [normalise(f.label) for f in fields]
    assert len(labels) == len(set(labels)), "two offered details share a label"
    for field in fields:
        _assert_a_good_label(field.label)
        assert normalise(field.label) not in core and core_meaning(field.label) is None
        assert not call_level_detail(field.key, field.label), field.label
        assert field.type in _FIELD_TYPES
        assert not carries_personal_data(field.reason, *(field.enum_values or []))
        if field.type == "enum":
            choices = field.enum_values or []
            assert len(choices) >= 2
            assert len({normalise(c) for c in choices}) == len(choices), "a repeated choice"
        else:
            assert field.enum_values is None


@pytest.mark.parametrize("path", _of_kind("lead_fields"), ids=lambda p: p.stem)
def test_a_lead_fields_draft_keeps_exactly_what_the_case_expects(path: Path) -> None:
    case = _case(path)
    kept, problems = lead_fields_draft.draft_fields(case["answer"])
    _assert_good_fields(kept)
    expect = case["expect"]
    assert [f.label for f in kept] == expect["kept"]
    assert len(problems) == len(expect["dropped"]), problems
    by_label = {f.label: f for f in kept}
    for label, choices in expect.get("choices", {}).items():
        assert by_label[label].enum_values == choices
    for label, kind in expect.get("types", {}).items():
        assert by_label[label].type == kind
    # What goes back to the model names positions and rules, never a drafted word.
    for label in expect["dropped"]:
        assert all(label not in problem for problem in problems)


@pytest.mark.parametrize("path", _of_kind("outcomes"), ids=lambda p: p.stem)
def test_an_outcomes_draft_keeps_exactly_what_the_case_expects(path: Path) -> None:
    case = _case(path)
    kept, problems = business_outcomes_draft.draft_outcomes(case["answer"])
    assert [o.label for o in kept] == case["expect"]["kept"]
    assert len(problems) == len(case["expect"]["dropped"]), problems
    labels = [normalise(o.label) for o in kept]
    assert len(labels) == len(set(labels))
    for outcome in kept:
        _assert_a_good_label(outcome.label)
        assert outcome.lead_status in LEAD_MOVES
        assert outcome.key not in RESERVED_KEYS
        assert not _SYSTEM_MEANING.search(outcome.label), outcome.label
        assert not carries_personal_data(outcome.meaning, outcome.counts_when, outcome.not_when)


def _inputs(raw: dict[str, Any]) -> field_suggestions.Inputs:
    return field_suggestions.Inputs(
        context=raw["context"],
        purpose=raw["purpose"],
        script=raw["script"],
        fields=[ExtractionField.model_validate(f) for f in raw["fields"]],
        unlisted={k: [(said, n) for said, n in rows] for k, rows in raw["unlisted"].items()},
        captured=raw["captured"],
    )


@pytest.mark.parametrize("path", _of_kind("field_suggestions"), ids=lambda p: p.stem)
def test_lead_detail_suggestions_keep_exactly_what_the_case_expects(path: Path) -> None:
    case = _case(path)
    inputs = _inputs(case["inputs"])
    offered = field_suggestions.suggestions_from_model(case["answer"], inputs)
    assert [{"kind": s.kind, "label": s.field_label, "values": s.values} for s in offered] == case[
        "expect"
    ]["kept"]
    have = {f.key: {normalise(v) for v in f.enum_values or []} for f in inputs.fields}
    new_fields = [s.field for s in offered if s.field is not None]
    _assert_good_fields(new_fields)
    for suggestion in offered:
        assert not carries_personal_data(suggestion.reason, *suggestion.values)
        if suggestion.kind == "add_choices":
            # Never a choice the detail already has, in any spelling.
            assert not {normalise(v) for v in suggestion.values} & have[suggestion.field_key]
            assert suggestion.callers or all(
                field_suggestions.mentioned(v, inputs.context) for v in suggestion.values
            )
        if suggestion.field is not None:
            assert normalise(suggestion.field.label) not in {
                normalise(f.label) for f in inputs.fields
            }


@pytest.mark.parametrize("path", _of_kind("teach_answers"), ids=lambda p: p.stem)
def test_question_answers_keep_only_what_their_source_says(path: Path) -> None:
    case = _case(path)
    sources = [questions.Source(s["kind"], s["label"], s["text"]) for s in case["sources"]]
    for row in case["answers"]:
        if row["verdict"] == "refused":
            with pytest.raises(UnusableAnswerError):
                teach_draft.parse_draft(row["answer"], sources)
            continue
        drafted = teach_draft.parse_draft(row["answer"], sources)
        if row["verdict"] == "none":
            assert drafted.answer is None
            continue
        assert drafted.answer is not None and drafted.source is not None
        assert figures(drafted.answer) <= figures(drafted.source.text)


# --- the repair: bounded, rule-only, and what stood is kept after it --------------------


def test_a_draft_with_too_few_good_details_is_sent_back_once_naming_rules_only() -> None:
    """Fewer than three standing with some dropped: the model is told which, by position and
    rule, and `ask_json` repairs once; after that the salvage keeps what stood."""
    raw = _case(CASES_DIR / "lead_fields_salon.json")["answer"]
    raw = {"fields": [raw["fields"][0], raw["fields"][4], raw["fields"][10]]}
    with pytest.raises(UnusableAnswerError) as refused:
        lead_fields_draft._drafted_fields(raw)
    assert "fields[1]" in refused.value.problems and "fields[2]" in refused.value.problems
    assert "9876543210" not in refused.value.problems
    salvaged = lead_fields_draft._salvaged(raw)
    assert salvaged is not None and [f.label for f in salvaged] == ["Service wanted"]


def test_one_clean_detail_is_an_answer_not_a_repair() -> None:
    """Nothing was wrong with it, so nothing is sent back."""
    raw = {"fields": [{"label": "Crop", "type": "text", "reason": "x", "required": False}]}
    drafted = lead_fields_draft._drafted_fields(raw)
    assert drafted is not None and [f.label for f in drafted] == ["Crop"]


def test_an_outcomes_draft_short_of_three_is_sent_back_once() -> None:
    raw = _case(CASES_DIR / "outcomes_restaurant.json")["answer"]
    raw = {"outcomes": [raw["outcomes"][0], raw["outcomes"][4], raw["outcomes"][5]]}
    with pytest.raises(UnusableAnswerError) as refused:
        business_outcomes_draft._drafted(raw)
    assert "outcomes[1]" in refused.value.problems
    salvaged = business_outcomes_draft._salvaged(raw)
    assert salvaged is not None and [o.label for o in salvaged] == ["Table booked"]


def test_a_suggestions_answer_with_no_list_earns_a_repair() -> None:
    parse = field_suggestions._parser(
        _inputs(_case(CASES_DIR / "field_suggestions_real_estate.json")["inputs"])
    )
    with pytest.raises(UnusableAnswerError):
        parse({"suggestions": "none"})
    assert parse({"suggestions": []}) == []


# --- redacted whole, then cut ----------------------------------------------------------


def test_a_number_across_the_script_cut_is_masked_not_left_in_part() -> None:
    """Cut first, the number's first eight digits survive the cut and are too few for
    `redact` to know as a phone; redacted whole, nothing of it reaches the model."""
    lead = "x" * (field_suggestions.SCRIPT_CHARS - 9)
    script = f"{lead} 9876543210 and more"
    facts = "y" * (field_suggestions.FACTS_CHARS - 9) + " 9876543210"
    context, body, _purpose = field_suggestions.model_view(
        "campaign",
        purpose="Call 9876543210 back",
        description="Business name: A",
        script=script,
        facts=facts,
        fields=[],
    )
    for text in (context, body):
        assert "98765" not in text
    assert len(body) <= field_suggestions.SCRIPT_CHARS


def test_the_owners_brief_is_redacted_before_it_is_cut() -> None:
    lead = "z" * (lead_fields_draft.MAX_BRIEF_CONTEXT_CHARS - 9)
    excerpt = lead_fields_draft.brief_excerpt(f"{lead} 9876543210")
    assert "98765" not in excerpt
    assert len(excerpt) <= lead_fields_draft.MAX_BRIEF_CONTEXT_CHARS
