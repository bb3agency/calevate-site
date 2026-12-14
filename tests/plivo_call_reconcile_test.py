"""Plivo's calls against ours (`workers/carrier_reconcile`, `engine/plivo_calls`): the live calls
nothing of ours explains are hung up, late queued dials are cancelled, and yesterday's records are
matched to our calls."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, cast
from uuid import UUID

import httpx
import pytest
from apps.api.core.alerting import alert_scope
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.engine import carriers, plivo_calls
from apps.api.engine import voice_records as records
from apps.api.engine.carriers import PlivoCarrier
from apps.api.engine.voice_records import CallFacts
from apps.workers import carrier_reconcile as recon
from apps.workers import voice_calls
from calevate_shared.calling_window import IST
from calevate_shared.config import Settings
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist
from tests.own_loop_fakes import LOOP_SETTINGS

NOWHERE_A, NOWHERE_B = "+14155550100", "+14155550101"
# Fresh for each test (`_fresh_numbers`): calls other tests left open share the database, and a
# number shared with an open call makes a live call a leg of it.
PERSON = STAFF = STRANGER = ""
# Plivo's ids carry it, so each test's calls are its own: they are unique in `voice_calls`.
SFX = ""


def _digits(e164: str) -> str:
    return e164.lstrip("+")


def _ours() -> str:
    return f"+9180{uuid.uuid4().int % 10**8:08d}"


@pytest.fixture(autouse=True)
def _fresh_numbers(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("PERSON", "STAFF", "STRANGER"):
        monkeypatch.setitem(globals(), name, f"+9198{uuid.uuid4().int % 10**8:08d}")
    monkeypatch.setitem(globals(), "SFX", f"-{uuid.uuid4().hex[:8]}")


def _named(call_id: str) -> str:
    return f"{call_id}{SFX}" if call_id else call_id


@dataclass
class Plivo:
    """Plivo's call lists, as one test sets them."""

    live: list[str] = field(default_factory=list)
    queued: list[str] = field(default_factory=list)
    details: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    records: list[dict[str, Any]] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    sent: list[httpx.Request] = field(default_factory=list)
    broken: set[str] = field(default_factory=set)
    #: Calls that ended before our hang-up reached them.
    over: set[str] = field(default_factory=set)
    #: Client sub-accounts (D-1126), each with its own lists, reached under its own Auth ID.
    subs: dict[str, Plivo] = field(default_factory=dict)

    def answer(self, request: httpx.Request) -> httpx.Response:
        for sub, lists in self.subs.items():
            if f"/Account/{sub}/" in request.url.path:
                return lists._answer(request, account=sub)
        return self._answer(request)

    def _answer(self, request: httpx.Request, account: str = "MATEST") -> httpx.Response:
        path = request.url.path.split(f"/Account/{account}", 1)[1].replace(SFX, "")
        if path.startswith("/Subaccount/") and account == "MATEST":
            return self._subaccount(path.removeprefix("/Subaccount/").strip("/"))
        self.sent.append(request)
        status = request.url.params.get("status", "")
        if any(part in path for part in self.broken) or status in self.broken:
            return httpx.Response(500, json={})
        if request.method == "DELETE":
            if any(call_id in path for call_id in self.over):
                return httpx.Response(404, json={})
            self.deleted.append(path)
            return httpx.Response(204)
        if path == "/Call/" and status in ("live", "queued"):
            ids = self.live if status == "live" else self.queued
            offset = int(request.url.params.get("offset", 0))
            listed = [_named(i) for i in ids[offset : offset + 20]]
            return httpx.Response(200, json={"calls": listed})
        if path == "/Call/":
            offset = int(request.url.params.get("offset", 0))
            rows = [
                {
                    **row,
                    "call_uuid": _named(row["call_uuid"]),
                    "parent_call_uuid": _named(row.get("parent_call_uuid") or ""),
                }
                for row in self.records[offset : offset + 20]
            ]
            meta = {"total_count": len(self.records), "offset": offset, "limit": 20}
            return httpx.Response(200, json={"objects": rows, "meta": meta})
        if path.startswith("/Number/"):
            return httpx.Response(200, json={"subaccount": None, "application": None})
        call_id = path.removeprefix("/Call/").rstrip("/")
        found = self.details.get((call_id, status))
        return httpx.Response(200, json=found) if found else httpx.Response(404, json={})

    def _subaccount(self, sub: str) -> httpx.Response:
        rows = [
            {"auth_id": s, "auth_token": f"token-{s}", "name": f"calevate-{s}", "enabled": True}
            for s in self.subs
        ]
        if not sub:
            return httpx.Response(200, json={"objects": rows, "meta": {"total_count": len(rows)}})
        found = next((r for r in rows if r["auth_id"] == sub), None)
        return httpx.Response(200, json=found) if found else httpx.Response(404, json={})

    def live_call(self, call_id: str, frm: str, to: str, direction: str = "outbound") -> None:
        self.live.append(call_id)
        self.details[(call_id, "live")] = {
            "call_uuid": call_id,
            "direction": direction,
            "from": _digits(frm),
            "to": _digits(to),
            "call_status": "in-progress",
        }

    def queued_call(self, call_id: str, frm: str = "", to: str = "", **more: Any) -> None:
        self.queued.append(call_id)
        self.details[(call_id, "queued")] = {
            "call_uuid": call_id,
            "from": _digits(frm),
            "to": _digits(to),
            **more,
        }


