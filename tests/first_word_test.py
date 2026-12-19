"""What passed before the agent's first word: from the loop's report and the phone company's
address to the call's quality and the admin's report (D-1145)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any

import httpx
import pytest
from apps.api.engine import voice_records as records
from apps.api.engine.pipecat import call_document, report_quality, snapshot_of
from apps.api.engine.voice_parts import one_report
from apps.api.ops.reply_times import build_report, first_word_times
from apps.api.reliability import call_claims
from apps.api.reliability.call_claims import inbound_claim
from tests.lead_columns_test import _tenant
from tests.own_call_loop_test import CALLER, Place, _signed, carrier, loop, place, report, rings
from tests.own_loop_fakes import a_report
from tests.reply_times_test import _call, _fake, _quality, _report
from whyb_shared.events import CallQuality
from whyb_shared.voice_session import SESSIONS_PATH, FirstWord

__all__ = ["carrier", "loop", "place"]

FIRST = FirstWord(process_ms=4_000, asked_ms=10, opened_ms=310, ready_ms=350, first_sound_ms=900)


async def _ended(loop: httpx.AsyncClient, handle: str, first: FirstWord | None) -> CallQuality:
    answered = await report(loop, handle, first_word=first)
    assert answered.status_code == 200, answered.text
    quality = snapshot_of(call_document(await records.read_call(handle))).quality
    assert quality is not None
    return quality


async def test_a_cold_start_is_kept_with_the_call(
    place: Place, loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    call = f"in-{uuid.uuid4()}"
    now = call_claims.time.time
    with monkeypatch.context() as earlier:
        earlier.setattr(call_claims.time, "time", lambda: now() - 14)
        claim = inbound_claim(call, from_number=CALLER, to_number=place.e164)
    opened = await loop.post(f"{SESSIONS_PATH}/open", json=_signed(claim, call))
    quality = await _ended(loop, opened.json()["engine_call_id"], FIRST)
    assert quality.connect_s is not None and 14 <= quality.connect_s <= 30
    assert quality.cold_start == 1
    assert quality.first_word_ms == 900
    assert (quality.first_word_session_ms, quality.first_word_ready_ms) == (300, 40)
    assert quality.first_word_voice_ms == 550


async def test_a_copy_that_was_waiting_is_no_cold_start(
    place: Place, loop: httpx.AsyncClient
) -> None:
    handle = (await rings(loop, place.e164))["engine_call_id"]
    quality = await _ended(loop, handle, FIRST.model_copy(update={"process_ms": 3_600_000}))
    assert quality.cold_start == 0


async def test_a_loop_that_does_not_time_it_leaves_it_empty(
    place: Place, loop: httpx.AsyncClient
) -> None:
    handle = (await rings(loop, place.e164))["engine_call_id"]
    row = await records.read_call(handle)
    told = a_report(row).model_dump(mode="json")
    del told["first_word"]
    answered = await loop.post(f"{SESSIONS_PATH}/{handle}/end", json=told)
    assert answered.status_code == 200
    quality = snapshot_of(call_document(await records.read_call(handle))).quality
    assert quality is None or quality.first_word_ms is None


def _quality_of(**change: Any) -> CallQuality:
    told = a_report(_Row(), first_word=FIRST.model_copy(update=change), timings=[])  # type: ignore[arg-type]
    quality = report_quality(told, connect_s=1)
    assert quality is not None
    return quality


class _Row:
    ref = "pipecat:t:c"
    carrier_call_id = "c"
    prompt_sha256 = "0" * 64
    answered_at = opened_at = None


def test_an_opening_held_for_the_person_says_nothing_of_our_first_word() -> None:
    held = _quality_of(held=True)
    assert held.first_word_ms is None and held.first_word_voice_ms is None
    assert held.first_word_session_ms == 300
    assert _quality_of(made_ahead=True).opening_made_ahead == 1


def test_the_call_keeps_its_first_parts_first_word() -> None:
    first = a_report(_Row(), first_word=FIRST)  # type: ignore[arg-type]
    last = a_report(_Row()).model_copy(update={"ended_at": first.ended_at.replace(year=2099)})  # type: ignore[arg-type]
    assert one_report([last, first]).first_word == FIRST


def test_the_window_is_summed_up_and_a_cold_start_is_counted() -> None:
    calls = [
        replace(
            _fake(n, answer_p90=None),
            first_word=600.0 + 100 * n,
            first_word_session=200.0 + n,
            first_word_ready=40.0,
            first_word_voice=300.0,
            connect_s=12.0 if n == 9 else 1.0,
            cold_start=n == 9,
            opening_made_ahead=n < 4,
        )
        for n in range(10)
    ]
    held = replace(calls[0], first_word=None, first_word_voice=None, connect_s=None)
    times = first_word_times([*calls, held, _fake(99, answer_p90=900.0)])
    assert times is not None
    assert (times.calls_timed, times.calls_connect_timed) == (10, 10)
    assert times.typical_ms == 1050 and times.worst_ms == 1500
    assert times.slow_ms == pytest.approx(1410)
    assert (times.cold_starts, times.cold_start_worst_s) == (1, 12)
    assert (times.connect_typical_s, times.connect_worst_s) == (1, 12)
    assert times.openings_made_ahead == 5
    assert first_word_times([_fake(1, answer_p90=900.0)]) is None
    report = build_report(calls, days=1, typical_target_ms=1600, slow_target_ms=2200, complete=True)
    assert report.first_word is not None


async def test_the_report_reads_it_from_the_stored_calls() -> None:
    tenant = await _tenant()
    before = (await _report()).first_word
    counted = before.cold_starts if before else 0
    timed = _quality(1000, 1500).model_copy(
        update={
            "first_word_ms": 900,
            "first_word_session_ms": 300,
            "connect_s": 11,
            "cold_start": 1,
            "opening_made_ahead": 0,
        }
    )
    await _call(tenant, timed)
    after = (await _report()).first_word
    assert after is not None and after.cold_starts == counted + 1
    assert after.cold_start_worst_s is not None and after.cold_start_worst_s >= 11
