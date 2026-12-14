"""After-call seams found on 14 Dec 2026: a long call whose pipeline died part-way, and an
erasure that completes while a model is still reading the call."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from apps.api.compliance.deletion import request_erasure
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import get_engine
from apps.api.reliability.service import claim_inbox_event
from apps.workers import (
    call_language,
    call_translation,
    extraction_reread,
    job_failure,
    pipeline,
    storage,
    voice_calls,
)
from apps.workers.call_language import LanguagePass
from apps.workers.chat import TokenUsage
from apps.workers.retention import REDACTED_MARK, execute_deletion_request
from arq import Retry
from calevate_shared.extraction import ExtractionOutput
from sqlalchemy import text
from tests import poller_guarantee_test as poller
from tests.call_translation_test import _state, _stub_pass, _telugu_call
from tests.extraction_reread_test import _failed_call, _payload
from tests.pipeline_audit_test import _outbox_rows, _stub_storage

_stub_storage = _stub_storage
repairs = poller.repairs


async def _run(tenant_id: UUID, sql: str, **params: Any) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(text(sql), params)


async def _one(tenant_id: UUID, sql: str, **params: Any) -> Any:
    async with tenant_session(tenant_id) as session:
        return (await session.execute(text(sql), params)).one()


# --- a long call whose pipeline died part-way ---------------------------------------------


async def _a_long_call_with_only_its_transcript(label: str) -> tuple[UUID, str]:
    """Where a job killed at its timeout leaves it: completed, the words stored, no charge and
    no reading."""
    tenant_id, agent_ref, execution_id = await poller._staged(label)
    await poller._ingest_only(tenant_id, agent_ref, execution_id)
    await poller._age_beyond_the_listing_window(tenant_id, execution_id)
    snapshot = await get_engine().get_execution(execution_id)
    row = await _one(tenant_id, "SELECT id FROM calls WHERE engine_call_id = :e", e=execution_id)
    await pipeline._persist_transcript(tenant_id, row[0], snapshot)
    return tenant_id, execution_id


async def test_a_long_call_whose_pipeline_died_after_the_transcript_is_finished(
    repairs: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant_id, execution_id = await _a_long_call_with_only_its_transcript("halfway")
    repairs.forget()
    await pipeline.reconcile_executions({})
    assert execution_id not in repairs.executions(), "the listing no longer reaches it"

    await poller._sweep_one_tenant(monkeypatch, tenant_id)
    assert execution_id in repairs.executions()
    await poller._drain(repairs)
    state = await poller._artifacts(tenant_id, execution_id)
    assert state["usage"] > 0 and state["extractions"] > 0, state

    repairs.forget()
    await poller._sweep_one_tenant(monkeypatch, tenant_id)
    assert execution_id not in repairs.executions(), "a finished call is left alone"


async def test_a_call_that_just_ended_is_not_set_aside_before_it_can_be_late(
    repairs: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant_id, execution_id = await _a_long_call_with_only_its_transcript("justended")
    call = get_engine()._calls[execution_id]  # type: ignore[attr-defined]
    call["ended_at"] = datetime.now(UTC) - timedelta(minutes=2)
    ended = "UPDATE calls SET ended_at = now() - make_interval(mins => :m) WHERE engine_call_id=:e"
    await _run(tenant_id, ended, m=2, e=execution_id)
    repairs.forget()
    await poller._sweep_one_tenant(monkeypatch, tenant_id)
    assert execution_id not in repairs.executions()

    call["ended_at"] = datetime.now(UTC) - timedelta(minutes=15)
    await _run(tenant_id, ended, m=15, e=execution_id)
    await poller._sweep_one_tenant(monkeypatch, tenant_id)
    assert execution_id in repairs.executions(), "the next sweep repairs it"


async def test_a_fuller_transcript_has_its_script_steps_judged_again(repairs: Any) -> None:
    """A part of the call reported late brings more words: the steps read from the shorter
    transcript said the call stopped where the missing part began."""
    tenant_id, agent_ref, execution_id = await poller._staged("fuller")
    await poller._ingest_only(tenant_id, agent_ref, execution_id)
    snapshot = await get_engine().get_execution(execution_id)
    call_id = (
        await _one(tenant_id, "SELECT id FROM calls WHERE engine_call_id = :e", e=execution_id)
    )[0]

    async def _judged() -> bool:
        held = await _one(
            tenant_id, "SELECT step_progress IS NOT NULL FROM calls WHERE id = :c", c=call_id
        )
        return bool(held[0])

    short = snapshot.model_copy(update={"transcript": snapshot.transcript[:1]})
    await pipeline._persist_transcript(tenant_id, call_id, short)
    await _run(tenant_id, "UPDATE calls SET step_progress = '{}'::jsonb WHERE id = :c", c=call_id)

    await pipeline._persist_transcript(tenant_id, call_id, short)
    assert await _judged(), "the same words keep their reading"
    await pipeline._persist_transcript(tenant_id, call_id, snapshot)
    assert not await _judged()


# --- erased while a model was reading ----------------------------------------------------


@pytest.fixture
def _nothing_archived(monkeypatch: pytest.MonkeyPatch) -> None:
    """The engine's archived document needs a bucket; these are about the rows."""

    async def _no_keys(_prefix: str) -> list[str]:
        return []

    monkeypatch.setattr(storage, "keys_under", _no_keys)