@pytest.fixture
async def plivo(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Plivo]:
    for name, value in LOOP_SETTINGS.items():
        monkeypatch.setattr(get_settings(), name, value)
    for name in ("plivo_orphan_hang_up", "plivo_orphan_grace_minutes", "plivo_queued_max_minutes"):
        monkeypatch.setattr(get_settings(), name, Settings.model_fields[name].default)
    stand_in = Plivo()
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(stand_in.answer), base_url="https://plivo.test"
    )
    before = dict(carriers._CARRIERS)
    carriers.install_carrier(PlivoCarrier(client))
    redis = get_redis()
    for key in [k async for k in redis.scan_iter("calevate:plivo:*")]:
        await redis.delete(key)
    yield stand_in
    carriers._CARRIERS.clear()
    carriers._CARRIERS.update(before)
    await client.aclose()


@dataclass(frozen=True, slots=True)
class Business:
    tenant: UUID
    number: str


async def _business(engine_ref: str = "pipecat:plivo:{digits}") -> Business:
    created = await create_org_with_receptionist(
        name="Reconcile Stores",
        slug=f"recon-{uuid.uuid4().hex[:8]}",
        vertical_template="retail",
        billing_email=None,
        created_by=None,
    )
    tenant, number = UUID(str(created["id"])), _ours()
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "INSERT INTO phone_numbers (id, tenant_id, e164, series, dlt_status, direction, "
                "engine_number_ref, created_at, updated_at) VALUES (:id, :tid, :e, '140', "
                "'registered', 'inbound', :ref, now(), now())"
            ),
            {
                "id": uuid7(),
                "tid": tenant,
                "e": number,
                "ref": engine_ref.format(digits=_digits(number)),
            },
        )
    return Business(tenant, number)


@pytest.fixture
async def shop(plivo: Plivo) -> Business:
    return await _business()


async def _call(
    shop: Business,
    carrier_call_id: str | None,
    *,
    direction: str = "outbound",
    person: str | None = None,
    sql: str = "",
    facts: CallFacts | None = None,
) -> UUID:
    call_id = uuid7()
    async with tenant_session(shop.tenant) as session:
        await records.insert_call(
            session,
            call_id=call_id,
            tenant_id=shop.tenant,
            engine_agent_ref=f"pipecat:{shop.tenant}:agent",
            direction=direction,  # type: ignore[arg-type]
            carrier="plivo",
            carrier_call_id=_named(carrier_call_id) if carrier_call_id else None,
            status="ringing",
            time_limit_s=600,
            facts=facts or CallFacts(person=person or PERSON, ours=shop.number),
        )
        if sql:
            await session.execute(
                text(f"UPDATE voice_calls SET {sql} WHERE id = :id"), {"id": call_id}
            )
    return call_id


async def _row(shop: Business, call_id: UUID) -> records.CallRow:
    rows = await records.load_calls(shop.tenant, [call_id])
    return rows[0]


async def _seen(call_id: str, ago: timedelta) -> None:
    at = datetime.now(UTC) - ago
    await cast(
        "Awaitable[int]",
        get_redis().hset(recon.LIVE_SEEN_KEY, _named(call_id), str(at.timestamp())),
    )


def _plivo_alarms(raised: list[str]) -> list[str]:
    """Ours only: the shared 5xx counter may also raise `engine_error_spike` on a broken read."""
    return [code for code in raised if code.startswith("plivo_")]


SETTLED = "status = 'completed', settled_at = now() - interval '{m} minutes'"


# --- the lists ------------------------------------------------------------------------------


def _list_client(answer: Callable[[httpx.Request], httpx.Response]) -> PlivoCarrier:
    return PlivoCarrier(
        httpx.AsyncClient(transport=httpx.MockTransport(answer), base_url="https://plivo.test")
    )


