"""What a finished call leaves behind when something about it came late or not at all
(3 Dec 2026). Each test failed on the code before its fix."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from apps.api.actions import in_call
from apps.api.actions.execution import CallFacts, ExecutionResult, caller_of_call
from apps.api.analytics import service as analytics
from apps.api.core.queue import WORKER_MAX_TRIES
from apps.api.crm import service as crm_service
from apps.api.crm.performance import performance
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.engine import get_engine
from apps.api.integrations import events as integration_events
from apps.api.integrations import service as integrations
from apps.api.main import app
from apps.workers import call_translation, client_actions, extraction_reread, pipeline
from apps.workers.call_language import LanguagePass
from apps.workers.storage import StorageUnavailableError
from arq import Retry
from calevate_shared.engine import ExecutionSnapshot
from calevate_shared.events import TranscriptTurn
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.extraction_reread_test import _failed_call, _payload
from tests.journey_audit_2026_11_10_e2_test import _BUSINESS, _GIVEN, _publish
from tests.lead_ingest_test import SECRET as INGEST_SECRET
from tests.lead_ingest_test import _tenant_with_ingest
from tests.pipeline_audit_test import _completed_call, _outbox_rows, _run_pipeline, _stub_storage
from tests.postcall_crm_events_test import (
    BROWSING,
    READY,
    give_agent_outcomes,
    on_a_line,
    reads_as,
    subscribe,
)

_stub_storage = _stub_storage


async def _set(tenant_id: UUID, sql: str, **params: Any) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(text(sql), params)


async def _rows(tenant_id: UUID, sql: str, **params: Any) -> list[Any]:
    async with tenant_session(tenant_id) as session:
        return list((await session.execute(text(sql), params)).all())


# --- a recording that never came ---------------------------------------------------------


async def test_a_call_whose_recording_never_comes_still_finishes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, execution_id, call_id = await _completed_call("norecording")
    await subscribe(tenant_id, ["call.completed"])

    async def _no_audio(**_kw: Any) -> str:
        raise StorageUnavailableError("recording fetch failed")

    monkeypatch.setattr(pipeline, "copy_recording", _no_audio)
    payload = {
        "tenant_id": str(tenant_id),
        "call_id": str(call_id),
        "engine": "fake",
        "execution_id": execution_id,
    }
    with pytest.raises(StorageUnavailableError):
        await pipeline.run_post_call_pipeline({"job_try": 1}, payload)
    assert not await _outbox_rows("run_after_call_actions", {"call_id": str(call_id)})

    assert await pipeline.run_post_call_pipeline({"job_try": WORKER_MAX_TRIES}, payload) == "ok"

    assert len(await _outbox_rows("run_after_call_actions", {"call_id": str(call_id)})) == 1
    assert len(await _outbox_rows("follow_up_call_ended", {"call_id": str(call_id)})) == 1
    assert await _outbox_rows("deliver_outbound_webhook", {"event": "call.completed"})
    assert [r[0] for r in await _rows(tenant_id, "SELECT recording_url FROM calls")] == [None]


# --- a fuller transcript after the first one --------------------------------------------


def _read(execution_id: str, *lines: tuple[str, str]) -> ExecutionSnapshot:
    return ExecutionSnapshot(
        engine_call_id=execution_id,
        direction="inbound",
        status="completed",
        raw_status="completed",
        terminal=True,
        billable_ready=True,
        transcript=[
            TranscriptTurn(call_id=execution_id, idx=i, speaker=who, text=said)  # type: ignore[arg-type]
            for i, (who, said) in enumerate(lines)
        ],
    )


async def test_the_english_under_a_line_goes_when_the_line_is_replaced() -> None:
    tenant_id, execution_id, call_id = await _completed_call("lateenglish")
    first = _read(execution_id, ("agent", "sare andi"), ("caller", "repu randi"))
    await pipeline._persist_transcript(tenant_id, call_id, first)
    await _set(
        tenant_id,
        "UPDATE transcript_turns SET text_en = 'EN ' || text_redacted WHERE call_id = :c",
        c=call_id,
    )
    await _set(
        tenant_id,
        "UPDATE calls SET translation_state = 'ready', summary_local = 'short', "
        "summary_language = 'te-IN' WHERE id = :c",
        c=call_id,
    )
    held = "SELECT idx, text_en FROM transcript_turns WHERE call_id = :c ORDER BY idx"
    state = "SELECT translation_state, summary_local FROM calls WHERE id = :c"

    await pipeline._persist_transcript(tenant_id, call_id, first)
    assert [r[1] for r in await _rows(tenant_id, held, c=call_id)] == [
        "EN sare andi",
        "EN repu randi",
    ], "the same words keep their English"
    assert tuple((await _rows(tenant_id, state, c=call_id))[0]) == ("ready", "short")

    whole = _read(
        execution_id, ("agent", "namaskaram"), ("caller", "repu randi"), ("agent", "sare andi")
    )
    await pipeline._persist_transcript(tenant_id, call_id, whole)
    assert [tuple(r) for r in await _rows(tenant_id, held, c=call_id)] == [
        (0, None),
        (1, "EN repu randi"),
        (2, None),
    ]
    assert tuple((await _rows(tenant_id, state, c=call_id))[0]) == ("pending", None)


async def test_a_translation_is_not_written_beside_words_that_changed_meanwhile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, execution_id, call_id = await _completed_call("translaterace")
    await pipeline._persist_transcript(
        tenant_id, call_id, _read(execution_id, ("caller", "నాకు రేపు కావాలి"), ("agent", "సరే అండి"))
    )

    async def _slow(**kw: Any) -> LanguagePass:
        await pipeline._persist_transcript(
            tenant_id, call_id, _read(execution_id, ("agent", "నమస్కారం"), ("agent", "సరే అండి"))
        )
        return LanguagePass(turns_en={idx: f"English {idx}" for idx, _body in kw["turns"]})

    monkeypatch.setattr(call_translation.call_language, "run_language_pass", _slow)
    monkeypatch.setattr(
        call_translation, "get_settings", lambda: SimpleNamespace(sarvam_api_key="x")
    )
    await call_translation.translate_call(tenant_id, call_id, feature="call_language")
    english = await _rows(
        tenant_id,
        "SELECT text_en FROM transcript_turns WHERE call_id = :c ORDER BY idx",
        c=call_id,
    )
    assert [r[0] for r in english] == [None, "English 1"]


async def test_a_change_to_our_own_calls_record_is_asked_for_again_while_a_run_is_going(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _going(*_a: Any, **_kw: Any) -> str:
        return pipeline.PIPELINE_DEDUPED

    monkeypatch.setattr(pipeline, "_ingest_stages", _going)
    ours = {"engine": "fake", "execution_id": "x", "source": pipeline.VOICE_CALL_SOURCE}
    with pytest.raises(Retry):
        await pipeline.ingest_engine_event({"job_try": 1}, ours)
    assert await pipeline.ingest_engine_event({"job_try": WORKER_MAX_TRIES}, ours) == (
        pipeline.PIPELINE_DEDUPED
    )
    hosted = {"engine": "fake", "execution_id": "x"}
    assert await pipeline.ingest_engine_event({"job_try": 1}, hosted) == pipeline.PIPELINE_DEDUPED


_FEED = "SELECT event_type FROM integration_events WHERE call_id = :c ORDER BY created_at, id"


async def test_the_feed_names_a_finished_call_once_and_says_when_its_result_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An account with no endpoint reads the feed, and a second run told it twice."""
    tenant_id, execution_id, call_id = await _completed_call("feedonce")
    await _run_pipeline(tenant_id, call_id, execution_id)
    await _run_pipeline(tenant_id, call_id, execution_id)
    calls = [r[0] for r in await _rows(tenant_id, _FEED, c=call_id) if r[0].startswith("call.c")]
    assert calls == ["call.completed"]

    await _set(tenant_id, "DELETE FROM call_extractions WHERE call_id = :c", c=call_id)
    await on_a_line(tenant_id, call_id)
    await give_agent_outcomes(tenant_id, [READY, BROWSING])
    reads_as(monkeypatch, "ready_to_buy")
    tell = integrations.enqueue_call_update

    async def _dies(*_a: Any, **_kw: Any) -> int:
        raise RuntimeError("the worker went away")

    monkeypatch.setattr(integrations, "enqueue_call_update", _dies)
    with pytest.raises(Retry):
        await _run_pipeline(tenant_id, call_id, execution_id)
    monkeypatch.setattr(integrations, "enqueue_call_update", tell)
    # The new result was stored by the run that died, and is still told by the next one.
    await _run_pipeline(tenant_id, call_id, execution_id)
    await _run_pipeline(tenant_id, call_id, execution_id)
    told = [r[0] for r in await _rows(tenant_id, _FEED, c=call_id)]
    assert told.count("call.completed") == 1
    assert told.count("call.updated") == 1

    # An endpoint added since is still sent the call when the poller asks for it.
    await subscribe(tenant_id, ["call.completed"])
    await _run_pipeline(tenant_id, call_id, execution_id)
    sent = await _outbox_rows(
        "deliver_outbound_webhook", {"event": "call.completed", "data": {"call_id": str(call_id)}}
    )
    assert [m["event_id"] for m in sent] == [str(integrations.call_completed_event_id(call_id))]