async def _erase(tenant_id: UUID, phone: str) -> None:
    async with tenant_session(tenant_id) as session:
        made = await request_erasure(session, tenant_id=tenant_id, phone_e164=phone)
    await execute_deletion_request({}, {"tenant_id": str(tenant_id), "request_id": str(made.id)})


@pytest.mark.parametrize("stated", [True, False])
async def test_a_translation_finishing_after_an_erasure_writes_nothing_back(
    monkeypatch: pytest.MonkeyPatch, stated: bool
) -> None:
    tenant_id, call_id, _slug, _headers = await _telugu_call(state="pending")
    await _run(
        tenant_id,
        "UPDATE calls SET summary = 'Ravi asked for a room', headline = 'Ravi, a room' "
        "WHERE id = :c",
        c=call_id,
    )
    phone = str((await _one(tenant_id, "SELECT to_e164 FROM calls WHERE id = :c", c=call_id))[0])
    _stub_pass(monkeypatch, {})
    answer = call_language.run_language_pass

    async def _erased_meanwhile(**kwargs: Any) -> LanguagePass:
        done = await answer(**kwargs)
        if stated:
            done.usage = TokenUsage(prompt_tokens=10, output_tokens=5)
        await _erase(tenant_id, phone)
        return done

    monkeypatch.setattr(call_language, "run_language_pass", _erased_meanwhile)
    metered: list[Any] = []

    async def _meter(*args: Any, **_kwargs: Any) -> None:
        metered.append(args)

    monkeypatch.setattr(call_translation, "meter_language_pass", _meter)
    await call_translation.translate_call_job(
        {"job_try": 1},
        {"tenant_id": str(tenant_id), "call_id": str(call_id), "payer": "client"},
    )

    held = await _one(
        tenant_id, "SELECT summary, summary_local, headline FROM calls WHERE id = :c", c=call_id
    )
    assert tuple(held) == (None, None, None)
    assert await _state(tenant_id, call_id) == "not_needed", "no Try again on an erased call"
    assert len(metered) == int(stated), "the model was still paid for"