async def test_a_live_list_is_paged_once_through_and_stops_when_offset_is_ignored(
    plivo: Plivo,
) -> None:
    plivo.live = [f"c-{n}" for n in range(45)]
    line = carriers.carrier("plivo")
    assert isinstance(line, PlivoCarrier)
    assert await plivo_calls.listed_call_ids(line, "live") == [_named(i) for i in plivo.live]
    assert [r.url.params["offset"] for r in plivo.sent] == ["0", "20", "40"]

    same = [f"c-{n}" for n in range(20)]
    stuck = _list_client(lambda request: httpx.Response(200, json={"calls": same}))
    assert await plivo_calls.listed_call_ids(stuck, "queued") == same
    empty = _list_client(lambda request: httpx.Response(404, json={}))
    assert await plivo_calls.listed_call_ids(empty, "live") == []

    def endless(request: httpx.Request) -> httpx.Response:
        at = int(request.url.params["offset"])
        return httpx.Response(200, json={"calls": [f"e-{at + n}" for n in range(20)]})

    stopped = await plivo_calls.listed_call_ids(_list_client(endless), "live")
    assert len(stopped) == plivo_calls.MOST_PAGES * plivo_calls.PAGE


async def test_one_call_is_read_in_our_words_and_none_once_gone(plivo: Plivo) -> None:
    plivo.live_call("c-1", STAFF, PERSON, direction="inbound")
    plivo.queued_call("q-1", STAFF, PERSON, request_uuid="r-1", direction="outbound")
    line = carriers.carrier("plivo")
    assert isinstance(line, PlivoCarrier)
    live = await plivo_calls.live_call(line, "c-1")
    assert live == plivo_calls.LiveCall("c-1", "inbound", STAFF, PERSON)
    queued = await plivo_calls.queued_call(line, "q-1")
    assert queued == plivo_calls.QueuedCall("q-1", "r-1", "outbound", STAFF, PERSON)
    assert await plivo_calls.live_call(line, "gone") is None
    assert await plivo_calls.queued_call(line, "gone") is None
    with pytest.raises(ValueError):
        await plivo_calls.live_call(line, "")


async def test_records_are_asked_for_a_wider_span_and_read_with_their_own_offset(
    plivo: Plivo,
) -> None:
    plivo.records = [
        {
            "call_uuid": f"c-{n}",
            "call_direction": "outbound",
            "from_number": _digits(STAFF),
            "to_number": _digits(PERSON),
            "initiation_time": "2026-12-10 10:00:00+05:30",
            "end_time": "2026-12-10 10:01:00+05:30",
            "answer_time": "2026-12-10 10:00:05+05:30" if n % 2 else "",
            "call_duration": 0,
            "parent_call_uuid": None,
        }
        for n in range(21)
    ]
    plivo.records[-1] = {"call_uuid": "bare", "end_time": "2026-12-10 10:01:00", "call_duration": 3}
    line = carriers.carrier("plivo")
    assert isinstance(line, PlivoCarrier)
    start = datetime(2026, 12, 10, tzinfo=IST)
    first, more = await plivo_calls.call_records(
        line, ended_from=start, ended_before=start + timedelta(days=1), offset=0
    )
    assert more and len(first) == 20 and first[1].answered and not first[0].answered
    assert first[0].ended_at == datetime(2026, 12, 10, 4, 31, tzinfo=UTC)
    assert first[0].from_number == STAFF and first[0].direction == "outbound"
    asked = plivo.sent[0].url.params
    assert asked["end_time__gte"] == "2026-12-09 12:30:00"
    assert asked["end_time__lt"] == "2026-12-11 00:30:00"
    last, more = await plivo_calls.call_records(
        line, ended_from=start, ended_before=start + timedelta(days=1), offset=20
    )
    assert not more and last[0].ended_at is None and last[0].answered


# --- live calls -----------------------------------------------------------------------------


async def test_a_live_call_our_records_hold_open_is_never_hung_up(
    plivo: Plivo, shop: Business
) -> None:
    await _call(shop, "c-open", sql="opened_at = now() - interval '9 hours'")
    plivo.live_call("c-open", shop.number, PERSON)
    await _seen("c-open", timedelta(days=1))
    with alert_scope() as raised:
        await recon.sweep_plivo_live_calls({})
    assert plivo.deleted == [] and raised == []


async def test_a_call_our_records_closed_is_hung_up_after_the_grace(
    plivo: Plivo, shop: Business
) -> None:
    await _call(shop, "c-fresh", sql=SETTLED.format(m=2))
    await _call(shop, "c-old", person=STRANGER, sql=SETTLED.format(m=11))
    plivo.live_call("c-fresh", shop.number, PERSON)
    plivo.live_call("c-old", shop.number, STRANGER)
    with alert_scope() as raised:
        summary = await recon.sweep_plivo_live_calls({})
    assert plivo.deleted == ["/Call/c-old/"] and raised == ["plivo_orphan_call"]
    assert "hung=1" in summary


