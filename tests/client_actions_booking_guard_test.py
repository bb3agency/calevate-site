"""A booking or a sheet row is made once per call, and two calls cannot take one slot.

No database: the calendar and the sheet are `httpx.MockTransport`s and Redis is a small fake
that keeps `SET NX` leases.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from apps.api.actions import calendar as gcal
from apps.api.actions import execution
from apps.api.actions.credentials import ResolvedCredential
from apps.api.actions.execution import CallFacts
from apps.api.actions.schema import CalendarConfig, PreparedRequest, SheetColumn, SheetsConfig
from apps.api.actions.service import LoadedTool
from apps.api.integrations import egress_guard
from apps.workers import client_actions
from whyb_shared.calling_window import IST

CALLER = "+919876500011"
CAL = "frontdesk@example.com"


class _FakeRedis:
    def __init__(self) -> None:
        self.held: dict[str, str] = {}

    async def set(self, key: str, value: str, *, nx: bool = False, ex: int = 0) -> bool:
        if nx and key in self.held:
            return False
        self.held[key] = value
        return True

    async def eval(self, _script: str, _n: int, key: str, token: str) -> int:
        if self.held.get(key) == token:
            del self.held[key]
            return 1
        return 0


@pytest.fixture
def redis(monkeypatch: pytest.MonkeyPatch) -> _FakeRedis:
    fake = _FakeRedis()
    monkeypatch.setattr(execution, "get_redis", lambda: fake)
    return fake


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _public(host: str, port: int) -> tuple[str, ...]:
        return ("142.250.183.10",)

    monkeypatch.setattr(egress_guard, "resolve_addresses", _public)


@pytest.fixture
def connected(monkeypatch: pytest.MonkeyPatch) -> uuid.UUID:
    """A Google connection whose access token is already minted, so no refresh is asked."""
    credential_id = uuid.uuid4()

    async def _resolve(session: Any, *, tenant_id: Any, credential_id: Any) -> ResolvedCredential:
        return ResolvedCredential(
            kind="google_calendar", secret="refresh", non_secret={}, version=1
        )

    async def _english(session: Any, agent_id: Any) -> str:
        return "en"

    monkeypatch.setattr(execution, "resolve_credential", _resolve)
    monkeypatch.setattr(execution, "_agent_language", _english)
    execution.reset_access_cache()
    execution._ACCESS[(str(credential_id), 1)] = ("at", time.monotonic() + 3000, {})
    return credential_id


def _booking_tool(credential_id: uuid.UUID) -> LoadedTool:
    return LoadedTool(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        agent_id=uuid.uuid4(),
        kind="calendar",
        provider="google",
        name="book_visit",
        description="Book a visit.",
        pre_call_message=None,
        trigger="during_call",
        enabled=True,
        credential_id=credential_id,
        config=CalendarConfig(
            operation="book", calendar_id=CAL, start_param="start", duration_min=30
        ).model_dump(),
        params=[{"name": "start", "source": "ai", "description": "When"}],
    )


def _tomorrow_at_ten() -> datetime:
    day = (datetime.now(UTC) + timedelta(days=1)).astimezone(IST).date()
    return datetime(day.year, day.month, day.day, 10, 0, tzinfo=IST)


async def _book(tool: LoadedTool, handler: Any, start: str, call_ref: str = "pc-1") -> Any:
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        return await execution.execute_action(
            object(),  # type: ignore[arg-type]
            tool=tool,
            received={"start": start},
            source="in_call",
            client=client,
            audit=False,
            call=CallFacts(call_ref=call_ref, caller_e164=CALLER, direction="inbound"),
        )


def test_a_bookings_event_id_is_fixed_by_the_call_and_slot_and_is_valid_for_google() -> None:
    tool_id, start = uuid.uuid4(), _tomorrow_at_ten()
    end = start + timedelta(minutes=30)
    made = gcal.booking_event_id(tool_id, "pc-1", start, end)
    # events/insert: base32hex characters (a-v, 0-9), 5 to 1024 long.
    assert re.fullmatch(r"[0-9a-v]{5,1024}", made)
    assert made == gcal.booking_event_id(tool_id, "pc-1", start.astimezone(UTC), end)
    assert made != gcal.booking_event_id(tool_id, "pc-2", start, end)


async def test_asking_again_on_the_call_finds_its_own_booking_not_a_taken_slot(
    redis: _FakeRedis, connected: uuid.UUID
) -> None:
    """FAILS IF: the slot this call already booked reads as taken by someone else."""
    tool = _booking_tool(connected)
    start = _tomorrow_at_ten()
    inserted: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/freeBusy"):
            busy = [
                {"start": e["start"]["dateTime"], "end": e["end"]["dateTime"]} for e in inserted
            ]
            return httpx.Response(200, json={"calendars": {CAL: {"busy": busy}}})
        if request.method == "POST":
            inserted.append(json.loads(request.content))
            return httpx.Response(200, json={"id": inserted[-1]["id"]})
        wanted = request.url.path.rsplit("/", 1)[1]
        mine = [e for e in inserted if e["id"] == wanted]
        return httpx.Response(200 if mine else 404, json={"status": "confirmed"} if mine else {})

    first = await _book(tool, handler, start.strftime("%Y-%m-%dT%H:%M"))
    again = await _book(tool, handler, start.isoformat())
    assert first.status == again.status == "booked"
    assert len(inserted) == 1
    assert first.payload["event_id"] == again.payload["event_id"] == inserted[0]["id"]
    assert inserted[0]["start"]["timeZone"] == "Asia/Kolkata"


async def test_an_insert_that_landed_before_its_answer_was_lost_is_not_made_twice(
    redis: _FakeRedis, connected: uuid.UUID
) -> None:
    tool = _booking_tool(connected)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/freeBusy"):
            return httpx.Response(200, json={"calendars": {CAL: {"busy": []}}})
        if request.method == "POST":
            return httpx.Response(409, json={"error": {"errors": [{"reason": "duplicate"}]}})
        return httpx.Response(200, json={"status": "confirmed"})

    assert (await _book(tool, handler, _tomorrow_at_ten().isoformat())).status == "booked"


async def test_an_id_left_by_a_deleted_booking_is_not_reported_as_booked(
    redis: _FakeRedis, connected: uuid.UUID
) -> None:
    tool = _booking_tool(connected)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/freeBusy"):
            return httpx.Response(200, json={"calendars": {CAL: {"busy": []}}})
        if request.method == "POST":
            return httpx.Response(409, json={})
        return httpx.Response(200, json={"status": "cancelled"})

    assert (await _book(tool, handler, _tomorrow_at_ten().isoformat())).status == "booking_failed"


async def test_a_slot_another_caller_holds_is_still_taken(
    redis: _FakeRedis, connected: uuid.UUID
) -> None:
    tool = _booking_tool(connected)
    start = _tomorrow_at_ten()
    posted: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/freeBusy"):
            busy = [{"start": start.isoformat(), "end": (start + timedelta(hours=1)).isoformat()}]
            return httpx.Response(200, json={"calendars": {CAL: {"busy": busy}}})
        if request.method == "POST":
            posted.append(request.url.path)
        return httpx.Response(404, json={})

    assert (await _book(tool, handler, start.isoformat())).status == "slot_taken"
    assert posted == []


async def test_a_booking_waits_for_another_on_the_same_calendar_and_then_gives_up(
    redis: _FakeRedis, connected: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: two calls can read one slot free at once and both be booked into it."""
    monkeypatch.setattr(execution, "CALENDAR_LEASE_WAIT_S", 0.0)
    tool = _booking_tool(connected)
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(200, json={"calendars": {CAL: {"busy": []}}, "id": "x"})

    async with execution._lease(f"calendar:{tool.tenant_id}:{CAL}", ttl_s=15) as held:
        assert held is True
        result = await _book(tool, handler, _tomorrow_at_ten().isoformat())
    assert result.status == "calendar_busy"
    assert asked == []
    # Once the first booking lets go, the calendar is free to book again.
    assert (await _book(tool, handler, _tomorrow_at_ten().isoformat())).status == "booked"
    assert redis.held == {}


