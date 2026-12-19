"""What an operator can see of a call after it, and what a call we broke costs the client (D-1144).

Whole calls on our own loop with the fakes of `own_call_loop_test`: the report arrives over HTTP,
the phone company's callback settles it, and the pipeline files it."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx
import pytest
from apps.api.core.alerting import alert_scope
from apps.api.core.logging import MAX_FREE_TEXT, redact_text
from apps.api.core.settings import get_settings
from apps.api.crm import live_calls
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import reset_engine_cache
from apps.api.engine import voice_records as records
from apps.api.engine.pipecat import PipecatEngine, call_ending, report_quality
from apps.api.main import app
from apps.api.ops.reply_times import _call as reply_times_call
from apps.api.worker import voice_service as service
from apps.workers.engine_delivery import awaiting_transcript
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.conftest import FakeS3
from tests.impersonation_grant_test import _make_admin, view_as_headers
from tests.own_call_loop_test import (
    STAFF,
    Place,
    _asks,
    _comes_in,
    _file,
    _give_a_phone,
    _has,
    _so_far,
    make_place,
    callback,
    carrier,
    dial,
    hooks,
    loop,
    open_placed,
    place,
    report,
)
from tests.own_key_engine_money_test import _attest, clean_prices
from whyb_shared.carrier import NOT_TAKEN_MESSAGE
from whyb_shared.events import CallEnding
from whyb_shared.voice_session import (
    SESSIONS_PATH,
    CallReport,
    CallSpend,
    ReportedTurn,
    ToolRun,
    TurnTiming,
)

__all__ = ["carrier", "clean_prices", "hooks", "loop", "place"]


@pytest.fixture(autouse=True)
def _our_loop_selected(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(get_settings(), "engine", "pipecat")
    reset_engine_cache()
    yield
    reset_engine_cache()


def _told(**more: Any) -> CallReport:
    now = datetime.now(UTC)
    return CallReport(
        **{
            "engine_call_id": "pipecat:a:b",
            "carrier_call_id": "c",
            "end_reason": "caller_hung_up",
            "answered_at": now,
            "ended_at": now,
            "prompt_sha256": "",
            **more,
        }
    )


def _catch(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    raised: list[dict[str, Any]] = []
    monkeypatch.setattr(
        service, "alert", lambda stage, code, **kw: raised.append({"code": code, **kw})
    )
    return raised


# --- the log lines -------------------------------------------------------------------------------


def test_a_raised_limit_keeps_a_lines_reason_and_still_masks_a_number() -> None:
    line = f'{{"engine_call_id": "{"x" * 300}", "failed": "speaking", "to": "9876543210"}}'
    assert '"failed"' not in redact_text(line) and len(redact_text(line)) < MAX_FREE_TEXT + 20
    whole = redact_text(line, limit=2000)
    assert '"failed": "speaking"' in whole and "9876543210" not in whole


# --- the alarms ----------------------------------------------------------------------------------


async def test_a_stand_in_for_a_studio_voice_is_alarmed_once_for_each_reason(
    place: Place, loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    raised = _catch(monkeypatch)
    spoke = CallSpend(spoken_characters=10, stand_in_characters=120)
    # A loop from before it told why says nothing; a word nobody knows is not an episode either.
    for why, named in (("quota", "quota"), ("", "unknown"), ("brand_new", "unknown")):
        handle = await dial(place)
        await open_placed(loop, handle)
        await report(loop, handle, spend=spoke, stand_in_why=why)
        heard = [r for r in raised if r["code"] == "voice_stand_in_spoke"][-1]
        assert heard["episode"] == f"voice_stand_in:{named}" and f"({named})" in heard["detail"]
    assert not [r for r in raised if r["code"] == "voice_provider_failed"]


async def test_a_gnani_stand_in_keeps_its_own_alarm_only(
    place: Place, loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    raised = _catch(monkeypatch)
    handle = await dial(place)
    await open_placed(loop, handle)
    row = await records.read_call(handle)
    async with tenant_session(place.tenant) as session:
        facts = row.facts().model_copy(update={"spoken_by": service.GNANI_PROVIDER})
        await records.save_facts(session, facts, row.id)
    await report(loop, handle, spend=CallSpend(stand_in_characters=9), stand_in_why="busy")
    assert "voice_stand_in_spoke" not in [r["code"] for r in raised]


async def test_a_call_our_own_code_broke_names_what_broke(
    place: Place, loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    raised = _catch(monkeypatch)
    for broke, named in (("ValidationError", "ValidationError"), ("", "unknown")):
        handle = await dial(place)
        await open_placed(loop, handle)
        await report(loop, handle, end_reason="provider_failed", broke=broke, turns=[])
        assert [r["episode"] for r in raised][-1] == f"voice_call_broke:{named}"
        assert (await PipecatEngine().get_execution(handle)).problem == "own_key_failed"


async def test_a_call_that_cannot_begin_is_not_sent_to_another_stream(
    place: Place, loop: httpx.AsyncClient, hooks: httpx.AsyncClient
) -> None:
    opened = await _has(loop, place)
    handle, call = opened["engine_call_id"], opened["_carrier_call_id"]
    assert opened["comes_back"] is True
    live = {**_comes_in(place, call), "CallStatus": "in-progress"}
    late = await loop.post(f"{SESSIONS_PATH}/{handle}/cannot-begin", params={"part": 3})
    assert late.status_code == 200, "a process slow to say so must not let go of another's caller"
    assert "<Stream" in (await hooks.post(_asks("plivo/stream-over"), data=live)).text
    said = await loop.post(f"{SESSIONS_PATH}/{handle}/cannot-begin", params={"part": 0})
    assert said.status_code == 200
    with alert_scope() as raised:
        sorry = await hooks.post(_asks("plivo/stream-over"), data=live)
    assert NOT_TAKEN_MESSAGE in sorry.text and "<Stream" not in sorry.text
    assert raised == [], "the report's own alarm names what broke"
    await _give_a_phone(place)
    rung = await hooks.post(_asks("plivo/stream-over"), data=live)
    assert STAFF.lstrip("+") in rung.text


# --- what is kept of the ending ---


def test_an_ending_says_who_spoke_and_what_failed() -> None:
    apology = ReportedTurn(speaker="agent", text="Sorry.", start_ms=0)
    old = call_ending("", _told(turns=[apology]), reported=True)
    assert old is not None and old.agent_spoke is True, "an older loop is read by its turns"
    told = _told(
        end_reason="provider_failed",
        failed_provider="speaking",
        failure_category="quota",
        turns=[apology],
        agent_spoke=False,
        spend=CallSpend(stand_in_characters=4),
    )
    ending = call_ending("provider_failed", told, reported=True)
    assert ending == CallEnding(
        how="provider_failed",
        reported=True,
        failed_part="speaking",
        failure_category="quota",
        agent_spoke=False,
        stood_in="unknown",
    )
    assert ending.unserved
    assert call_ending("loop_unreachable", None, reported=False) == CallEnding(
        how="loop_unreachable"
    )
    assert call_ending("silence", None, reported=True) is None, "the report was cleared since"


def test_lookups_are_counted_by_reply() -> None:
    def ran(name: str, at_ms: int) -> ToolRun:
        return ToolRun(name=name, at_ms=at_ms, answer="{}")

    def turns(knowledge: CallReport) -> int | None:
        quality = report_quality(knowledge)
        assert quality is not None
        return quality.knowledge_turns

    timings = [TurnTiming(turn=n, caller_stopped_ms=ms) for n, ms in enumerate((1000, 5000))]
    twice = [ran("search_knowledge", 1400), ran("search_knowledge", 1900)]
    assert turns(_told(timings=timings, tool_runs=twice, could_look_up=True)) == 1
    both = [*twice, ran("search_knowledge", 5600)]
    assert turns(_told(timings=timings, tool_runs=both)) == 2
    assert turns(_told(timings=timings, could_look_up=True)) == 0
    assert turns(_told(timings=timings)) is None, "a loop from before cannot say it had the tool"


async def test_a_reported_call_nobody_spoke_on_is_not_waited_for(
    place: Place, loop: httpx.AsyncClient
) -> None:
    handle = await dial(place)
    await open_placed(loop, handle)
    await report(loop, handle, turns=[])
    snapshot = await PipecatEngine().get_execution(handle)
    assert snapshot.ending is not None and snapshot.ending.reported
    assert not awaiting_transcript(snapshot)
    assert awaiting_transcript(snapshot.model_copy(update={"ending": None}))


# --- the bill ------------------------------------------------------------------------------------


async def _ledger(tenant: UUID, handle: str) -> tuple[dict[str, tuple[Decimal, Any]], Any]:
    async with tenant_session(tenant) as session:
        call = (
            await session.execute(
                text(
                    "SELECT id, ending, ended_before_agent, duration_s FROM calls "
                    "WHERE engine_call_id = :e"
                ),
                {"e": handle},
            )
        ).one()
        rows = await session.execute(
            text(
                "SELECT unit_type, qty, unit_cost_paid, meta FROM usage_events WHERE call_id = :c"
            ),
            {"c": call.id},
        )
        return {row[0]: (row[1], row[2], row[3]) for row in rows.all()}, call


@pytest.mark.parametrize(
    ("reason", "spoke", "charged_s"),
    [("provider_failed", False, 0), ("provider_failed", True, 42), ("silence", False, 42)],
)
async def test_only_a_fault_before_the_agent_spoke_is_not_charged(
    clean_prices: None,
    place: Place,
    loop: httpx.AsyncClient,
    s3: FakeS3,
    reason: str,
    spoke: bool,
    charged_s: int,
) -> None:
    await _attest("pipecat", "studio", "3.90")
    handle = await dial(place)
    await open_placed(loop, handle)
    turns = [ReportedTurn(speaker="agent", text="Namaskaram.", start_ms=0)] if spoke else []
    await report(loop, handle, end_reason=reason, turns=turns, agent_spoke=spoke, recorded=False)
    await _file(handle)
    usage, call = await _ledger(place.tenant, handle)
    assert usage["telephony_s"][0] == charged_s
    minutes, paid, meta = usage["platform_min"]
    assert minutes > 0 and paid > 0, "what it cost us is recorded whoever pays"
    assert meta.get("unserved", False) is (charged_s == 0)
    assert call.ending["how"] == reason and call.ended_before_agent is False


async def test_a_person_who_left_before_the_agent_spoke_is_marked_so(
    place: Place, loop: httpx.AsyncClient
) -> None:
    handle = await dial(place)
    await open_placed(loop, handle)
    await report(loop, handle, turns=[], agent_spoke=False, recorded=False)
    await _file(handle)
    _, call = await _ledger(place.tenant, handle)
    assert call.ended_before_agent is True and call.ending["how"] == "caller_hung_up"


# --- the screens ---------------------------------------------------------------------------------


async def _as_operator(http: AsyncClient, tenant: UUID) -> dict[str, str]:
    async with tenant_session(tenant) as session:
        slug = await session.scalar(
            text("SELECT slug FROM organizations WHERE id = :t"), {"t": tenant}
        )
    _admin, token = await _make_admin()
    return await view_as_headers(http, token, str(slug))


async def _as_owner(tenant: UUID) -> dict[str, str]:
    from tests.first_run_test import _owner

    return await _owner(tenant)


def _http() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://api")


async def test_an_operator_reads_how_a_call_ended_and_the_client_does_not(
    place: Place, loop: httpx.AsyncClient
) -> None:
    handle = (await _has(loop, place))["engine_call_id"]
    call_id = records.parse_call_ref(handle)[1]
    await report(
        loop,
        handle,
        end_reason="provider_failed",
        failed_provider="speaking",
        failure_category="quota",
        recorded=False,
    )
    row = await records.read_call(handle)
    over = {"CallUUID": row.carrier_call_id, "CallStatus": "completed", "Duration": "55"}
    await callback(handle, over)
    await _file(handle)
    async with _http() as http:
        seen = await http.get(
            f"/v1/calls/{call_id}", headers=await _as_operator(http, place.tenant)
        )
        theirs = await http.get(f"/v1/calls/{call_id}", headers=await _as_owner(place.tenant))
    assert seen.status_code == 200, seen.text
    assert seen.json()["ending"] == {
        "how": "provider_failed",
        "reported": True,
        "reached_our_loop": True,
        "failed_part": "speaking",
        "failure_category": "quota",
        "broke": None,
        "agent_spoke": True,
        "stood_in": None,
        "before_our_loop_s": 13,
        "recording": "none",
        "not_charged": False,
    }
    assert theirs.status_code == 200 and theirs.json()["ending"] is None


async def test_a_call_from_before_its_ending_was_kept_is_read_from_its_record(
    place: Place, loop: httpx.AsyncClient
) -> None:
    handle = (await _has(loop, place))["engine_call_id"]
    call_id = records.parse_call_ref(handle)[1]
    async with _http() as http:
        operator = await _as_operator(http, place.tenant)
        on = await http.get(f"/v1/calls/{call_id}", headers=operator)
        await report(loop, handle, end_reason="silence")
        over = await http.get(f"/v1/calls/{call_id}", headers=operator)
    assert on.json()["ending"] is None, "it has not ended"
    assert over.json()["ending"]["how"] == "silence"
    assert over.json()["ending"]["recording"] == "on_its_way"


async def test_the_words_so_far_are_an_operators_redacted_and_audited(
    place: Place, loop: httpx.AsyncClient
) -> None:
    opened = await _has(loop, place)
    handle = opened["engine_call_id"]
    call_id = records.parse_call_ref(handle)[1]
    path = f"/v1/calls/{call_id}/words-so-far"
    async with _http() as http:
        operator = await _as_operator(http, place.tenant)
        none = await http.get(path, headers=operator)
        await _so_far(
            loop,
            handle,
            turns=[ReportedTurn(speaker="caller", text="Call me on 9876543210.", start_ms=900)],
        )
        said = await http.get(path, headers=operator)
        refused = await http.get(path, headers=await _as_owner(place.tenant))
        absent = await http.get(f"/v1/calls/{uuid.uuid4()}/words-so-far", headers=operator)
        elsewhere = await _as_operator(http, (await make_place()).tenant)
        neighbours = await http.get(path, headers=elsewhere)
        await report(loop, handle)
        over = await http.get(path, headers=operator)
    assert none.json() == {"live": True, "turns": []}
    (turn,) = said.json()["turns"]
    assert (turn["speaker"], turn["start_ms"]) == ("caller", 900)
    assert "9876543210" not in said.text
    assert refused.status_code == absent.status_code == neighbours.status_code == 404
    assert over.json() == {"live": False, "turns": []}
    async with untenanted_session() as session:
        reads = await session.scalar(
            text(
                "SELECT count(*) FROM audit_log WHERE action = 'transcript.read_live' "
                "AND object_id = :c"
            ),
            {"c": str(call_id)},
        )
    assert reads == 3


async def test_a_live_timer_starts_when_the_person_picks_up(
    place: Place, loop: httpx.AsyncClient
) -> None:
    handle = await dial(place)
    call_id = records.parse_call_ref(handle)[1]
    async with tenant_session(place.tenant) as session:
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, status, "
                "created_at, updated_at) VALUES (:id, :t, :a, :e, 'outbound', 'queued', now(), "
                "now())"
            ),
            {"id": call_id, "t": place.tenant, "a": place.agent, "e": handle},
        )
    async with tenant_session(place.tenant) as session:
        (ringing,) = await live_calls.read_live_calls(session, [call_id])
    assert ringing.status_source == "engine" and ringing.started_at is None
    await open_placed(loop, handle)
    async with tenant_session(place.tenant) as session:
        (talking,) = await live_calls.read_live_calls(session, [call_id])
        picked_up = await session.scalar(
            text("SELECT started_at FROM calls WHERE id = :c"), {"c": call_id}
        )
    assert talking.status == "in_progress" and talking.started_at == picked_up is not None


def test_a_slow_reply_is_read_from_the_calls_own_figures() -> None:
    class _Row:
        def __init__(self, answer_max: float | None) -> None:
            self._mapping = {
                **dict.fromkeys(_COLUMNS),
                "scanned_tenant_id": uuid.uuid4(),
                "client_name": "x",
                "client_slug": "x",
                "call_id": uuid.uuid4(),
                "started_at": datetime.now(UTC),
                "slow_reply": False,
                "answer_max": answer_max,
            }

    assert reply_times_call(_Row(7000)).slow_reply is True  # type: ignore[arg-type]
    assert reply_times_call(_Row(5000)).slow_reply is False  # type: ignore[arg-type]
    assert reply_times_call(_Row(None)).slow_reply is False  # type: ignore[arg-type]


_COLUMNS = (
    "first_word",
    "first_word_session",
    "first_word_ready",
    "first_word_voice",
    "connect_s",
    "cold_start",
    "opening_made_ahead",
    "agent_id",
    "agent_name",
    "voice_tier",
    "timeline",
    "voice_settings",
    *(
        f"{part}_{how}"
        for part in ("answer", "reply", "first", "thinking", "speaking", "hearing")
        for how in ("median", "p90", "max")
    ),
    *("turns", "long_silences", "interruptions", "model_errors", "rescues", "knowledge_turns"),
)


def test_a_report_made_of_parts_keeps_what_any_part_said() -> None:
    from apps.api.engine.voice_parts import one_report

    first = _told(agent_spoke=True, stand_in_why="quota", could_look_up=False)
    last = _told(agent_spoke=False, could_look_up=False)
    whole = one_report([first, last])
    assert (whole.agent_spoke, whole.stand_in_why, whole.could_look_up) == (True, "quota", False)
    unsure = one_report([_told(), last])
    assert unsure.agent_spoke is None, "a part from an older loop leaves it open"