async def test_a_leg_of_an_open_call_and_another_engines_call_are_left(
    plivo: Plivo, shop: Business
) -> None:
    await _call(shop, "c-open", sql="opened_at = now()")
    bolna = await _business("bolna:{digits}")
    plivo.live_call("c-leg", shop.number, STAFF)
    plivo.live_call("c-bolna", NOWHERE_A, bolna.number, direction="inbound")
    plivo.live_call("c-ended", NOWHERE_A, NOWHERE_B)
    plivo.details.pop(("c-ended", "live"))
    for call_id in ("c-leg", "c-bolna", "c-ended"):
        await _seen(call_id, timedelta(days=1))
    with alert_scope() as raised:
        await recon.sweep_plivo_live_calls({})
    assert plivo.deleted == [] and raised == []


async def test_a_call_on_no_number_of_ours_pages_at_once_and_is_hung_up_after_the_grace(
    plivo: Plivo, shop: Business
) -> None:
    plivo.live_call("c-x", NOWHERE_A, NOWHERE_B)
    with alert_scope() as raised:
        await recon.sweep_plivo_live_calls({})
    assert raised == ["plivo_call_from_nowhere"] and plivo.deleted == []
    await _seen("c-x", timedelta(minutes=11))
    with alert_scope() as raised:
        await recon.sweep_plivo_live_calls({})
    assert raised == ["plivo_call_from_nowhere", "plivo_orphan_call"]
    assert plivo.deleted == ["/Call/c-x/"]


async def test_a_call_on_our_number_with_no_record_waits_for_the_longest_call(
    plivo: Plivo, shop: Business
) -> None:
    plivo.live_call("c-u", STRANGER, shop.number, direction="inbound")
    await _seen("c-u", recon.LONGEST_CALL)
    await recon.sweep_plivo_live_calls({})
    assert plivo.deleted == []
    await _seen("c-u", recon.LONGEST_CALL + timedelta(minutes=11))
    await recon.sweep_plivo_live_calls({})
    assert plivo.deleted == ["/Call/c-u/"]


async def test_a_dial_our_records_gave_up_under_its_request_id_is_found_by_its_numbers(
    plivo: Plivo, shop: Business
) -> None:
    dialled = "created_at = now() - interval '{c} minutes', " + SETTLED
    await _call(shop, "r-gone", person=STRANGER, sql=dialled.format(c=21, m=20))
    await _call(shop, "r-earlier", person=STRANGER, sql=dialled.format(c=91, m=90))
    await _call(shop, "r-bare", facts=CallFacts(), sql=SETTLED.format(m=20))
    await _call(shop, "r-answered", person=STAFF, sql="opened_at = now(), " + SETTLED.format(m=20))
    await _call(shop, "r-long-ago", person=PERSON, sql=dialled.format(c=120, m=110))
    plivo.live_call("c-real", shop.number, STRANGER)
    await _seen("c-real", timedelta(minutes=20))
    # The same people rung later, not for a dial of ours: left for the longest a call can last.
    plivo.live_call("c-staff", shop.number, STAFF)
    plivo.live_call("c-later", shop.number, PERSON)
    plivo.live_call("c-back", STRANGER, shop.number, direction="inbound")
    await recon.sweep_plivo_live_calls({})
    assert plivo.deleted == ["/Call/c-real/"]


async def test_a_call_over_before_its_hang_up_is_not_counted(plivo: Plivo, shop: Business) -> None:
    await _call(shop, "c-old", sql=SETTLED.format(m=30))
    plivo.live_call("c-old", shop.number, PERSON)
    plivo.over = {"c-old"}
    with alert_scope() as raised:
        assert "hung=0" in await recon.sweep_plivo_live_calls({})
    assert raised == []


async def test_a_number_nobody_states_is_nobodys() -> None:
    assert await recon._Numbers().of("") == "nobody"


async def test_with_hanging_up_off_an_orphan_is_only_reported(
    plivo: Plivo, shop: Business, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "plivo_orphan_hang_up", False)
    await _call(shop, "c-old", sql=SETTLED.format(m=30))
    plivo.live_call("c-old", shop.number, PERSON)
    with alert_scope() as raised:
        assert "kept=1" in await recon.sweep_plivo_live_calls({})
    assert plivo.deleted == [] and raised == ["plivo_orphan_call"]


