"""Whole calls on our own loop (`ENGINE=pipecat`), each driven from the phone company's first word
to the rows and the money it leaves: the session the loop is given, its report, the phone
company's end of the call in either order, the post-call pipeline, and what is metered.

The pieces are proved one by one in `own_call_loop_test`; this file proves they are joined."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx
import pytest
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.engine import reset_engine_cache
from apps.api.engine import voice_records as records
from apps.api.worker import voice_service as service
from apps.workers.storage import recording_key
from sqlalchemy import text
from tests.conftest import FakeS3
from tests.own_call_loop_test import (
    _ENDED,
    Place,
    _asks,
    _comes_in,
    _drops,
    _file,
    _has,
    _path,
    _so_far,
    _turn,
    callback,
    carrier,
    dial,
    hooks,
    ingests,
    loop,
    open_placed,
    place,
    report,
    rings,
)
from tests.own_key_engine_money_test import _attest, clean_prices
from tests.own_loop_fakes import FakeCarrier
from whyb_shared.engine import CONFIDENTIALITY_MARKER, TRUTHFUL_ANSWER_MARKER
from whyb_shared.voice_session import VoiceSession

__all__ = ["carrier", "clean_prices", "hooks", "loop", "place"]

#: What this file attests for a minute of our loop on a Clear voice, and for the phone line.
CLEAR_COST, LINE_COST = Decimal("3.90"), Decimal("0.38")


@pytest.fixture
async def priced(clean_prices: None) -> None:
    await _attest("pipecat", "studio", str(CLEAR_COST))
    await _attest("pipecat", "carrier", str(LINE_COST))


def _select(monkeypatch: pytest.MonkeyPatch, engine: str) -> None:
    """What an operator's switch leaves behind: the engine new work goes to."""
    monkeypatch.setattr(get_settings(), "engine", engine)
    reset_engine_cache()


