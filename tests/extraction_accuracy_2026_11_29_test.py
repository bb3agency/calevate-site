"""The post-call reading's accuracy guards of 29 Nov 2026 (map:
`docs/evidence/ai-accuracy-2026-11-29/post-call-extraction.md`).

Each guard is a deterministic check after the model, so each is pinned here against the
shipped `extract_call` with a stand-in runner: no model is called.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import pytest
import scripts.eval as ev
from apps.workers.caller_evidence import unheard_numbers
from apps.workers.extraction import CallSetting, build_response_schema, extract_call
from apps.workers.redaction import said_digits
from calevate_shared.extraction import (
    GOAL_CONTRADICTED_REASON,
    PHONE_UNHEARD_REVIEW,
    ExtractionField,
    ExtractionSchemaSpec,
    MomentsBrief,
    build_extraction_prompt,
    callback_day,
    consistent_goal,
)

PHONE = ExtractionField(key="callback_number", label="Callback number", type="text")
VISIT = ExtractionField(key="visit_date", label="Visit date", type="date")
NAME = ExtractionField(key="name", label="Name", type="text")
SPEC = ExtractionSchemaSpec(fields=[NAME, PHONE, VISIT])

TWO_HALVES = (
    "agent: Mee number cheppandi.\n"
    "caller: Nine eight seven six five, four three two one zero. Idi naa number.\n"
)

#: Sunday 29 Nov 2026, 00:30 in India and still Saturday 28 Nov in UTC.
AFTER_MIDNIGHT_IST = datetime(2026, 11, 28, 19, 0, tzinfo=UTC)


class _Answers:
    """A runner that returns a fixed answer and reads the call's setting and goal."""

    model_name = "stand-in"
    reads_setting = True
    reads_goal = True

    def __init__(self, raw: dict[str, Any]) -> None:
        self._raw = raw
        self.settings: list[CallSetting | None] = []

    async def run(
        self,
        spec: ExtractionSchemaSpec,
        transcript: str,
        *,
        goal: str | None = None,
        setting: CallSetting | None = None,
    ) -> dict[str, Any]:
        self.settings.append(setting)
        return {"summary": "", "outcome_tag": "answered", **self._raw}


# --- Digits the caller said -------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "runs"),
    [
        ("nine eight seven six five, four three two one zero", ["9876543210"]),
        ("98765 43210", ["9876543210"]),
        ("nine double eight seven", ["9887"]),
        ("nau aath saat chhe paanch", ["98765"]),
        # A stray digit word in ordinary speech is not a number.
        ("do din baad, ek baar", []),
        ("flat 204, 3rd floor", ["204"]),
    ],
)
def test_said_digits_reads_written_and_spoken_runs(said: str, runs: list[str]) -> None:
    assert said_digits(said) == runs


def test_a_number_the_caller_said_is_not_flagged() -> None:
    caller = ["Nine eight seven six five, four three two one zero."]
    assert unheard_numbers({"callback_number": "+919876543210"}, SPEC, caller_lines=caller) == set()


def test_a_number_said_over_two_turns_is_heard() -> None:
    caller = ["Nine eight seven six five.", "Four three two one zero."]
    assert unheard_numbers({"callback_number": "9876543210"}, SPEC, caller_lines=caller) == set()


def test_a_number_one_digit_off_is_flagged() -> None:
    caller = ["Nine eight seven six five, four three two one zero."]
    flagged = unheard_numbers({"callback_number": "9876543201"}, SPEC, caller_lines=caller)
    assert flagged == {"callback_number"}


def test_too_few_readable_digits_are_not_judged() -> None:
    """A number read in digit words we do not map leaves nothing to compare against."""
    assert unheard_numbers({"callback_number": "9876543210"}, SPEC, caller_lines=["Haa"]) == set()


def test_a_number_shorter_than_a_mobile_is_not_judged() -> None:
    """A landline extension or a partial number has no ten digits to look for."""
    caller = ["Nine eight seven six five four three two one zero."]
    assert unheard_numbers({"callback_number": "040 2345"}, SPEC, caller_lines=caller) == set()


def test_a_field_that_holds_no_phone_is_not_judged() -> None:
    caller = ["Nine eight seven six five four three two one zero."]
    assert unheard_numbers({"name": "1111111111"}, SPEC, caller_lines=caller) == set()


async def test_extract_call_marks_an_unheard_number_for_review_and_keeps_it() -> None:
    runner = _Answers({"callback_number": "9876543201"})
    out = await extract_call(SPEC, TWO_HALVES, extractor=runner)
    assert out.data["callback_number"] == "+919876543201"
    assert out.needs_review == {"callback_number": PHONE_UNHEARD_REVIEW}


async def test_extract_call_leaves_a_heard_number_unmarked() -> None:
    runner = _Answers({"callback_number": "9876543210"})
    out = await extract_call(SPEC, TWO_HALVES, extractor=runner)
    assert out.data["callback_number"] == "+919876543210"
    assert out.needs_review == {}


# --- A call back is never asked for a day already gone ------------------------------


def test_a_callback_day_before_the_call_day_in_india_is_dropped() -> None:
    assert callback_day("2026-11-28", called_at=AFTER_MIDNIGHT_IST) is None


