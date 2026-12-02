"""Settling the calls of our own loop: what the phone companies said, and what nobody said
(D-1097).

The loop's report settles an answered call (`api/worker/voice_service.record_report`). These
jobs settle everything else:

* `settle_carrier_event`: one callback. A call nobody picked up ends here. So does one that was
  picked up and never reached the loop, which is an outage and is said so.
* `sweep_voice_calls`: calls whose ending never came. Each is asked of the phone company, and
  an answered one whose loop never reported is closed on the phone company's account of it: the
  minutes are real, only the words are lost.
* `prune_voice_calls`: the sealed half of a call is cleared three days after it settled, and the
  row a month after. By then the client's own call, transcript and recording are the record.

A settled call is handed to the pipeline every engine's calls go through.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Final, cast
from uuid import UUID

from calevate_shared.events import CallStatus
from calevate_shared.voice_session import CarrierName
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.core.alerting import alert
from apps.api.core.logging import get_logger
from apps.api.db.base import uuid7
from apps.api.db.result import rowcount_of
from apps.api.db.session import dialled_number_session, tenant_session, untenanted_session
from apps.api.engine import voice_records as records
from apps.api.engine.carriers import RING_SECONDS, CarrierEvent, carrier, read_event
from apps.api.engine.voice_records import CallFacts, CallRow
from apps.api.reliability.engine_intake_keys import open_delivery
from apps.api.reliability.service import mark_inbox_failed, mark_inbox_processed
from apps.api.worker.voice_service import queue_ingest, record_inbound_call

log = get_logger(__name__)

#: How long the loop's report may take once the phone company says the call is over. The loop
#: puts the recording away first, then tries its report for about five minutes
#: (`apps/voice-worker/voice_worker/api_client.py`).
REPORT_GRACE: Final = timedelta(minutes=10)
#: How long a dial nothing was heard of is left before the phone company is asked.
UNHEARD_AFTER: Final = timedelta(seconds=RING_SECONDS * 4)
#: How long past its own limit a call is left before the phone company is asked.
OVERRUN: Final = timedelta(minutes=5)
#: The longest a call the phone company has no record of stays open.
GIVE_UP_AFTER: Final = timedelta(minutes=15)
SWEEP_CAP: Final = 1000
PRUNE_CAP: Final = 2000
CONTENT_KEPT: Final = timedelta(days=3)
ROW_KEPT: Final = timedelta(days=30)

#: Every minute divisible by two.
SWEEP_MINUTES: Final = set(range(0, 60, 2))
PRUNE_HOUR: Final = 21
PRUNE_MINUTE: Final = 37


# --- one callback ---------------------------------------------------------------------------


def _opened(payload: Mapping[str, Any]) -> dict[str, Any]:
    body = open_delivery(
        payload["delivery"], engine=records.ENGINE, execution_id=str(payload["key_id"])
    )
    fields = json.loads(body)
    return fields if isinstance(fields, dict) else {}


async def settle_carrier_event(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    del ctx
    inbox_row_id = payload.get("inbox_row_id")
    try:
        outcome = await _apply_callback(payload)
    except Exception as exc:
        if inbox_row_id:
            async with untenanted_session() as session:
                await mark_inbox_failed(
                    session, row_id=UUID(str(inbox_row_id)), error=type(exc).__name__
                )
        # Nothing is lost by stopping here: the sweep asks the phone company about every call
        # still open.
        raise
    if inbox_row_id:
        async with untenanted_session() as session:
            await mark_inbox_processed(session, row_id=UUID(str(inbox_row_id)))
    return outcome


async def _apply_callback(payload: Mapping[str, Any]) -> str:
    name = cast("CarrierName", payload["carrier"])
    fields = _opened(payload)
    ref = str(payload.get("ref") or "")
    if payload["kind"] == "person":
        return await _apply_person(ref, fields)
    event = read_event(name, fields)
    if event is None:
        return "unreadable"
    found = records.parse_call_ref(ref) if ref else await records.find_call(event.carrier_call_id)
    if found is None:
        return await _unopened_caller(event) if event.terminal else "unknown"
    return await apply_event(*found, event)


async def _apply_person(ref: str, fields: Mapping[str, Any]) -> str:
    """What became of the person a caller was put through to (`Dial` results,
    `own-loop-findings/2026-12-02/plivo/voice_xml_routing.md`)."""
    if not ref:
        return "unknown"
    tenant_id, call_id = records.parse_call_ref(ref)
    status = str(fields.get("DialStatus") or "").lower() or None
    seconds = str(fields.get("DialBLegDuration") or "")
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE voice_calls SET hand_over_status = COALESCE(:status, hand_over_status), "
                "hand_over_s = COALESCE(:seconds, hand_over_s), updated_at = now() "
                "WHERE id = :id AND handed_over_at IS NOT NULL"
            ),
            {
                "id": call_id,
                "status": status,
                "seconds": int(seconds) if seconds.isdigit() else None,
            },
        )
    return f"person:{status or 'heard'}"


async def apply_event(tenant_id: UUID, call_id: UUID, event: CarrierEvent) -> str:
    """What the phone company says about a call we hold, applied once and never backwards."""
    async with tenant_session(tenant_id) as session:
        row = await records.load_call(session, call_id, lock=True)
        if row is None or row.carrier != event.carrier:
            return "unknown"
        if row.carrier_call_id not in (None, event.carrier_call_id) and row.opened_at is not None:
            return "another_call"
        if not event.terminal:
            await _progress(session, row, event)
            return "progress"
        await session.execute(
            text(
                "UPDATE voice_calls SET carrier_over_at = COALESCE(carrier_over_at, now()), "
                "carrier_call_id = COALESCE(carrier_call_id, :ccid), updated_at = now() "
                "WHERE id = :id"
            ),
            {"id": call_id, "ccid": event.carrier_call_id},
        )
        if row.settled_at is not None:
            return "already_settled"
        if row.opened_at is None:
            await _close_unopened(session, row, event)
            return "closed"
        if row.reported_at is not None:
            # Handed over, and now the person's conversation is over too.
            await _close(session, row, status="completed", cause=row.cause)
            return "closed_after_hand_over"
    # Answered and unreported: the loop's account is on its way, or the sweep takes over.
    return "awaiting_report"


async def _progress(session: AsyncSession, row: CallRow, event: CarrierEvent) -> None:
    if row.over or row.opened_at is not None:
        return
    await session.execute(
        text(
            "UPDATE voice_calls SET carrier_call_id = COALESCE(carrier_call_id, :ccid), "
            "status = 'ringing', updated_at = now() WHERE id = :id AND status = 'queued'"
        ),
        {"id": row.id, "ccid": event.carrier_call_id},
    )


def _alarm_unanswered(row: CallRow) -> None:
    alert(
        "WORKER_TERMINAL",
        "voice_loop_did_not_answer",
        detail="somebody picked up, or rang in, and our call service never took the call: they "
        "heard nothing. Check that it is running and reachable at its address, and that the "
        "phone company can open a connection to it.",
        episode="voice_loop_did_not_answer",
        tenant_id=str(row.tenant_id),
        call_id=str(row.id),
    )


async def _close_unopened(session: AsyncSession, row: CallRow, event: CarrierEvent) -> None:
    """A call the loop never took: nobody picked up, or somebody did and met silence."""
    silent = event.status == "completed"
    if silent:
        _alarm_unanswered(row)
    await _close(
        session,
        row,
        status="failed" if silent else event.status,
        cause="loop_unreachable" if silent else event.cause,
    )


async def _close(
    session: AsyncSession,
    row: CallRow,
    *,
    status: CallStatus,
    cause: str,
    seconds: int | None = None,
    ended_at: datetime | None = None,
) -> None:
    done = await session.execute(
        text(
            "UPDATE voice_calls SET status = :status, cause = :cause, "
            "duration_s = COALESCE(duration_s, :seconds), "
            "ended_at = COALESCE(ended_at, :ended, now()), settled_at = now(), updated_at = now() "
            "WHERE id = :id AND settled_at IS NULL"
        ),
        {
            "id": row.id,
            "status": status,
            "cause": cause[:64],
            "seconds": seconds,
            "ended": ended_at,
        },
    )
    if rowcount_of(done):
        await queue_ingest(session, row)


async def _unopened_caller(event: CarrierEvent) -> str:
    """Somebody rang a client's number and our loop never saw the call. It is recorded, so the
    client sees who rang and can ring back."""
    if event.direction == "outbound" or not event.to_number:
        return "unknown"
    async with dialled_number_session(event.to_number) as session:
        number = (
            await session.execute(
                text(
                    "SELECT n.tenant_id, n.id FROM phone_numbers n "
                    "WHERE n.e164 = :e AND n.released_at IS NULL"
                ),
                {"e": event.to_number},
            )
        ).first()
    if number is None:
        return "unknown"
    tenant_id = UUID(str(number[0]))
    call_id = uuid7()
    async with tenant_session(tenant_id) as session:
        # An account being erased or closed records nothing more (`retention._WITHDRAW_ROUTES_SQL`).
        answerer = (
            await session.execute(
                text(
                    "SELECT COALESCE(l.agent_id, a.id), l.id, "
                    "COALESCE(l.engine_agent_ref, a.engine_agent_ref) FROM phone_numbers n "
                    "JOIN organizations o ON o.id = n.tenant_id AND o.deleted_at IS NULL "
                    "AND o.status <> 'churned' "
                    "LEFT JOIN inbound_lines l ON l.id = n.inbound_line_id "
                    "AND l.archived_at IS NULL AND l.published_at IS NOT NULL "
                    "LEFT JOIN agents a ON a.id = n.agent_id WHERE n.id = :id"
                ),
                {"id": number[1]},
            )
        ).first()
        if answerer is None or not str(answerer[2] or "").startswith(f"{records.ENGINE}:"):
            return "unknown"
        ref = str(answerer[2])
        fresh = await records.insert_call(
            session,
            call_id=call_id,
            tenant_id=tenant_id,
            engine_agent_ref=ref,
            direction="inbound",
            carrier=event.carrier,
            carrier_call_id=event.carrier_call_id,
            status="queued",
            time_limit_s=0,
            facts=CallFacts(person=event.from_number, ours=event.to_number),
        )
        if fresh:
            await record_inbound_call(
                session,
                tenant_id=tenant_id,
                agent_id=UUID(str(answerer[0])),
                line_id=answerer[1],
                ref=ref,
                call_id=call_id,
                person=event.from_number,
                ours=event.to_number,
                carrier_call_id=event.carrier_call_id,
            )
    if not fresh:
        found = await records.find_call(event.carrier_call_id)
        return "unknown" if found is None else await apply_event(*found, event)
    return await apply_event(tenant_id, call_id, event)


# --- what nobody told us --------------------------------------------------------------------


def _due(row: CallRow, now: datetime) -> bool:
    if row.opened_at is None:
        return now - row.created_at >= UNHEARD_AFTER
    if row.handed_over_at is not None and row.carrier_over_at is None:
        return now - row.handed_over_at >= OVERRUN
    if row.carrier_over_at is not None:
        return now - row.carrier_over_at >= REPORT_GRACE
    return now - row.opened_at >= timedelta(seconds=row.time_limit_s) + OVERRUN


async def sweep_voice_calls(ctx: dict[str, Any]) -> str:
    """Every call still open past the time something should have been heard about it."""
    del ctx
    now = datetime.now(UTC)
    wanted = await records.scan_calls("unsettled", since=now, cap=SWEEP_CAP)
    by_tenant: dict[UUID, list[UUID]] = {}
    for tenant_id, call_id in wanted:
        by_tenant.setdefault(tenant_id, []).append(call_id)
    closed = unreached = unreported = 0
    for tenant_id, ids in by_tenant.items():
        for row in await records.load_calls(tenant_id, ids):
            if not _due(row, now):
                continue
            try:
                outcome = await _settle_silent(row, now)
            except Exception as exc:  # one call's phone company must not stop the rest
                unreached += 1
                log.warning(
                    "voice_call_not_settled",
                    extra={"call_id": str(row.id), "error": type(exc).__name__},
                )
                continue
            closed += outcome != "open"
            unreported += outcome == "unreported"
    if unreported:
        alert(
            "WORKER_TERMINAL",
            "voice_report_lost",
            detail=f"{unreported} answered call(s) were never reported by our call service, so "
            "their minutes are recorded and their transcripts are lost. Check whether it "
            "restarted or ran out of memory while calls were live.",
            episode="voice_report_lost",
        )
    if unreached:
        alert(
            "WORKER_DELIVERY",
            "voice_calls_not_settled",
            detail=f"{unreached} open call(s) could not be asked of the phone company; the next "
            "sweep asks again.",
            episode="voice_calls_not_settled",
        )
    return f"closed={closed} unreached={unreached}"


async def _settle_silent(row: CallRow, now: datetime) -> str:
    stated = await carrier(row.carrier).call(row.carrier_call_id) if row.carrier_call_id else None
    if stated is not None and not stated.terminal:
        return "open"
    if stated is None and now - row.created_at < GIVE_UP_AFTER:
        # A dial whose answer was lost: its callback carries our id and may still be coming.
        return "open"
    if row.opened_at is None:
        if stated is not None:
            await apply_event(row.tenant_id, row.id, stated)
            return "closed"
        async with tenant_session(row.tenant_id) as session:
            await _close(session, row, status="failed", cause="never_heard_of")
        return "closed"
    async with tenant_session(row.tenant_id) as session:
        held = await records.load_call(session, row.id, lock=True)
        if held is None or held.settled_at is not None:
            return "closed"
        if held.reported_at is not None:
            await _close(session, held, status="completed", cause=held.cause)
            return "closed"
        seconds = stated.duration_s if stated is not None else None
        ended = stated.ended_at if stated is not None else held.carrier_over_at
        if seconds is None and ended is not None and held.answered_at is not None:
            seconds = max(0, round((ended - held.answered_at).total_seconds()))
        await _close(
            session,
            held,
            status="completed",
            cause="report_lost",
            seconds=seconds or 0,
            ended_at=ended,
        )
    return "unreported"


# --- clearing -------------------------------------------------------------------------------


async def prune_voice_calls(ctx: dict[str, Any]) -> str:
    del ctx
    now = datetime.now(UTC)
    cleared = await _clear(
        "clearable",
        now - CONTENT_KEPT,
        "UPDATE voice_calls SET dial_sealed = NULL, report_sealed = NULL, updated_at = now() "
        "WHERE id = ANY(:ids)",
    )
    gone = await _clear("expired", now - ROW_KEPT, "DELETE FROM voice_calls WHERE id = ANY(:ids)")
    return f"cleared={cleared} deleted={gone}"


async def _clear(wanted: records.Wanted, before: datetime, statement: str) -> int:
    done = 0
    while True:
        batch = await records.scan_calls(wanted, since=before, cap=PRUNE_CAP)
        by_tenant: dict[UUID, list[UUID]] = {}
        for tenant_id, call_id in batch:
            by_tenant.setdefault(tenant_id, []).append(call_id)
        for tenant_id, ids in by_tenant.items():
            async with tenant_session(tenant_id) as session:
                done += rowcount_of(await session.execute(text(statement), {"ids": ids})) or 0
        if len(batch) < PRUNE_CAP:
            return done


__all__ = [
    "CONTENT_KEPT",
    "PRUNE_HOUR",
    "PRUNE_MINUTE",
    "REPORT_GRACE",
    "ROW_KEPT",
    "SWEEP_MINUTES",
    "apply_event",
    "prune_voice_calls",
    "settle_carrier_event",
    "sweep_voice_calls",
]
