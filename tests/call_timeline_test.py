"""A call's per-turn timings (D-902): fetched by `workers/call_timeline` after the call, kept
on `calls.engine_timeline`, and shown to an operator only."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from apps.api.core.errors import ProblemError
from apps.api.crm import service as crm_service
from apps.api.db.session import tenant_session
from apps.workers import call_timeline
from arq import Retry
from calevate_shared.engine import ExecutionSnapshot
from calevate_shared.events import CallQuality, CallTimeline, TurnTiming
from sqlalchemy import text
from tests.lead_columns_test import Tenant, _tenant

_TIMELINE = CallTimeline(
    turns=[
        TurnTiming(
            turn=1,
            first_sound_ms=700,
            first_sound_kind="filler",
            answer_ms=1900,
            answer_estimated=True,
            wait_before_decision_ms=300,
            recogniser_ms=200,
            ear_check_ms=100,
            model_first_sentence_ms=1200,
            voice_ms=400,
            model_asked_ms=-50,
        )
    ]
)


class _Engine:
    """Answers `get_call_timeline` from a script of results, one per try."""

    def __init__(
        self, *answers: CallTimeline | ProblemError | None, report_turns: int | None = None
    ) -> None:
        self.answers = list(answers)
        self.asked: list[str] = []
        #: Get Call's `quality.turns`: None until the call's final report has landed.
        self.report_turns = report_turns

    async def get_execution(self, call_id: str) -> Any:
        return SimpleNamespace(quality=SimpleNamespace(turns=self.report_turns))

    async def get_call_timeline(self, call_id: str) -> CallTimeline | None:
        self.asked.append(call_id)
        answer = self.answers.pop(0)
        if isinstance(answer, ProblemError):
            raise answer
        return answer


async def _call_row(tenant: Tenant) -> tuple[uuid.UUID, str]:
    from apps.workers.pipeline import _upsert_call_row

    ecid = f"tl-{uuid.uuid4().hex}"
    snapshot = ExecutionSnapshot(
        engine_call_id=ecid,
        status="completed",
        raw_status="completed",
        terminal=True,
        billable_ready=True,
        engine="fake",
        started_at=datetime.now(UTC) - timedelta(minutes=5),
        ended_at=datetime.now(UTC),
        quality=CallQuality(turns=1, answer_ms_median=1900, reply_ms_median=700),
    )
    return await _upsert_call_row(tenant.tenant_id, tenant.agent_id, snapshot, None), ecid


def _payload(tenant: Tenant, call_id: uuid.UUID, ecid: str) -> dict[str, Any]:
    return {"tenant_id": str(tenant.tenant_id), "call_id": str(call_id), "execution_id": ecid}


async def _stored(tenant: Tenant, call_id: uuid.UUID) -> Any:
    async with tenant_session(tenant.tenant_id) as session:
        return (
            await session.execute(
                text("SELECT engine_timeline FROM calls WHERE id = :id"), {"id": call_id}
            )
        ).scalar_one()


async def test_an_empty_answer_is_retried_then_the_timeline_is_kept_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = await _tenant()
    call_id, ecid = await _call_row(tenant)
    engine = _Engine(None, _TIMELINE)
    monkeypatch.setattr(call_timeline, "get_engine", lambda: engine)

    with pytest.raises(Retry):
        await call_timeline.fetch_call_timeline({"job_try": 1}, _payload(tenant, call_id, ecid))
    assert await _stored(tenant, call_id) is None

    outcome = await call_timeline.fetch_call_timeline(
        {"job_try": 2}, _payload(tenant, call_id, ecid)
    )
    assert outcome == "stored:1"
    assert CallTimeline.model_validate(await _stored(tenant, call_id)) == _TIMELINE

    again = await call_timeline.fetch_call_timeline({"job_try": 1}, _payload(tenant, call_id, ecid))
    assert again == "already_stored" and engine.asked == [ecid, ecid]


async def test_the_last_try_stores_nothing_and_a_refusal_is_not_retried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = await _tenant()
    call_id, ecid = await _call_row(tenant)
    refused = ProblemError(
        kind="dependency",
        code="engine_rejected",
        title="Voice engine rejected the request",
        detail="The voice platform could not complete this operation.",
        failure_stage="CORE_LOGIC",
    )
    engine = _Engine(None, refused)
    monkeypatch.setattr(call_timeline, "get_engine", lambda: engine)

    last = await call_timeline.fetch_call_timeline({"job_try": 3}, _payload(tenant, call_id, ecid))
    assert last == "none_recorded"
    first = await call_timeline.fetch_call_timeline({"job_try": 1}, _payload(tenant, call_id, ecid))
    assert first == "refused:engine_rejected"
    assert await _stored(tenant, call_id) is None


async def test_an_empty_answer_after_the_final_report_is_not_retried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Once Get Call's `quality.turns` is set, a missing timeline never arrives (ThinnestAI,
    28 Oct 2026), so the first empty answer is the last."""
    tenant = await _tenant()
    call_id, ecid = await _call_row(tenant)
    engine = _Engine(None, report_turns=4)
    monkeypatch.setattr(call_timeline, "get_engine", lambda: engine)

    outcome = await call_timeline.fetch_call_timeline(
        {"job_try": 1}, _payload(tenant, call_id, ecid)
    )
    assert outcome == "none_recorded"
    assert await _stored(tenant, call_id) is None


def test_only_a_connected_call_an_agent_took_is_asked_about() -> None:
    def snapshot(**kw: Any) -> ExecutionSnapshot:
        base: dict[str, Any] = {
            "engine_call_id": "x",
            "status": "completed",
            "raw_status": "completed",
            "terminal": True,
            "billable_ready": True,
            "engine": "fake",
        }
        return ExecutionSnapshot(**(base | kw))

    assert call_timeline.timeline_expected(snapshot())
    assert call_timeline.timeline_expected(snapshot(quality=CallQuality(turns=3)))
    assert not call_timeline.timeline_expected(snapshot(quality=CallQuality(turns=0)))
    assert not call_timeline.timeline_expected(snapshot(forwarded=True))
    assert not call_timeline.timeline_expected(snapshot(status="no_answer"))


async def test_the_split_reaches_an_operator_and_never_a_client() -> None:
    tenant = await _tenant()
    call_id, _ = await _call_row(tenant)
    async with tenant_session(tenant.tenant_id) as session:
        await session.execute(
            text("UPDATE calls SET engine_timeline = CAST(:t AS jsonb) WHERE id = :cid"),
            {"t": _TIMELINE.model_dump_json(), "cid": call_id},
        )
        client = await crm_service.get_call(session, call_id)
        operator = await crm_service.get_call(session, call_id, operator=True)

    assert client.timeline is None
    assert client.quality is not None and client.quality.answer_ms_median == 1900
    assert operator.timeline is not None
    (turn,) = operator.timeline
    assert (turn.answer_ms, turn.answer_estimated, turn.model_asked_ms) == (1900, True, -50)


async def test_a_quality_record_from_before_d902_still_reads() -> None:
    """D-901 stored `filler_turns` inside `engine_quality`; the call view ignores it."""
    tenant = await _tenant()
    call_id, _ = await _call_row(tenant)
    async with tenant_session(tenant.tenant_id) as session:
        await session.execute(
            text(
                "UPDATE calls SET engine_quality = engine_quality || '{\"filler_turns\": 2}' "
                "WHERE id = :cid"
            ),
            {"cid": call_id},
        )
        detail = await crm_service.get_call(session, call_id)
    assert detail.quality is not None and detail.quality.reply_ms_median == 700