@pytest.fixture(autouse=True)
def _our_loop_selected(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    _select(monkeypatch, "pipecat")
    yield
    reset_engine_cache()


async def _studio_route(place: Place) -> None:
    async with tenant_session(place.tenant) as session:
        await session.execute(
            text(
                "UPDATE engine_agent_routes SET engine_rate_key = 'studio' "
                "WHERE engine_agent_ref = :ref"
            ),
            {"ref": place.ref},
        )


def _whole(session: dict[str, Any], *, direction: str) -> None:
    """A session the loop can run a call on, with every sentence hard rule 5 and D-674 need."""
    held = VoiceSession.model_validate(
        {key: value for key, value in session.items() if not key.startswith("_")}
    )
    assert held.direction == direction
    assert TRUTHFUL_ANSWER_MARKER in held.system_prompt
    assert CONFIDENTIALITY_MARKER in held.system_prompt
    assert held.first_words.strip()


def _uploaded(s3: FakeS3, handle: str) -> None:
    """What the loop does before it reports a recorded call: the audio is in our store."""
    s3.objects[recording_key(*records.parse_call_ref(handle))] = b"RIFF"


async def _filed(tenant: UUID, handle: str) -> dict[str, Any]:
    async with tenant_session(tenant) as session:
        call = (
            await session.execute(
                text(
                    "SELECT id, status, direction, duration_s, recording_url FROM calls "
                    "WHERE engine_call_id = :e"
                ),
                {"e": handle},
            )
        ).one()
        turns = (
            await session.execute(
                text(
                    "SELECT speaker, text_redacted FROM transcript_turns WHERE call_id = :c "
                    "ORDER BY idx"
                ),
                {"c": call.id},
            )
        ).all()
        usage = (
            await session.execute(
                text("SELECT unit_type, qty, unit_cost_paid FROM usage_events WHERE call_id = :c"),
                {"c": call.id},
            )
        ).all()
    return {
        "call": call,
        "turns": [(speaker, said) for speaker, said in turns],
        "usage": {unit: (qty, paid) for unit, qty, paid in usage},
        "usage_rows": len(usage),
    }


def _metered(filed: dict[str, Any], seconds: int) -> None:
    """The agent's minutes at the attested Clear minute, the line's seconds, and never twice."""
    usage = filed["usage"]
    assert filed["usage_rows"] == len(usage), f"a unit is recorded twice: {usage}"
    qty, paid = usage["platform_min"]
    assert isinstance(qty, Decimal) and isinstance(paid, Decimal)
    # The vendor minute is struck in 30-second steps, rounded up (D-681); `qty` is the minutes.
    steps = Decimal(-(-seconds // 30)) / 2
    assert abs(qty * paid - steps * CLEAR_COST) < Decimal("0.005"), usage
    assert usage["telephony_s"][0] == seconds


async def test_a_caller_is_answered_reported_and_billed_once_whichever_end_comes_first(
    priced: None, place: Place, loop: httpx.AsyncClient, s3: FakeS3
) -> None:
    """Inbound: the phone company says the call is over BEFORE the loop's report arrives."""
    await _studio_route(place)
    opened = await rings(loop, place.e164)
    _whole(opened, direction="inbound")
    handle, carrier_call = opened["engine_call_id"], opened["_carrier_call_id"]

    over = {"CallUUID": carrier_call, "CallStatus": "completed", "Duration": "42"}
    assert await callback(handle, over) == "awaiting_report"
    assert (await records.read_call(handle)).settled_at is None

    _uploaded(s3, handle)
    assert (await report(loop, handle)).status_code == 200
    assert (await report(loop, handle)).status_code == 200
    assert await ingests(handle) == 1
    await _file(handle)
    filed = await _filed(place.tenant, handle)
    call = filed["call"]
    assert (call.status, call.direction, call.duration_s) == ("completed", "inbound", 42)
    assert call.recording_url
    assert [speaker for speaker, _ in filed["turns"]] == ["agent", "caller"]
    assert all(said for _, said in filed["turns"]), "every turn has its redacted text"
    _metered(filed, 42)

    await _file(handle)
    assert await _filed(place.tenant, handle) == filed


async def test_a_placed_call_is_rung_once_reported_and_billed_once(
    priced: None, place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier, s3: FakeS3
) -> None:
    """Outbound: the loop's report arrives BEFORE the phone company's end of the call."""
    await _studio_route(place)
    handle = await dial(place)
    assert await dial(place, call_id=str(records.parse_call_ref(handle)[1])) == handle
    assert len(carrier.dials) == 1
    _whole(await open_placed(loop, handle), direction="outbound")

    _uploaded(s3, handle)
    assert (await report(loop, handle)).status_code == 200
    row = await records.read_call(handle)
    assert row.settled_at is not None and await ingests(handle) == 1
    over = {
        "CallUUID": row.carrier_call_id,
        "CallStatus": "completed",
        "Direction": "outbound",
        "Duration": "42",
    }
    await callback(handle, over)
    assert await ingests(handle) == 1

    await _file(handle)
    filed = await _filed(place.tenant, handle)
    call = filed["call"]
    assert (call.status, call.direction, call.duration_s) == ("completed", "outbound", 42)
    assert len(filed["turns"]) == 2
    _metered(filed, 42)

    await _file(handle)
    assert await _filed(place.tenant, handle) == filed


async def test_a_call_live_when_the_engine_is_switched_is_finished_on_our_loop(
    priced: None,
    place: Place,
    loop: httpx.AsyncClient,
    s3: FakeS3,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The operator moves new work to the backup engine while a caller is still on our loop: the
    call is reported, filed and billed where it ran."""
    await _studio_route(place)
    opened = await rings(loop, place.e164)
    handle, carrier_call = opened["engine_call_id"], opened["_carrier_call_id"]
    _select(monkeypatch, "bolna")

    _uploaded(s3, handle)
    assert (await report(loop, handle)).status_code == 200
    over = {"CallUUID": carrier_call, "CallStatus": "completed", "Duration": "42"}
    await callback(handle, over)
    assert await ingests(handle) == 1
    await _file(handle)
    filed = await _filed(place.tenant, handle)
    assert (filed["call"].status, filed["call"].duration_s) == ("completed", 42)
    assert len(filed["turns"]) == 2
    _metered(filed, 42)


async def test_a_call_whose_line_broke_twice_is_one_call_billed_once_for_all_of_it(
    priced: None,
    place: Place,
    loop: httpx.AsyncClient,
    hooks: httpx.AsyncClient,
    s3: FakeS3,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Three loops had the caller in turn. The client pays for the call once, from its first answer
    to its end, and each part's spend is counted once."""
    await _studio_route(place)
    monkeypatch.setattr(service, "PART_REPORT_WAIT_S", -2.0)
    opened = await _has(loop, place)
    handle, call = opened["engine_call_id"], opened["_carrier_call_id"]
    live = {**_comes_in(place, call), "CallStatus": "in-progress"}
    await _so_far(loop, handle)
    given, _ = await _drops(hooks, loop, _asks("plivo/stream-over"), live)
    await _so_far(loop, handle, part=1, turns=[_turn("agent", "Sorry, the line broke.", 200)])
    given, last = await _drops(hooks, loop, _path(given.findtext("Redirect")), live)
    assert last["part"] == 2

    _uploaded(s3, handle)
    # Its own clock says 42 seconds; the call has lasted as long as the three parts together.
    await report(loop, handle, part=2, end_reason="agent_finished")
    await callback(handle, {"CallUUID": call, **_ENDED})
    assert await ingests(handle) == 1
    await _file(handle)
    filed = await _filed(place.tenant, handle)
    row = await records.read_call(handle)
    assert row.answered_at is not None and row.ended_at is not None
    whole = round((row.ended_at - row.answered_at).total_seconds())
    assert 2 <= whole < 42 and filed["call"].duration_s == whole
    assert [said for _, said in filed["turns"]][:3] == [
        "Namaskaram.",
        "Appointment kavali.",
        "Sorry, the line broke.",
    ]
    _metered(filed, whole)
    await _file(handle)
    assert await _filed(place.tenant, handle) == filed