def test_the_india_day_of_a_call_after_midnight_is_kept() -> None:
    """The UTC day is still the 28th; the person is on the 29th."""
    assert callback_day("2026-11-29", called_at=AFTER_MIDNIGHT_IST) == "2026-11-29"
    assert callback_day("2026-11-30", called_at=AFTER_MIDNIGHT_IST) == "2026-11-30"


def test_without_the_call_time_any_real_day_stands() -> None:
    assert callback_day("2026-11-01") == "2026-11-01"


async def test_extract_call_drops_a_past_callback_day_against_the_call_date() -> None:
    runner = _Answers({"callback_requested": True, "requested_callback_date": "2026-11-28"})
    out = await extract_call(
        SPEC, TWO_HALVES, extractor=runner, setting=CallSetting(called_at=AFTER_MIDNIGHT_IST)
    )
    assert out.callback_requested is True
    assert out.requested_callback_date is None


# --- A goal verdict its own answer contradicts --------------------------------------


@pytest.mark.parametrize(
    ("verdict", "refusal", "outcome", "expected"),
    [
        ("yes", "price", "answered", "unclear"),
        ("yes", None, "hung_up_early", "unclear"),
        ("yes", None, "answered", "yes"),
        ("no", "price", "answered", "no"),
        ("unclear", None, "hung_up_early", "unclear"),
    ],
)
def test_consistent_goal(verdict: Any, refusal: Any, outcome: Any, expected: str) -> None:
    settled, reason = consistent_goal(verdict, "r", refusal=refusal, outcome=outcome)
    assert settled == expected
    assert reason == (GOAL_CONTRADICTED_REASON if settled != verdict else "r")


async def test_extract_call_does_not_count_a_refused_goal_as_reached() -> None:
    runner = _Answers(
        {"goal_reason": "They said yes.", "goal_reached": "yes", "refusal_reason": "price"}
    )
    out = await extract_call(SPEC, TWO_HALVES, extractor=runner, goal="Book a visit")
    assert out.goal_reached == "unclear"
    assert out.goal_reason == GOAL_CONTRADICTED_REASON
    assert out.refusal_reason == "price"


# --- The prompt and the schema ------------------------------------------------------


def test_a_date_field_is_worked_out_from_the_call_date_when_it_is_given() -> None:
    prompt = build_extraction_prompt(SPEC, "caller: repu vastanu", called_at=AFTER_MIDNIGHT_IST)
    assert "A date field holds the day the caller named, as YYYY-MM-DD" in prompt
    assert "work the date out from the\n  call's date given above" in prompt
    assert "today's date is 2026-11-29" in prompt


def test_a_date_field_without_the_call_date_holds_only_a_stated_date() -> None:
    prompt = build_extraction_prompt(SPEC, "caller: repu vastanu")
    assert "A date field holds only a full calendar date the caller said" in prompt


def test_a_schema_without_a_date_field_gets_no_date_rule() -> None:
    spec = ExtractionSchemaSpec(fields=[NAME])
    assert "A date field" not in build_extraction_prompt(spec, "caller: hi")


def test_the_prompt_keeps_the_last_value_the_caller_settled_on() -> None:
    prompt = build_extraction_prompt(SPEC, "caller: hi")
    assert "the value is the last one they settled on" in prompt


def test_the_evidence_is_written_before_any_value() -> None:
    brief = MomentsBrief()
    prompt = build_extraction_prompt(SPEC, "caller: hi", moments=brief)
    assert "Write it first in the answer, before any value" in prompt
    keys = list(build_response_schema(SPEC, moments=True)["properties"])
    assert keys[0] == "evidence"
    assert keys.index("evidence") < keys.index("name") < keys.index("summary")


def test_a_field_named_evidence_never_replaces_the_evidence_object() -> None:
    spec = ExtractionSchemaSpec(
        fields=[NAME, ExtractionField(key="evidence", label="Evidence", type="text")]
    )
    props = build_response_schema(spec, moments=True)["properties"]
    assert props["evidence"]["type"] == "object"
    assert list(props["evidence"]["properties"]) == ["name"]


# --- The golden harness carries the call date --------------------------------------


async def test_the_harness_hands_a_case_its_call_date() -> None:
    runner = _Answers({})
    case = {
        "id": "dated",
        "title": "dated",
        "scenario": 1,
        "vertical": "custom",
        "called_at": "2026-11-29T11:00:00+05:30",
        "transcript": ["agent: Idi AI assistant, call record avutundi.", "caller: Repu vastanu."],
        "expect_absent": ["name"],
    }
    await ev.run_case(SPEC, case, runner)
    seen: Sequence[CallSetting | None] = runner.settings
    assert seen and seen[0] is not None
    assert seen[0].called_at == datetime(2026, 11, 29, 5, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    ("said", "asked"),
    [("false", False), ("no", False), ("True", True), (True, True), (None, False)],
)
async def test_a_call_back_is_asked_for_only_by_a_yes(said: Any, asked: bool) -> None:
    """The plain-JSON fallback may answer "false" in quotes."""
    out = await extract_call(
        SPEC,
        "caller: hello",
        extractor=_Answers({"callback_requested": said, "out_of_scope": said}),
    )
    assert (out.callback_requested, out.out_of_scope) == (asked, asked)
