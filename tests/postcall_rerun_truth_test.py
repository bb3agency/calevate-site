"""The post-call pipeline files the same truth on its first run as on a re-run, and files a
caller's record under the caller.

- A re-run that reuses the stored reading keeps the call's refusal reason.
- The "claimed but not done" moment is judged after the call back the reading books.
- The recording-notice artefact is never filed under the business's own number.
- A re-read transcript whose words changed is read again, and translated again.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from apps.api.db.session import tenant_session
from apps.workers import extraction as extraction_module
from apps.workers import pipeline
from apps.workers.engine_delivery import post_call_truth
from apps.workers.pipeline import (
    _persist_extraction,
    _persist_transcript,
    _record_reading,
    _record_recording_notice,
    _settled_extraction,
)
from calevate_shared.engine import ExecutionSnapshot
from calevate_shared.events import TranscriptTurn
from calevate_shared.extraction import ExtractionOutput, ExtractionSchemaSpec
from sqlalchemy import text
from tests.pipeline_audit_test import _completed_call, _run_pipeline, _scalar

#: The business's own number, which a forwarded call can show in place of the caller's.
_BUSINESS = "+919900011133"


@pytest.fixture(autouse=True)
def _stub_storage(monkeypatch: pytest.MonkeyPatch) -> None:
    """A bucket is an environment concern (the same stub `pipeline_audit_test` uses)."""

    async def _fake_copy(
        *, source_url: str, tenant_id: UUID, call_id: UUID, leg: str = "call"
    ) -> str:
        return f"recordings/{tenant_id}/{call_id}-{leg}.wav"

    monkeypatch.setattr("apps.workers.pipeline.copy_recording", _fake_copy)


def _turns(*lines: tuple[str, str]) -> list[TranscriptTurn]:
    return [
        TranscriptTurn(call_id="c", idx=i, speaker=speaker, text=words, start_ms=i * 5000)  # type: ignore[arg-type]
        for i, (speaker, words) in enumerate(lines)
    ]


# --- a reused reading keeps its refusal reason -------------------------------------------


async def test_a_reused_reading_keeps_the_refusal_reason() -> None:
    """FAILS IF: a re-run that reuses the stored reading writes `calls.refusal_reason` NULL,
    so the Improve tab stops counting why that person said no."""
    tenant_id, _execution_id, call_id = await _completed_call("refusalreuse")
    await _persist_extraction(
        tenant_id,
        call_id,
        ExtractionOutput(outcome_tag="answered", refusal_reason="price"),
        schema_version=1,
    )

    reused = await _settled_extraction(tenant_id, call_id, schema_version=1)
    assert reused is not None
    assert reused.refusal_reason == "price"

    # What the re-run then writes back.
    await _persist_extraction(tenant_id, call_id, reused, schema_version=1)
    stored = await _scalar(tenant_id, "SELECT refusal_reason FROM calls WHERE id = :c", c=call_id)
    assert stored == "price"


# --- the claim moment sees the call back the reading books ------------------------------


class _CallBackReader:
    """A model reading that hears the caller ask the business to call them back."""

    model_name = "fake-callback-model"

    async def run(self, spec: ExtractionSchemaSpec, transcript: str) -> dict[str, Any]:
        return {
            "summary": "The caller asked to be called back tomorrow.",
            "headline": "Asked for a call back",
            "outcome_tag": "answered",
            "sentiment": "neutral",
            "callback_requested": True,
            "next_step": "Call the caller back tomorrow.",
            "next_step_by": "business",
        }


async def test_the_claim_moment_sees_the_call_back_this_run_books(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FAILS IF: the first run marks the agent's "I have scheduled your call back" as a
    claim with nothing behind it while the same run books that call back, so the first run
    shows a warning a re-run of the same call takes away."""
    tenant_id, execution_id, call_id = await _completed_call("claimbooked")
    turns = _turns(
        ("agent", "Hello, how can I help you today?"),
        ("caller", "I am busy now, please call me back tomorrow evening."),
        ("agent", "Sure. I have scheduled your call back for tomorrow evening."),
        ("caller", "Okay, thank you."),
    )
    original = post_call_truth

    async def _truth(*args: Any, **kwargs: Any) -> ExecutionSnapshot:
        snapshot = await original(*args, **kwargs)
        return snapshot.model_copy(update={"transcript": turns, "engine_summary": None})

    monkeypatch.setattr(pipeline, "post_call_truth", _truth)
    monkeypatch.setattr(extraction_module, "get_extractor", lambda: _CallBackReader())

    await _run_pipeline(tenant_id, call_id, execution_id)

    booked = await _scalar(
        tenant_id, "SELECT count(*) FROM scheduled_callbacks WHERE source_call_id = :c", c=call_id
    )
    assert booked == 1
    async with tenant_session(tenant_id) as session:
        moments = (
            await session.execute(
                text("SELECT moments FROM call_extractions WHERE call_id = :c"), {"c": call_id}
            )
        ).scalar_one()
    assert "claimed_not_done" not in [m["kind"] for m in moments or []]


# --- the recording notice is the caller's record ----------------------------------------


