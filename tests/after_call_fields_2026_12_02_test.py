"""Two after-call readings from the 1 Dec 2026 Telugu app-onboarding call.

* "Which phone: Other" for a caller who said Android in Telugu script: a choice said in any
  script or spelling is that choice (`calevate_shared.said_choice`), in the reading's
  validation, the no-network reader and the check after the model (`heard_choices`).
* "Call Back Time: this Monday" (in Telugu) beside a call back booked for Mon 7 Dec 12:30:
  a call-back time field is stored as the IST day and time it resolves to
  (`reading_truth.callback_times`), wired into the pipeline before the persist.

The golden cases are `tests/fixtures/after_call_fields_golden.json`.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from apps.api.agents.script_builder import job_details
from apps.api.db.session import tenant_session
from apps.workers import extraction as extraction_module
from apps.workers import reading_truth
from apps.workers.extraction import OfflineExtractor, extract_call, heard_choices
from apps.workers.reading_truth import BookedFacts
from calevate_shared.extraction import (
    ExtractionField,
    ExtractionSchemaSpec,
    build_extraction_prompt,
    coerce_value,
    whole_call_detail,
)
from calevate_shared.lead_fields import CORE_LEAD_FIELDS
from calevate_shared.said_choice import catch_all, romanised, sounds_like
from sqlalchemy import text
from tests.caller_name_test import _outbound_call, _read_and_file, _Runner, _turns
from tests.smoke_pipeline_test import _seed_tenant

GOLDEN = json.loads(
    (Path(__file__).parent / "fixtures" / "after_call_fields_golden.json").read_text(
        encoding="utf-8"
    )
)
CHOICES = GOLDEN["choices"]
CALLBACKS = GOLDEN["callback_times"]


def _choice_spec(case: dict[str, Any]) -> ExtractionSchemaSpec:
    return ExtractionSchemaSpec(
        version=1,
        fields=[
            ExtractionField(
                key="answer", label=case["label"], type="enum", enum_values=case["choices"]
            )
        ],
    )


# --- choices said in any script ------------------------------------------------------------


@pytest.mark.parametrize("case", CHOICES, ids=[c["id"] for c in CHOICES])
def test_a_reading_filed_under_a_catch_all_takes_the_choice_the_caller_said(
    case: dict[str, Any],
) -> None:
    filed = {} if case["filed"] is None else {"answer": case["filed"]}
    unlisted = {"answer": case["unlisted"]} if case.get("unlisted") else None
    fixes = heard_choices(filed, _choice_spec(case), unlisted, "\n".join(case["transcript"]))
    assert (filed | fixes).get("answer") == case["expect"]


@pytest.mark.parametrize("case", CHOICES, ids=[c["id"] for c in CHOICES])
async def test_the_offline_reader_files_the_choice_said_in_any_script(
    case: dict[str, Any],
) -> None:
    data = await OfflineExtractor().run(_choice_spec(case), "\n".join(case["transcript"]))
    assert data.get("answer") == case.get("offline", case["expect"])


def test_a_choice_written_in_the_callers_letters_validates_as_that_choice() -> None:
    field = ExtractionField(
        key="phone", label="Which phone", type="enum", enum_values=["Android", "iPhone", "Other"]
    )
    android = CHOICES[0]["transcript"][1].split(": ", 1)[1].rstrip(".")
    assert coerce_value(field, android) == ("Android", None)
    assert coerce_value(field, "IPHONE") == ("iPhone", None)
    value, error = coerce_value(field, "Nokia")
    assert value is None and error


def test_romanising_reads_the_unicode_names_of_any_brahmic_script() -> None:
    # Telugu and Devanagari spellings of one word sound alike; no script letter is in code.
    telugu = CHOICES[0]["transcript"][1].split(": ", 1)[1].rstrip(".")
    hindi = CHOICES[9]["transcript"][1].split(", ", 1)[1].split()[0]
    assert romanised(telugu) == "andrayid"
    assert sounds_like(telugu, "Android") and sounds_like(hindi, "Android")
    assert not sounds_like("phone", "iPhone"), "the bare word phone is not the iPhone"
    assert not sounds_like("Cardiology", "Card"), "an English word carries no case ending"
    assert not sounds_like("brother", "Other") and catch_all("Other") and catch_all("none of these")


def test_the_prompt_says_a_choice_in_other_letters_is_that_choice() -> None:
    prompt = build_extraction_prompt(_choice_spec(CHOICES[0]), CHOICES[0]["transcript"][1])
    assert "said in another language or script, or spelt another way, IS" in prompt
    assert '"Other") is for an answer naming something none of' in prompt


class _AnswersOther:
    model_name = "stub"

    async def run(self, spec: ExtractionSchemaSpec, transcript: str) -> dict[str, Any]:
        return {"answer": "Other", "unlisted": {"answer": None}}


async def test_extract_call_files_the_heard_choice_over_the_models_other() -> None:
    case = CHOICES[0]
    out = await extract_call(
        _choice_spec(case), "\n".join(case["transcript"]), extractor=_AnswersOther()
    )
    assert out.data == {"answer": "Android"} and not out.unlisted


# --- call-back times as an IST day and time -------------------------------------------------


def _facts(case: dict[str, Any]) -> BookedFacts:
    at = case["booked_at"]
    return BookedFacts(
        callback_at=datetime.fromisoformat(at) if at else None, callback_booked=bool(at)
    )


@pytest.mark.parametrize("case", CALLBACKS, ids=[c["id"] for c in CALLBACKS])
def test_a_call_back_time_is_stored_as_the_day_and_time_it_resolves_to(
    case: dict[str, Any],
) -> None:
    field = ExtractionField(**case["field"])
    data = {} if case["said"] is None else {field.key: case["said"]}
    resolved = reading_truth.callback_times(
        data,
        ExtractionSchemaSpec(version=1, fields=[field]),
        _facts(case),
        asked=case["asked"],
        requested_day=case["requested_day"],
        requested_clock=case["requested_clock"],
    )
    assert resolved.get(field.key) == case["expect"]


def test_the_owners_format_is_the_one_the_next_step_uses() -> None:
    at = datetime.fromisoformat(CALLBACKS[0]["booked_at"])
    assert (
        reading_truth.callback_words(at) == f"Call back booked for {reading_truth.slot_words(at)}"
    )


@pytest.mark.rls
async def test_the_pipeline_stores_the_booked_call_back_slot_in_the_callers_time_field(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End to end: the reading asks for a call back on the day the caller named in Telugu,
    the pipeline books it, and the stored preferred time is the booked slot."""
    case = CALLBACKS[0]
    tenant_id, agent_id = await _seed_tenant(f"cbt_{uuid.uuid4().hex[:10]}")
    monkeypatch.setattr(
        extraction_module,
        "get_extractor",
        lambda: _Runner(
            {
                "preferred_time": case["said"],
                "callback_requested": True,
                "requested_callback_date": "2026-12-07",
                "requested_callback_time": "12:30",
                "next_step": "Call them back on Monday",
                "next_step_by": "business",
            }
        ),
    )
    call_id, snapshot = await _outbound_call(
        tenant_id,
        agent_id,
        lead_phone=f"+9198{uuid.uuid4().int % 100000000:08d}",
        started_at=datetime.fromisoformat(case["called_at"]),
        turns=_turns(("agent", "Call back eppudu cheyyali?"), ("caller", case["said"])),
    )
    _lead, data = await _read_and_file(tenant_id, call_id, snapshot)
    async with tenant_session(tenant_id) as session:
        stored = (
            await session.execute(
                text("SELECT data->>'preferred_time' FROM call_extractions WHERE call_id = :c"),
                {"c": call_id},
            )
        ).scalar()
        booked = await reading_truth.load_booked_facts(session, tenant_id, call_id)
    assert booked.callback_booked
    assert stored == data["preferred_time"] == reading_truth.slot_words(booked.callback_at)  # type: ignore[arg-type]


# --- how far they got is read from the call, never asked ----------------------------------


def test_how_far_they_got_is_never_asked_on_a_call() -> None:
    assert whole_call_detail("how_far_they_got", "How far they got")
    asked = job_details(
        [
            {
                "key": "which_phone",
                "label": "Which phone",
                "type": "enum",
                "enum_values": ["Android", "iPhone", "Other"],
            },
            {"key": "how_far_they_got", "label": "How far they got", "type": "text"},
        ],
        list(CORE_LEAD_FIELDS),
    )
    assert "Which phone" in asked.labels()
    assert "How far they got" not in asked.labels()
    assert asked.judged == ("How far they got",)