async def test_a_booking_still_runs_when_redis_cannot_answer(
    connected: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Down:
        async def set(self, *a: Any, **k: Any) -> bool:
            raise ConnectionError("down")

    monkeypatch.setattr(execution, "get_redis", lambda: _Down())

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"calendars": {CAL: {"busy": []}}, "id": "x"})

    assert (
        await _book(_booking_tool(connected), handler, _tomorrow_at_ten().isoformat())
    ).status == "booked"


# --- sheets --------------------------------------------------------------------------

_RECORD = SheetsConfig(
    operation="record",
    spreadsheet_id="a" * 44,
    worksheet="Calls",
    columns=[SheetColumn(header="Plan", param="plan")],
)


async def test_a_call_column_past_the_cap_is_refused_not_appended_twice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FAILS IF: an unreadable call column reads as empty and the call gets a second row."""
    monkeypatch.setattr(execution, "MAX_SHEET_BYTES", 1024)
    refs = [[f"call-{uuid.uuid4()}"] for _ in range(200)]
    posted: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            posted.append(request.url.path)
            return httpx.Response(200, json={})
        if request.url.path.endswith("1:1"):
            return httpx.Response(200, json={"values": [["WHYB Voice call", "Plan"]]})
        return httpx.Response(200, json={"values": [["WHYB Voice call"], *refs]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await execution._sheet_record(
            _RECORD,
            values={"plan": "Gold"},
            token="t",
            client=client,
            call=CallFacts(call_ref=refs[-1][0], caller_e164=CALLER),
        )
    assert result.status == "sheet_too_large"
    assert posted == []


async def test_a_second_save_of_the_same_calls_row_waits_its_turn(
    redis: _FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _token(session: Any, tool: Any, client: Any) -> str:
        return "t"

    monkeypatch.setattr(execution, "_sheets_token", _token)
    tool = LoadedTool(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        agent_id=uuid.uuid4(),
        kind="sheets",
        provider="google",
        name="save_call",
        description="Save the call.",
        pre_call_message=None,
        trigger="during_call",
        enabled=True,
        credential_id=uuid.uuid4(),
        config=_RECORD.model_dump(),
        params=[{"name": "plan", "source": "ai", "description": "Plan"}],
    )
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(200, json={})

    async with (
        execution._lease("sheet:" + "a" * 44 + ":Calls:pc-9", ttl_s=60),
        httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client,
    ):
        result = await execution.execute_action(
            object(),  # type: ignore[arg-type]
            tool=tool,
            received={"plan": "Gold"},
            source="background",
            client=client,
            audit=False,
            call=CallFacts(call_ref="pc-9", caller_e164=CALLER),
        )
    assert result.status == "sheet_busy"
    assert asked == []
    # The background job tries it again rather than give up.
    assert client_actions._transient(result.status, result.payload)


async def test_a_refused_access_token_is_not_used_again() -> None:
    """FAILS IF: a token revoked before it expired keeps being sent until the cache drops it."""
    execution.reset_access_cache()
    execution._ACCESS[("c1", 1)] = ("revoked", time.monotonic() + 3000, {})
    execution._ACCESS[("c2", 1)] = ("other", time.monotonic() + 3000, {})
    transport = httpx.MockTransport(lambda _r: httpx.Response(401, json={}))
    async with httpx.AsyncClient(transport=transport) as client:
        await execution._send(
            gcal.build_get_event(calendar_id=CAL, event_id="abcde", access_token="revoked"),
            client=client,
        )
    assert ("c1", 1) not in execution._ACCESS
    assert ("c2", 1) in execution._ACCESS


async def test_a_calendar_that_cannot_be_read_books_nothing(
    redis: _FakeRedis, connected: uuid.UUID
) -> None:
    posted: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and not request.url.path.endswith("/freeBusy"):
            posted.append(request.url.path)
        return httpx.Response(403, json={})

    result = await _book(_booking_tool(connected), handler, _tomorrow_at_ten().isoformat())
    assert result.status == "calendar_error"
    assert posted == []
    assert redis.held == {}


async def test_a_lease_redis_could_not_free_expires_on_its_own(
    redis: _FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _gone(*_a: Any) -> int:
        raise ConnectionError("gone")

    monkeypatch.setattr(redis, "eval", _gone)
    async with execution._lease("x", ttl_s=5) as held:
        assert held is True
    assert len(redis.held) == 1


async def test_a_refusal_without_a_token_drops_nothing() -> None:
    execution.reset_access_cache()
    execution._ACCESS[("c1", 1)] = ("kept", time.monotonic() + 3000, {})
    transport = httpx.MockTransport(lambda _r: httpx.Response(401, json={}))
    async with httpx.AsyncClient(transport=transport) as client:
        await execution._send(
            PreparedRequest(method="GET", url="https://api.shop.example/orders"),
            client=client,
        )
    assert ("c1", 1) in execution._ACCESS


def test_a_busy_calendar_is_asked_again_not_answered_from_memory() -> None:
    from apps.api.actions import in_call
    from apps.api.reliability import in_call_once

    said = in_call.say_for(execution.ExecutionResult(ok=False, payload={}, status="calendar_busy"))
    assert "call this once more" in said
    assert "calendar_busy" in in_call_once.NOT_DONE