def _notice_snapshot(execution_id: str, *, caller: str) -> ExecutionSnapshot:
    now = datetime.now(UTC)
    return ExecutionSnapshot(
        engine_call_id=execution_id,
        status="completed",
        raw_status="completed",
        terminal=True,
        billable_ready=True,
        direction="inbound",
        from_e164=caller,
        to_e164="+911140000000",
        started_at=now - timedelta(seconds=60),
        ended_at=now,
        transcript=_turns(
            ("agent", "Hello. This call is recorded for quality."),
            ("caller", "Okay, I wanted to ask about the price."),
        ),
    )


async def _recording_rows(tenant_id: UUID, call_id: UUID) -> list[str]:
    async with tenant_session(tenant_id) as session:
        rows = await session.execute(
            text(
                "SELECT phone_e164 FROM consent_ledger WHERE call_id = :c AND purpose = 'recording'"
            ),
            {"c": call_id},
        )
        return [str(r[0]) for r in rows.all()]


async def test_a_hidden_caller_gets_no_recording_artefact_under_the_business_number() -> None:
    """FAILS IF: a forwarded call that showed the business's own number files the recording
    notice as evidence about that number, a record about the business that names nobody who
    heard the notice."""
    tenant_id, execution_id, call_id = await _completed_call("noticehidden", caller=_BUSINESS)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE calls SET caller_id_hidden = true WHERE id = :c"), {"c": call_id}
        )
    filed = await _record_recording_notice(
        tenant_id,
        call_id,
        _notice_snapshot(execution_id, caller=_BUSINESS),
        direction="inbound",
        notice_line="This call is recorded for quality.",
    )
    assert filed is False
    assert await _recording_rows(tenant_id, call_id) == []


async def test_a_shown_caller_still_gets_the_recording_artefact() -> None:
    caller = f"+9198{uuid.uuid4().int % 100000000:08d}"
    tenant_id, execution_id, call_id = await _completed_call("noticeshown", caller=caller)
    filed = await _record_recording_notice(
        tenant_id,
        call_id,
        _notice_snapshot(execution_id, caller=caller),
        direction="inbound",
        notice_line="This call is recorded for quality.",
    )
    assert filed is True
    assert await _recording_rows(tenant_id, call_id) == [caller]


# --- a transcript whose words changed is not the one the stored reading read -------------


async def test_a_rerun_over_changed_words_drops_the_old_english_and_the_old_reading() -> None:
    """FAILS IF: a re-drive whose transcript reading differs from the stored one (Bolna's
    positional parse off by one line) keeps the first reading's English under the new words,
    leaves the call `ready` so nothing translates them, or reuses the extraction that was
    read from the old words."""
    tenant_id, execution_id, call_id = await _completed_call("rereadwords")
    first = _notice_snapshot(execution_id, caller="+919812340001")
    await _persist_transcript(tenant_id, call_id, first)
    await _persist_extraction(
        tenant_id, call_id, ExtractionOutput(outcome_tag="answered"), schema_version=1
    )
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE transcript_turns SET text_en = 'old english', "
                "created_at = now() - interval '1 hour' WHERE call_id = :c"
            ),
            {"c": call_id},
        )
        await session.execute(
            text("UPDATE calls SET translation_state = 'ready' WHERE id = :c"), {"c": call_id}
        )
    assert await _settled_extraction(tenant_id, call_id, schema_version=1) is not None

    # The same words again change nothing: the English and the reading both stand.
    await _persist_transcript(tenant_id, call_id, first)
    assert await _settled_extraction(tenant_id, call_id, schema_version=1) is not None
    untranslated = await _scalar(
        tenant_id,
        "SELECT count(*) FROM transcript_turns WHERE call_id = :c AND text_en IS NULL",
        c=call_id,
    )
    assert untranslated == 0

    second = first.model_copy(
        update={
            "transcript": _turns(
                ("agent", "Hello. This call is recorded for quality."),
                ("caller", "I want to book a visit on Friday."),
            )
        }
    )
    await _persist_transcript(tenant_id, call_id, second)

    replaced = await _scalar(
        tenant_id, "SELECT text_en FROM transcript_turns WHERE call_id = :c AND idx = 1", c=call_id
    )
    assert replaced is None
    kept = await _scalar(
        tenant_id, "SELECT text_en FROM transcript_turns WHERE call_id = :c AND idx = 0", c=call_id
    )
    assert kept == "old english"
    state = await _scalar(tenant_id, "SELECT translation_state FROM calls WHERE id = :c", c=call_id)
    assert state == "pending"
    assert await _settled_extraction(tenant_id, call_id, schema_version=1) is None


async def test_replaced_turns_owe_a_language_pass_of_their_own() -> None:
    """FAILS IF: the language pass owed for a re-read transcript is keyed on the turn
    indices alone, so it dedupes onto the job the first reading already spent and the new
    words are never translated."""
    tenant_id, execution_id, call_id = await _completed_call("rereadpass")
    first = _notice_snapshot(execution_id, caller="+919812340002").model_copy(
        update={"transcript": _turns(("agent", "నమస్కారం"), ("caller", "ధర ఎంత?"))}
    )
    await _persist_transcript(tenant_id, call_id, first)
    before = await _record_reading(tenant_id, call_id, first, None)
    assert before.language_pass_key is not None

    second = first.model_copy(
        update={"transcript": _turns(("agent", "నమస్కారం"), ("caller", "శుక్రవారం రావచ్చా?"))}
    )
    await _persist_transcript(tenant_id, call_id, second)
    after = await _record_reading(tenant_id, call_id, second, None)
    assert after.language_pass_key is not None
    assert after.language_pass_key != before.language_pass_key