async def test_an_unreadable_list_or_call_is_said_and_the_rest_still_swept(
    plivo: Plivo, shop: Business
) -> None:
    plivo.broken = {"live"}
    plivo.live = ["c-1"]
    with alert_scope() as raised:
        assert await recon.sweep_plivo_live_calls({}) == "unreachable"
    assert _plivo_alarms(raised) == ["plivo_call_sweep_unreachable"]

    plivo.broken = {"/Call/c-bad/"}
    await _call(shop, "c-old", sql=SETTLED.format(m=30))
    plivo.live_call("c-bad", NOWHERE_A, NOWHERE_B)
    plivo.live_call("c-old", shop.number, PERSON)
    plivo.live.remove("c-1")
    with alert_scope() as raised:
        await recon.sweep_plivo_live_calls({})
    assert _plivo_alarms(raised) == ["plivo_orphan_call", "plivo_call_sweep_unreachable"]
    assert plivo.deleted == ["/Call/c-old/"]


async def test_a_capped_scan_of_open_calls_hangs_up_nothing_it_cannot_rule_out(
    plivo: Plivo, shop: Business, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _call(shop, "c-open", person=STAFF, sql="opened_at = now()")
    monkeypatch.setattr(recon, "SWEEP_CAP", 1)
    plivo.live_call("c-x", NOWHERE_A, NOWHERE_B)
    await _seen("c-x", timedelta(days=1))
    with alert_scope() as raised:
        await recon.sweep_plivo_live_calls({})
    assert plivo.deleted == [] and raised == []


async def test_a_sweep_out_of_time_says_so(plivo: Plivo, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(recon, "SWEEP_BUDGET", timedelta(0))
    plivo.live = ["c-1"]
    with alert_scope() as raised:
        await recon.sweep_plivo_live_calls({})
    assert raised == ["plivo_call_sweep_unreachable"]


async def test_without_plivo_keys_the_jobs_do_nothing(
    plivo: Plivo, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "plivo_auth_token", None)
    for job in (
        recon.sweep_plivo_live_calls,
        recon.sweep_plivo_queued_calls,
        recon.reconcile_plivo_calls,
    ):
        assert await job({}) == "skipped"
    assert plivo.sent == []


async def test_first_sightings_are_forgotten_once_a_call_leaves_the_list(plivo: Plivo) -> None:
    await _seen("c-gone", timedelta(hours=1))
    now = datetime.now(UTC)
    seen = await recon._first_seen(["c-new"], now)
    assert seen == {"c-new": datetime.fromtimestamp(now.timestamp(), UTC)}
    assert await cast("Awaitable[list[str]]", get_redis().hkeys(recon.LIVE_SEEN_KEY)) == ["c-new"]


async def test_first_sightings_unreadable_count_as_now(
    plivo: Plivo, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Down:
        async def hgetall(self, key: str) -> None:
            raise ConnectionError("down")

    monkeypatch.setattr(recon, "get_redis", Down)
    now = datetime.now(UTC)
    assert await recon._first_seen(["c-1"], now) == {"c-1": now}


# --- queued dials ---------------------------------------------------------------------------


@pytest.fixture
def window_open(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[bool]]:
    state = [True]
    monkeypatch.setattr(recon, "campaign_hours_open", lambda hours, now: state[0])
    yield state


async def test_a_queued_dial_that_may_still_ring_is_left(
    plivo: Plivo, shop: Business, window_open: list[bool]
) -> None:
    await _call(shop, "r-1")
    plivo.queued_call("r-1")
    with alert_scope() as raised:
        assert "cancelled=0" in await recon.sweep_plivo_queued_calls({})
    assert plivo.deleted == [] and raised == []


async def test_a_stale_queued_dial_is_cancelled_and_its_call_says_why(
    plivo: Plivo, shop: Business, window_open: list[bool]
) -> None:
    call = await _call(shop, "r-1", sql="created_at = now() - interval '6 minutes'")
    plivo.queued_call("r-1")
    with alert_scope() as raised:
        await recon.sweep_plivo_queued_calls({})
    assert plivo.deleted == ["/Call/r-1/"] and raised == ["plivo_queued_call_cancelled"]
    assert (await _row(shop, call)).cause == "queue_cancelled_stale"


async def test_a_queued_dial_to_a_person_now_on_the_do_not_call_list_is_cancelled(
    plivo: Plivo, shop: Business, window_open: list[bool]
) -> None:
    call = await _call(shop, "r-1")
    async with tenant_session(shop.tenant) as session:
        await session.execute(
            text(
                "INSERT INTO dnc_list (id, tenant_id, phone_e164, scope, source, added_at, "
                "created_at) VALUES (:id, :tid, :phone, 'tenant', 'call_optout', now(), now())"
            ),
            {"id": uuid7(), "tid": shop.tenant, "phone": PERSON},
        )
    plivo.queued_call("r-1")
    await recon.sweep_plivo_queued_calls({})
    assert (await _row(shop, call)).cause == "queue_cancelled_contact_refused"


async def test_a_queued_dial_outside_the_calling_window_is_cancelled(
    plivo: Plivo, shop: Business, window_open: list[bool]
) -> None:
    call = await _call(shop, "r-1")
    window_open[0] = False
    plivo.queued_call("r-1")
    await recon.sweep_plivo_queued_calls({})
    assert (await _row(shop, call)).cause == "queue_cancelled_calling_hours"


async def test_the_calling_window_is_the_compliance_gates_own(
    plivo: Plivo, shop: Business, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[Any] = []
    monkeypatch.setattr(recon, "campaign_hours_open", lambda hours, now: asked.append(hours))
    call = await _call(shop, "r-1")
    assert await recon._why_cancel(await _row(shop, call), datetime.now(UTC)) == "calling_hours"
    assert asked == [None]


async def test_a_queued_dial_our_records_closed_is_cancelled_without_rewriting_its_end(
    plivo: Plivo, shop: Business, window_open: list[bool]
) -> None:
    call = await _call(
        shop, "r-1", sql="status = 'failed', cause = 'never_heard_of', settled_at = now()"
    )
    plivo.queued_call("r-1")
    await recon.sweep_plivo_queued_calls({})
    assert plivo.deleted == ["/Call/r-1/"]
    assert (await _row(shop, call)).cause == "never_heard_of"


async def test_a_queued_dial_is_found_by_its_request_id_or_its_numbers(
    plivo: Plivo, shop: Business, window_open: list[bool]
) -> None:
    by_request = await _call(shop, "r-1", sql="created_at = now() - interval '6 minutes'")
    by_numbers = await _call(
        shop, "r-2", person=STRANGER, sql="created_at = now() - interval '6 minutes'"
    )
    plivo.queued_call("q-1", request_uuid=_named("r-1"))
    plivo.queued_call("q-2", shop.number, STRANGER)
    await recon.sweep_plivo_queued_calls({})
    assert sorted(plivo.deleted) == ["/Call/q-1/", "/Call/q-2/"]
    for call in (by_request, by_numbers):
        assert (await _row(shop, call)).cause == "queue_cancelled_stale"


async def test_a_queued_dial_nobody_of_ours_made_is_reported_and_left(
    plivo: Plivo, shop: Business, window_open: list[bool]
) -> None:
    bolna = await _business("bolna:{digits}")
    plivo.queued_call("q-x", NOWHERE_A, NOWHERE_B)
    plivo.queued_call("q-bolna", bolna.number, PERSON)
    plivo.queued.append("q-gone")
    with alert_scope() as raised:
        assert "unmatched=1" in await recon.sweep_plivo_queued_calls({})
    assert plivo.deleted == [] and raised == ["plivo_queued_call_unmatched"]


async def test_answered_inbound_and_bare_dials_are_not_judged_for_the_window(
    plivo: Plivo, shop: Business, window_open: list[bool]
) -> None:
    window_open[0] = False
    now = datetime.now(UTC)
    inbound = await _call(shop, "c-in", direction="inbound")
    opened = await _call(shop, "c-open", sql="opened_at = now()")
    bare = await _call(shop, "r-bare", facts=CallFacts())
    for call in (inbound, opened, bare):
        assert await recon._why_cancel(await _row(shop, call), now) is None


async def test_queued_sweep_failures_are_said(
    plivo: Plivo, shop: Business, window_open: list[bool], monkeypatch: pytest.MonkeyPatch
) -> None:
    plivo.broken = {"queued"}
    with alert_scope() as raised:
        assert await recon.sweep_plivo_queued_calls({}) == "unreachable"
    assert _plivo_alarms(raised) == ["plivo_call_sweep_unreachable"]
    plivo.broken = set()
    plivo.queued = ["q-1"]

    async def broken(*args: Any) -> None:
        raise RuntimeError("down")

    monkeypatch.setattr(recon, "_queued_row", broken)
    with alert_scope() as raised:
        await recon.sweep_plivo_queued_calls({})
    assert raised == ["plivo_call_sweep_unreachable"]
    monkeypatch.setattr(recon, "SWEEP_BUDGET", timedelta(0))
    with alert_scope() as raised:
        await recon.sweep_plivo_queued_calls({})
    assert raised == ["plivo_call_sweep_unreachable"]


def test_a_dial_is_cancelled_before_our_records_give_it_up() -> None:
    most = Settings.model_fields["plivo_queued_max_minutes"].metadata
    ceiling = max(getattr(m, "le", 0) or 0 for m in most)
    assert timedelta(minutes=ceiling) < voice_calls.GIVE_UP_AFTER


# --- yesterday's records --------------------------------------------------------------------


def _yesterday() -> datetime:
    day = datetime.now(IST).date() - timedelta(days=1)
    return datetime.combine(day, time(10), IST)


def _record(call_id: str, frm: str, to: str, **more: Any) -> dict[str, Any]:
    at = _yesterday()
    return {
        "call_uuid": call_id,
        "call_direction": "outbound",
        "from_number": _digits(frm),
        "to_number": _digits(to),
        "initiation_time": at.isoformat(sep=" "),
        "end_time": (at + timedelta(minutes=1)).isoformat(sep=" "),
        "answer_time": "",
        "call_duration": 0,
        "parent_call_uuid": None,
        **more,
    }


def _at(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()


async def test_yesterdays_records_are_matched_and_every_mismatch_said(
    plivo: Plivo, shop: Business
) -> None:
    at = _yesterday()
    created = f"created_at = '{_at(at - timedelta(seconds=5))}'"
    answered = (
        f"{created}, status = 'completed', opened_at = '{_at(at)}', answered_at = '{_at(at)}', "
        f"ended_at = '{_at(at + timedelta(minutes=1))}', settled_at = '{_at(at)}'"
    )
    came_in = await _call(shop, "c-in", direction="inbound", sql=answered)
    dialled = await _call(shop, "r-dial", person=STRANGER, sql=created)
    lost = await _call(shop, "c-lost", sql=answered)
    await _call(shop, None, sql=created)
    await _call(shop, "r-bare", facts=CallFacts(), sql=created)
    bolna = await _business("bolna:{digits}")
    plivo.records = [
        _record("c-in", PERSON, shop.number, call_direction="inbound", answer_time="x"),
        _record("c-dialled", shop.number, STRANGER),
        _record("c-leg", shop.number, STAFF, parent_call_uuid="c-in"),
        _record("c-bolna", bolna.number, PERSON),
        _record("c-unrecorded", STAFF, shop.number, call_direction="inbound", call_duration=40),
        _record("c-nowhere", NOWHERE_A, NOWHERE_B),
        _record("c-bare", NOWHERE_A, NOWHERE_B, end_time="2026-12-10 10:00:00"),
        _record("c-other-day", NOWHERE_A, NOWHERE_B, end_time="2020-01-01 10:00:00+05:30"),
    ]
    with alert_scope() as raised:
        summary = await recon.reconcile_plivo_calls({})
    assert sorted(raised) == [
        "plivo_call_from_nowhere",
        "plivo_call_record_missing",
        "plivo_call_unrecorded",
        "plivo_reconcile_incomplete",
    ]
    for part in (
        "matched=2",
        "legs=1",
        "other_engine=1",
        "unrecorded=1",
        "unrecorded_answered=1",
        "foreign=1",
        "undated=1",
    ):
        assert part in summary
    day = (datetime.now(IST).date() - timedelta(days=1)).isoformat()
    matched_key = recon._DAY_MATCHED_KEY.format(day=day)
    matched = await cast("Awaitable[set[str]]", get_redis().smembers(matched_key))
    assert {str(came_in), str(dialled)} <= matched and str(lost) not in matched
    with alert_scope() as raised:
        assert await recon.reconcile_plivo_calls({}) == "done"
    assert raised == []


async def test_a_walk_out_of_time_continues_next_run_and_says_so_after_the_last(
    plivo: Plivo, shop: Business, monkeypatch: pytest.MonkeyPatch
) -> None:
    plivo.records = [_record(f"c-{n}", NOWHERE_A, NOWHERE_B) for n in range(25)]
    monkeypatch.setattr(recon, "SWEEP_BUDGET", timedelta(0))
    monkeypatch.setattr(recon, "RECONCILE_HOURS", frozenset({24}))
    with alert_scope() as raised:
        assert await recon.reconcile_plivo_calls({}) == "partial offset=0"
    assert raised == []
    monkeypatch.setattr(recon, "RECONCILE_HOURS", frozenset({0}))
    with alert_scope() as raised:
        assert await recon.reconcile_plivo_calls({}) == "partial offset=0"
    assert raised == ["plivo_reconcile_incomplete"]
    monkeypatch.setattr(recon, "SWEEP_BUDGET", timedelta(seconds=60))
    with alert_scope() as raised:
        summary = await recon.reconcile_plivo_calls({})
    assert "records=25" in summary and "foreign=25" in summary
    assert "plivo_call_from_nowhere" in raised


def test_a_day_with_only_calls_on_our_numbers_says_only_that() -> None:
    with alert_scope() as raised:
        recon._report_day(date(2026, 12, 10), {"unrecorded": 2}, missing=0, complete=True)
    assert raised == ["plivo_call_unrecorded"]


async def test_a_day_with_more_calls_than_one_walk_reads_is_not_judged(
    plivo: Plivo, shop: Business, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _call(shop, "c-1")
    await _call(shop, "c-2")
    monkeypatch.setattr(recon, "DAY_CAP", 1)
    plivo.records = [_record("c-x", NOWHERE_A, NOWHERE_B)]
    with alert_scope() as raised:
        await recon.reconcile_plivo_calls({})
    assert raised == ["plivo_reconcile_incomplete"]


async def test_a_record_with_no_start_or_inbound_is_not_matched_by_numbers(
    plivo: Plivo, shop: Business
) -> None:
    day = recon._DayCalls(by_call_id={}, dials={}, answered=frozenset(), complete=True)
    inbound = plivo_calls.CallRecord("c", "", "inbound", PERSON, shop.number, None, None, False)
    undated = plivo_calls.CallRecord("c", "", "outbound", shop.number, PERSON, None, None, False)
    assert day.match(inbound, set()) is None and day.match(undated, set()) is None


# --- each client's own sub-account (D-1126) -------------------------------------------------


SUB = "SA2025RK4E639VJFZAMM"


async def test_a_call_on_a_client_sub_account_is_read_and_hung_up_as_that_sub_account(
    plivo: Plivo, shop: Business
) -> None:
    client = plivo.subs[SUB] = Plivo()
    client.live_call("c-sub", NOWHERE_A, NOWHERE_B)
    # Listed by our account as well: still one call.
    plivo.live_call("c-sub", NOWHERE_A, NOWHERE_B)
    await _seen("c-sub", timedelta(minutes=11))
    with alert_scope() as raised:
        summary = await recon.sweep_plivo_live_calls({})
    assert "live=1" in summary and "hung=1" in summary
    assert _plivo_alarms(raised) == ["plivo_call_from_nowhere", "plivo_orphan_call"]
    assert client.deleted == ["/Call/c-sub/"] and plivo.deleted == []


async def test_a_queued_dial_on_a_sub_account_is_cancelled_there(
    plivo: Plivo, shop: Business, window_open: list[bool]
) -> None:
    client = plivo.subs[SUB] = Plivo()
    await _call(shop, "c-q")
    client.queued_call("c-q", shop.number, PERSON)
    await _call(shop, "c-q2", sql="created_at = now() - interval '2 hours'")
    client.queued_call("c-q2", shop.number, PERSON)
    await recon.sweep_plivo_queued_calls({})
    assert client.deleted == ["/Call/c-q2/"]


async def test_one_sub_account_that_cannot_be_read_does_not_blind_the_sweep(
    plivo: Plivo, shop: Business
) -> None:
    client = plivo.subs[SUB] = Plivo()
    client.broken.add("live")
    plivo.live_call("c-x", NOWHERE_A, NOWHERE_B)
    with alert_scope() as raised:
        summary = await recon.sweep_plivo_live_calls({})
    assert "live=1" in summary
    assert "plivo_call_sweep_unreachable" in raised and "plivo_call_from_nowhere" in raised


async def test_a_sub_accounts_records_are_matched_and_one_listed_twice_counts_once(
    plivo: Plivo, shop: Business, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = plivo.subs[SUB] = Plivo()
    at = _yesterday()
    answered = (
        f"created_at = '{_at(at - timedelta(seconds=5))}', status = 'completed', "
        f"opened_at = '{_at(at)}', answered_at = '{_at(at)}', "
        f"ended_at = '{_at(at + timedelta(minutes=1))}', settled_at = '{_at(at)}'"
    )
    came_in = await _call(shop, "c-in", direction="inbound", sql=answered)
    inbound = _record("c-in", PERSON, shop.number, call_direction="inbound", answer_time="x")
    client.records = [inbound, _record("c-nowhere", NOWHERE_A, NOWHERE_B)]
    plivo.records = [_record("c-nowhere", NOWHERE_A, NOWHERE_B)]
    with alert_scope() as raised:
        summary = await recon.reconcile_plivo_calls({})
    assert "matched=1" in summary and "foreign=1" in summary and "records=2" in summary
    assert "plivo_call_from_nowhere" in raised
    day = (datetime.now(IST).date() - timedelta(days=1)).isoformat()
    matched_key = recon._DAY_MATCHED_KEY.format(day=day)
    assert str(came_in) in await cast("Awaitable[set[str]]", get_redis().smembers(matched_key))


async def test_a_day_with_a_sub_account_that_cannot_be_read_is_not_done(
    plivo: Plivo, shop: Business, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = plivo.subs[SUB] = Plivo()
    client.broken.add("/Call/")
    monkeypatch.setattr(recon, "RECONCILE_HOURS", frozenset({0}))
    with alert_scope() as raised:
        assert (await recon.reconcile_plivo_calls({})).startswith("partial")
    assert _plivo_alarms(raised) == ["plivo_reconcile_incomplete"]
    client.broken.clear()
    assert (await recon.reconcile_plivo_calls({})).startswith("day=")