@pytest.mark.usefixtures("_nothing_archived")
@pytest.mark.parametrize("answered", [True, False])
async def test_a_reread_finishing_after_an_erasure_files_it_again(
    monkeypatch: pytest.MonkeyPatch, answered: bool
) -> None:
    tenant_id, call_id = await _failed_call(f"erased-{answered}", monkeypatch)
    parties = await _one(
        tenant_id, "SELECT direction, from_e164, to_e164 FROM calls WHERE id = :c", c=call_id
    )
    phone = str(parties[1] if parties[0] == "inbound" else parties[2])

    async def _erased_meanwhile(*_args: Any, **_kwargs: Any) -> ExtractionOutput:
        await _erase(tenant_id, phone)
        if not answered:
            return ExtractionOutput(valid=False, errors={"_model": "ReadTimeout"})
        return ExtractionOutput(data={"name": "Ravi"}, summary="Ravi asked for a room.")

    monkeypatch.setattr(pipeline, "extract_call", _erased_meanwhile)
    outcome = await extraction_reread.reread_call_extraction({}, _payload(tenant_id, call_id))
    assert outcome == ("reread" if answered else "still_failed")

    again = await _one(tenant_id, "SELECT id FROM deletion_requests WHERE completed_at IS NULL")
    await execute_deletion_request({}, {"tenant_id": str(tenant_id), "request_id": str(again[0])})
    held = await _one(
        tenant_id,
        "SELECT c.summary, ce.data, (SELECT count(*) FROM leads WHERE phone_e164 = :p), "
        "(SELECT count(*) FROM transcript_turns t WHERE t.call_id = c.id AND t.text <> :mark) "
        "FROM calls c JOIN call_extractions ce ON ce.call_id = c.id WHERE c.id = :c",
        c=call_id,
        p=phone,
        mark=REDACTED_MARK,
    )
    assert tuple(held) == (None, {}, 0, 0)


async def test_what_waited_for_a_reading_is_released_when_the_last_reread_was_killed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The last re-read releases the follow-up itself; one stopped by the job timeout claimed
    its try and released nothing."""
    tenant_id, call_id = await _failed_call("killed", monkeypatch)
    await _run(
        tenant_id,
        "UPDATE call_extractions SET reread_attempts = :n, reread_at = now() - interval '31 min' "
        "WHERE call_id = :c",
        n=extraction_reread.REREAD_MAX_ATTEMPTS,
        c=call_id,
    )

    async def _this_tenant() -> list[UUID]:
        return [tenant_id]

    monkeypatch.setattr(extraction_reread, "callable_tenants", _this_tenant)
    for _tick in range(2):
        await extraction_reread.sweep_failed_extractions({})

    waited = {"call_id": str(call_id)}
    assert len(await _outbox_rows("follow_up_call_ended", waited)) == 2, (
        "the pipeline's own and, once, the one that waited"
    )
    assert len(await _outbox_rows("run_after_call_actions", {**waited, "read": True})) == 1


# --- the database does not answer ---------------------------------------------------------


@asynccontextmanager
async def _database_down() -> AsyncIterator[Any]:
    raise OSError("the database did not answer")
    yield


async def test_a_carrier_callback_is_tried_again_while_the_database_is_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """For a caller our service never took, this callback is the only record of the call."""

    async def _down(_payload: Any) -> str:
        raise OSError("the database did not answer")

    monkeypatch.setattr(voice_calls, "_apply_callback", _down)
    monkeypatch.setattr(job_failure, "untenanted_session", _database_down)
    payload = {"inbox_row_id": str(uuid7())}
    with pytest.raises(Retry):
        await voice_calls.settle_carrier_event({"job_try": 1}, payload)
    with pytest.raises(OSError, match="did not answer"):
        await voice_calls.settle_carrier_event({"job_try": 3}, payload)


async def test_an_ingest_is_tried_again_when_its_inbox_row_cannot_be_marked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(job_failure, "untenanted_session", _database_down)
    monkeypatch.setattr(pipeline, "untenanted_session", _database_down)
    with pytest.raises(Retry):
        await pipeline._abandon_ingest(
            inbox_row_id=uuid7(),
            exc=OSError("the database did not answer"),
            attempt=1,
            execution_id="exec-1",
        )


async def test_a_failed_job_frees_its_event_to_be_claimed_again() -> None:
    key = f"aftercall-{uuid7()}"

    async def _claim() -> Any:
        async with untenanted_session() as session:
            return await claim_inbox_event(
                session, provider="fake", event_key=key, payload_hash="same"
            )

    first = await _claim()
    await job_failure.note_inbox_failed(None, OSError())
    assert (await _claim()).state == "duplicate", "a job with no inbox row frees nothing"
    await job_failure.note_inbox_failed(first.row_id, OSError())
    assert (await _claim()).state == "claimed"