# --- after-call actions of a call whose reading failed ----------------------------------


def _tool(name: str, *params: dict[str, Any]) -> Any:
    return SimpleNamespace(
        id=uuid7(),
        name=name,
        kind="whatsapp",
        enabled=True,
        trigger="after_call",
        params=list(params),
    )


_STATIC = {"name": "link", "source": "static", "value": "https://x.example"}
_ASKED = {"name": "day", "source": "ai", "description": "the day they want"}


def _runs(monkeypatch: pytest.MonkeyPatch, tools: list[Any]) -> list[tuple[str, CallFacts, Any]]:
    ran: list[tuple[str, CallFacts, Any]] = []

    async def _enabled(_s: Any, **_kw: Any) -> bool:
        return True

    async def _tools(_s: Any, **_kw: Any) -> list[Any]:
        return tools

    async def _execute(_s: Any, *, tool: Any, received: Any, call: Any, **_kw: Any) -> Any:
        ran.append((tool.name, call, received))
        return ExecutionResult(ok=True, payload={}, status="delivered")

    monkeypatch.setattr(client_actions, "actions_enabled", _enabled)
    monkeypatch.setattr(client_actions, "list_tools", _tools)
    monkeypatch.setattr(client_actions, "execute_action", _execute)
    return ran


async def test_an_action_that_carries_the_details_waits_for_the_reading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, call_id = await _failed_call("actionwaits", monkeypatch)
    ran = _runs(monkeypatch, [_tool("thanks", _STATIC), _tool("details", _STATIC, _ASKED)])

    await client_actions.run_after_call_actions({}, _payload(tenant_id, call_id))
    assert [name for name, *_ in ran] == ["thanks"]

    reads_as(monkeypatch, "ready_to_buy")
    await extraction_reread.reread_call_extraction({}, _payload(tenant_id, call_id))
    [again] = await _outbox_rows("run_after_call_actions", {"call_id": str(call_id), "read": True})
    assert len(await _outbox_rows("follow_up_call_ended", {"call_id": str(call_id)})) == 2
    await client_actions.run_after_call_actions({}, again)
    assert [name for name, *_ in ran] == ["thanks", "details"], "each once"


