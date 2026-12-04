"""A call-back booked on a call can be cancelled or moved, and the call then says so: its
outcome, its next step, whether it may be called back now, and nothing books it again."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from apps.api.callbacks import on_call
from apps.api.callbacks import service as callbacks
from apps.api.core.errors import ProblemError
from apps.api.crm import service as crm
from apps.api.crm import swipe
from apps.api.db.session import tenant_session
from apps.api.integrations import service as integrations
from apps.workers import pipeline, reading_truth
from apps.workers.after_call_callbacks import book_requested_callback
from apps.workers.reading_truth import BookedFacts, callback_words, checked_next_step
from calevate_shared.extraction import ExtractionOutput
from sqlalchemy import text
from tests.pipeline_audit_test import _completed_call, _run_pipeline
from tests.pipeline_audit_test import _stub_storage as _stub_storage

PHONE = "+919800000001"
AT = datetime(2031, 12, 5, 8, 3, tzinfo=UTC)


async def _booked_call(
    key: str, *, next_step: str | None = None, by: str = "business"
) -> tuple[uuid.UUID, str, uuid.UUID, uuid.UUID]:
    """A finished call the reading booked a call back on, with the words it stored."""
    tenant_id, execution_id, call_id = await _completed_call(key)
    async with tenant_session(tenant_id) as session:
        agent_id = (
            await session.execute(text("SELECT agent_id FROM calls WHERE id = :c"), {"c": call_id})
        ).scalar_one()
        booked = await callbacks.book(
            session,
            callback_id=uuid.uuid4(),
            tenant_id=tenant_id,
            agent_id=agent_id,
            source_call_id=call_id,
            source_execution_id=f"{callbacks.AFTER_CALL_DEFAULT_PREFIX}{call_id}",
            lead_id=None,
            phone_e164=PHONE,
            requested_at=AT,
            booked_at=datetime.now(UTC),
            note=None,
            language=None,
        )
        assert booked is not None
        await session.execute(
            text(
                "UPDATE calls SET status = 'completed', ended_at = now() - interval '1 hour', "
                "outcome_tag = 'call_back_booked', next_step = :step, next_step_by = :by, "
                "callback_requested = true WHERE id = :c"
            ),
            {"c": call_id, "step": next_step or f"{callback_words(AT)}.", "by": by},
        )
    return tenant_id, execution_id, call_id, booked[0]


async def _says(tenant_id: uuid.UUID, call_id: uuid.UUID) -> tuple[str | None, ...]:
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text("SELECT outcome_tag, next_step, next_step_by FROM calls WHERE id = :c"),
                {"c": call_id},
            )
        ).one()
    return tuple(row)


async def _change(
    tenant_id: uuid.UUID, callback_id: uuid.UUID, change: str, at: datetime | None = None
) -> str:
    async with tenant_session(tenant_id) as session:
        out = await swipe.change_callback(
            session,
            tenant_id=tenant_id,
            callback_id=callback_id,
            change=change,  # type: ignore[arg-type]
            at=at,
        )
    return out.status


async def test_cancelling_one_takes_the_promise_off_the_call() -> None:
    tenant_id, _, call_id, callback_id = await _booked_call("cb_cancel")
    assert await _change(tenant_id, callback_id, "cancel") == "cancelled"
    assert await _says(tenant_id, call_id) == ("answered", None, "nobody")
    assert await _change(tenant_id, callback_id, "cancel") == "not_waiting"


async def test_another_step_the_reading_left_is_kept_and_needs_the_business() -> None:
    tenant_id, _, call_id, callback_id = await _booked_call(
        "cb_other_step", next_step="Send the price list."
    )
    await _change(tenant_id, callback_id, "cancel")
    assert await _says(tenant_id, call_id) == ("needs_you", "Send the price list.", "business")


async def test_a_call_a_person_took_reads_transferred_again() -> None:
    tenant_id, execution_id, call_id, callback_id = await _booked_call("cb_taken")
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO handoff_attempts (id, tenant_id, agent_id, source_execution_id, "
                "source_call_id, destination_e164, started_at, reason, summary, outcome, "
                "settled_at) SELECT :id, tenant_id, agent_id, :ex, id, '+919800000009', now(), "
                "'asked', 'asked', 'connected', now() FROM calls WHERE id = :c"
            ),
            {"id": uuid.uuid4(), "ex": execution_id, "c": call_id},
        )
    await _change(tenant_id, callback_id, "cancel")
    assert (await _says(tenant_id, call_id))[0] == "transferred"


async def test_moving_one_moves_the_time_the_next_step_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def allowed(*_: object, **__: object) -> None:
        return None

    monkeypatch.setattr(swipe, "standing_refusal", allowed)
    tenant_id, _, call_id, callback_id = await _booked_call(
        "cb_move", next_step=f"{callback_words(AT)}, about the visit."
    )
    # Midnight, noon and a one-digit day are where two ways of writing a time part company.
    for later in (
        datetime(2031, 12, 8, 6, 30, tzinfo=UTC),
        datetime(2031, 12, 31, 18, 35, tzinfo=UTC),
    ):
        assert await _change(tenant_id, callback_id, "move", later) == "moved"
        assert await _says(tenant_id, call_id) == (
            "call_back_booked",
            f"{callback_words(later)}, about the visit.",
            "business",
        )


async def test_a_number_that_may_not_be_called_takes_the_promise_off_too() -> None:
    tenant_id, _, call_id, _ = await _booked_call("cb_dnc")
    async with tenant_session(tenant_id) as session:
        stopped = await callbacks.cancel_for_phones(
            session, phones=[PHONE], reason="This number is on the do-not-call list."
        )
    assert stopped == 1
    assert await _says(tenant_id, call_id) == ("answered", None, "nobody")


async def test_a_second_live_call_back_keeps_the_call_booked() -> None:
    tenant_id, execution_id, call_id, callback_id = await _booked_call("cb_two")
    later = AT + timedelta(days=1)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO scheduled_callbacks (id, tenant_id, agent_id, source_call_id, "
                "source_execution_id, phone_e164, requested_at, booked_at) "
                "SELECT :id, tenant_id, agent_id, id, :ex, :phone, :at, now() "
                "FROM calls WHERE id = :c"
            ),
            {"id": uuid.uuid4(), "ex": execution_id, "phone": PHONE, "at": later, "c": call_id},
        )
    await _change(tenant_id, callback_id, "cancel")
    assert await _says(tenant_id, call_id) == (
        "call_back_booked",
        f"{callback_words(later)}.",
        "business",
    )


async def test_reading_the_call_again_neither_books_it_nor_asks_the_owner_for_it() -> None:
    tenant_id, execution_id, call_id, callback_id = await _booked_call("cb_reread")
    await _change(tenant_id, callback_id, "cancel")
    async with tenant_session(tenant_id) as session:
        agent_id = (
            await session.execute(text("SELECT agent_id FROM calls WHERE id = :c"), {"c": call_id})
        ).scalar_one()
        again = await book_requested_callback(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            call_id=call_id,
            engine_call_id=execution_id,
            phone_e164=PHONE,
            call_at=datetime.now(UTC),
            extraction=ExtractionOutput(callback_requested=True, next_step_by="business"),
            opted_out=False,
        )
        facts = await reading_truth.load_booked_facts(session, tenant_id, call_id)
    assert again is None
    assert facts == BookedFacts(callback_called_off=True)
    assert checked_next_step("Call them back when they have time.", facts) is None
    assert checked_next_step("Send the price list.", facts) == "Send the price list."

    await _run_pipeline(tenant_id, call_id, execution_id)
    tag, step, _ = await _says(tenant_id, call_id)
    assert tag not in ("call_back_booked", "needs_you")
    assert not (step or "").startswith(on_call.BOOKED_WORDS)


async def test_a_cancelled_one_no_longer_stops_a_call_back_now() -> None:
    tenant_id, _, call_id, callback_id = await _booked_call("cb_now")
    async with tenant_session(tenant_id) as session:
        with pytest.raises(ProblemError, match="already booked"):
            await crm._refuse_when_call_back_booked(session, call_id)
    await _change(tenant_id, callback_id, "cancel")
    async with tenant_session(tenant_id) as session:
        assert await crm._refuse_when_call_back_booked(session, call_id) is True


@pytest.mark.parametrize(
    ("step", "purpose"),
    [
        ("Call them back when they have time.", ""),
        ("Call them back once they are home.", ""),
        ("Call them back when they have time to finish the set-up.", ", to finish the set-up"),
        ("Call them back tomorrow evening.", ""),
        ("Call them back on Monday about the visit.", ", about the visit"),
    ],
)
def test_a_time_said_as_a_clause_is_not_what_the_call_back_is_for(step: str, purpose: str) -> None:
    facts = BookedFacts(callback_at=AT, callback_booked=True)
    assert checked_next_step(step, facts) == f"{callback_words(AT)}{purpose}."


def test_the_outcome_facts_name_the_call_off() -> None:
    assert reading_truth.CALLED_OFF_SQL in pipeline._OUTCOME_FACTS_SQL


async def _told(tenant_id: uuid.UUID, call_id: uuid.UUID) -> list[tuple[str, dict[str, Any]]]:
    async with tenant_session(tenant_id) as session:
        rows = await session.execute(
            text(
                "SELECT event_type, data FROM integration_events WHERE call_id = :c "
                "AND event_type IN ('call.completed', 'call.updated') ORDER BY txid, created_at"
            ),
            {"c": call_id},
        )
        return [(str(r[0]), dict(r[1])) for r in rows.all()]


async def test_a_system_told_of_the_booking_hears_when_it_is_called_off() -> None:
    tenant_id, _, call_id, callback_id = await _booked_call("cb_crm")
    first = {
        "call_id": str(call_id),
        "outcome": "call_back_booked",
        "business_outcome": "interested",
        "summary": "Asked for a call back.",
    }
    async with tenant_session(tenant_id) as session:
        await integrations.enqueue_event(
            session, tenant_id=tenant_id, event="call.completed", data=first
        )
    async with tenant_session(tenant_id) as session:
        # The outcome is unchanged, so there is nothing to tell.
        await on_call.restate(session, [callback_id])
    assert len(await _told(tenant_id, call_id)) == 1
    await _change(tenant_id, callback_id, "cancel")
    assert await _told(tenant_id, call_id) == [
        ("call.completed", first),
        ("call.updated", {**first, "outcome": "answered"}),
    ]


async def test_a_system_never_told_of_the_call_hears_nothing_of_its_call_back() -> None:
    tenant_id, _, call_id, callback_id = await _booked_call("cb_untold")
    await _change(tenant_id, callback_id, "cancel")
    assert await _told(tenant_id, call_id) == []


async def test_one_called_off_while_the_call_is_being_read_is_not_told_as_booked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, execution_id, call_id, callback_id = await _booked_call("cb_midway")
    later_stage = pipeline._record_business_outcome

    async def called_off_first(*args: Any, **kw: Any) -> Any:
        assert (await _says(tenant_id, call_id))[0] == "call_back_booked"
        await _change(tenant_id, callback_id, "cancel")
        return await later_stage(*args, **kw)

    monkeypatch.setattr(pipeline, "_record_business_outcome", called_off_first)
    await _run_pipeline(tenant_id, call_id, execution_id)
    stored = (await _says(tenant_id, call_id))[0]
    assert stored != "call_back_booked"
    assert [data["outcome"] for _, data in await _told(tenant_id, call_id)] == [stored]