async def test_the_last_failed_reading_lets_the_waiting_actions_go(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, call_id = await _failed_call("actiongoes", monkeypatch)
    ran = _runs(monkeypatch, [_tool("details", _ASKED)])
    await _set(
        tenant_id,
        "UPDATE call_extractions SET reread_attempts = :n WHERE call_id = :c",
        n=extraction_reread.REREAD_MAX_ATTEMPTS - 1,
        c=call_id,
    )
    assert await extraction_reread.reread_call_extraction({}, _payload(tenant_id, call_id)) == (
        "still_failed"
    )
    [again] = await _outbox_rows("run_after_call_actions", {"call_id": str(call_id), "read": True})
    await client_actions.run_after_call_actions({}, again)
    assert [name for name, *_ in ran] == ["details"]


# --- a forwarded call that showed the business's own number (D-746) ---------------------


async def _forwarded(label: str, *, given: str | None) -> tuple[UUID, UUID, str]:
    tenant_id, execution_id, call_id = await _completed_call(label, caller=_BUSINESS)
    await _publish(tenant_id)
    if given is not None:
        lead_id = uuid7()
        await _set(
            tenant_id,
            "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, source, status, data, "
            "created_at, updated_at) SELECT :id, tenant_id, agent_id, :p, 'inbound_call', 'new', "
            "'{}'::jsonb, now(), now() FROM calls WHERE id = :c",
            id=lead_id,
            p=given,
            c=call_id,
        )
        await _set(tenant_id, "UPDATE calls SET lead_id = :l WHERE id = :c", l=lead_id, c=call_id)
    return tenant_id, call_id, execution_id


async def test_a_background_save_is_never_filed_under_the_businesss_own_number() -> None:
    tenant_id, _call_id, execution_id = await _forwarded("hiddenlive", given=None)
    async with tenant_session(tenant_id) as session:
        facts = await caller_of_call(session, engine_call_id=execution_id)
    assert facts is not None and facts.caller_e164 is None


async def test_an_after_call_action_reaches_the_number_the_caller_gave(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, call_id, execution_id = await _forwarded("hiddenafter", given=_GIVEN)
    await _set(tenant_id, "UPDATE calls SET caller_id_hidden = true WHERE id = :c", c=call_id)
    ran = _runs(monkeypatch, [_tool("thanks", _STATIC)])
    await client_actions.run_after_call_actions({}, _payload(tenant_id, call_id))
    assert [call.caller_e164 for _name, call, _ in ran] == [_GIVEN]
    async with tenant_session(tenant_id) as session:
        facts = await caller_of_call(session, engine_call_id=execution_id)
    assert facts is not None and facts.caller_e164 == _GIVEN


@pytest.mark.parametrize(("given", "phone"), [(_GIVEN, _GIVEN), (None, None)])
async def test_a_missed_forwarded_call_names_the_caller_or_nobody(
    given: str | None, phone: str | None
) -> None:
    tenant_id, call_id, _ = await _forwarded("hiddenmissed", given=given)
    await _set(
        tenant_id,
        "UPDATE calls SET caller_id_hidden = true, status = 'no_answer' WHERE id = :c",
        c=call_id,
    )
    async with tenant_session(tenant_id) as session:
        await integration_events.emit_call_ended_unreached(
            session, tenant_id=tenant_id, call_id=call_id, lead_id=None
        )
    told = await _rows(
        tenant_id,
        "SELECT data ->> 'phone' FROM integration_events WHERE call_id = :c "
        "AND event_type = 'call.inbound_missed'",
        c=call_id,
    )
    assert [r[0] for r in told] == [phone]


async def test_our_own_forwarding_check_runs_no_action_and_is_no_missed_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, call_id, _ = await _forwarded("fwdcheck", given=None)
    line = (await _rows(tenant_id, "SELECT id FROM forwarded_lines"))[0][0]
    test_id = uuid7()
    await _set(
        tenant_id,
        "INSERT INTO forwarding_tests (id, tenant_id, line_id, status, placed_at, "
        "window_ends_at) VALUES (:i, :t, :l, 'ringing', now(), now())",
        i=test_id,
        t=tenant_id,
        l=line,
    )
    await _set(
        tenant_id,
        "UPDATE calls SET forwarding_test_id = :i, status = 'no_answer' WHERE id = :c",
        i=test_id,
        c=call_id,
    )
    ran = _runs(monkeypatch, [_tool("thanks", _STATIC)])
    assert await client_actions.run_after_call_actions({}, _payload(tenant_id, call_id)) == (
        "forwarding_test"
    )
    assert ran == []
    async with tenant_session(tenant_id) as session:
        assert not await integration_events.emit_call_ended_unreached(
            session, tenant_id=tenant_id, call_id=call_id, lead_id=None
        )
    assert not [
        r for r in await _rows(tenant_id, _FEED, c=call_id) if r[0] == "call.inbound_missed"
    ]


async def test_the_caller_is_not_told_a_crm_save_is_noted_when_there_is_no_number(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, _execution, _call = await _completed_call("crmnonumber")
    queued: list[Any] = []

    async def _live(_s: Any, **_kw: Any) -> Any:
        return SimpleNamespace(id=uuid7(), kind="crm", config={})

    async def _enqueue(*args: Any, **_kw: Any) -> str:
        queued.append(args)
        return "queued"

    monkeypatch.setattr(in_call, "in_call_tool", _live)
    monkeypatch.setattr(in_call, "enqueue", _enqueue)
    answer = await in_call._run_in_call_action(
        tenant_id=tenant_id,
        agent_id=uuid7(),
        name="save_to_crm",
        args={},
        call=CallFacts(call_ref="x", caller_e164=None, direction="inbound"),
    )
    assert answer.status == "no_caller_number"
    assert answer.say == in_call.NOT_AVAILABLE_SAY
    assert queued == []


async def test_a_paying_accounts_test_call_is_marked_as_one() -> None:
    """The list's "test calls" filter hides it, so the row and the page must say it is one."""
    tenant_id, _execution, call_id = await _completed_call("paidtest")
    await _set(tenant_id, "UPDATE calls SET paid_test_call = true WHERE id = :c", c=call_id)
    async with tenant_session(tenant_id) as session:
        detail = await crm_service.get_call(session, call_id)
        page = await crm_service.list_calls(session)
    assert detail.test_call
    assert [call.test_call for call in page if call.id == call_id] == [True]


async def test_a_form_filled_again_is_a_change_to_the_lead_not_a_new_one() -> None:
    tenant_id, _agent, webhook_id = await _tenant_with_ingest()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as http:
        for name in ("Ravi", "Ravi Kumar"):
            sent = await http.post(
                f"/hooks/v1/ingest/{webhook_id}",
                # Too late to ring them on it, so this is about the lead alone.
                json={
                    "phone_number": "9876501212",
                    "full_name": name,
                    "submitted_at": "2026-01-01T09:00:00Z",
                },
                headers={"X-Ingest-Secret": INGEST_SECRET},
            )
            assert sent.status_code < 300, sent.text
            await _set(tenant_id, "UPDATE leads SET status = 'hot'")
    told = await _rows(
        tenant_id,
        "SELECT event_type, data ->> 'status' FROM integration_events "
        "WHERE event_type LIKE 'lead.%' ORDER BY created_at, id",
    )
    assert [tuple(r) for r in told] == [("lead.created", "new"), ("lead.updated", "hot")]


async def test_a_reread_that_died_part_way_is_finished_by_its_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, call_id = await _failed_call(
        "rereaddies", monkeypatch, events=["call.completed", "call.updated"]
    )
    reads_as(monkeypatch, "ready_to_buy")
    tell = integrations.enqueue_call_update

    async def _dies(*_a: Any, **_kw: Any) -> int:
        raise RuntimeError("the worker went away")

    monkeypatch.setattr(integrations, "enqueue_call_update", _dies)
    with pytest.raises(Retry):
        await extraction_reread.reread_call_extraction({"job_try": 1}, _payload(tenant_id, call_id))
    monkeypatch.setattr(integrations, "enqueue_call_update", tell)
    assert (
        await extraction_reread.reread_call_extraction({"job_try": 2}, _payload(tenant_id, call_id))
        == "reread"
    )
    told = [r[0] for r in await _rows(tenant_id, _FEED, c=call_id)]
    assert told.count("call.updated") == 1
    assert await _outbox_rows("run_after_call_actions", {"call_id": str(call_id), "read": True})


# --- our own forwarding check is nobody's call --------------------------------------------


async def test_a_forwarding_check_is_in_no_list_or_count_and_nobody_is_told_of_it() -> None:
    tenant_id, execution_id, call_id = await _completed_call("checkhidden", caller=_BUSINESS)
    await _publish(tenant_id)
    await subscribe(tenant_id, ["call.completed"])
    line = (await _rows(tenant_id, "SELECT id FROM forwarded_lines"))[0][0]
    await _set(
        tenant_id,
        "INSERT INTO forwarding_tests (id, tenant_id, line_id, status, placed_at, "
        "window_ends_at) SELECT :i, :t, :l, 'ringing', COALESCE(started_at, now()) "
        "- interval '1 minute', now() + interval '5 minutes' FROM calls WHERE id = :c",
        i=uuid7(),
        t=tenant_id,
        l=line,
        c=call_id,
    )
    await _run_pipeline(tenant_id, call_id, execution_id)
    await _set(
        tenant_id,
        "UPDATE calls SET ended_at = now() - interval '20 minutes' WHERE id = :c",
        c=call_id,
    )
    marked = await _rows(
        tenant_id, "SELECT forwarding_test_id IS NOT NULL, crm_notified_at FROM calls"
    )
    assert [tuple(r) for r in marked] == [(True, None)]
    assert await _rows(tenant_id, _FEED, c=call_id) == []
    snapshot = await get_engine().get_execution(execution_id)
    assert await pipeline._pipeline_settled("fake", snapshot) == "settled", (
        "a check that was never to be sent is not a pipeline that did not finish"
    )
    async with tenant_session(tenant_id) as session:
        assert await crm_service.list_calls(session) == []
        assert (await crm_service.dashboard(session)).calls_7d == 0
        assert (await performance(session))["funnel"]["calls"] == 0
        window = analytics.resolve_window(days=7, to=None)
        line_out = await analytics.timeline(session, window=window, agent_id=None, test_calls=True)
        assert line_out.calls == 0
