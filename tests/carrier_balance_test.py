"""Our Plivo balance and Plivo's own charges for our calls.

1. The balance is read every five minutes, kept as Plivo states it, and alarmed below the two
   console figures, and when it cannot be read twice in a row.
2. Plivo's charge for each call is kept beside our attested cost, from the hangup notice or else
   the call record read afterwards, and never reaches `unit_cost_paid`.
3. Each morning yesterday's charges are compared with our attested line price.
4. The Plivo token's probe says what account it opens, and UNKNOWN for a region Plivo does not
   state.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx
import pytest
import pytest_asyncio
from apps.api.billing.engine_minutes import CARRIER_RATE_KEY
from apps.api.billing.plans import IST
from apps.api.core.alerting import alert_scope
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.core.vendor_money import VendorAmount
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import carriers
from apps.api.engine import voice_records as records
from apps.api.engine.carriers import (
    CarrierCharge,
    CarrierEvent,
    PlivoCarrier,
    account_note,
    read_account,
    read_event,
)
from apps.api.engine.vendor_http import unreachable_error
from apps.api.engine.voice_records import CallFacts
from apps.api.main import app
from apps.api.ops import carrier_balance as kept
from apps.api.ops import secret_probes
from apps.api.ops.carrier_balance import BalanceReading, standing
from apps.api.ops.secret_probes import probe_credential
from apps.workers import carrier_balance, carrier_charges, voice_calls
from arq import Retry
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist
from tests.engine_setup_routes_test import _operator

ACCOUNT = {
    "account_type": "standard",
    "auto_recharge": False,
    "billing_mode": "prepaid",
    "cash_credits": "1.80900",
    "timezone": "Asia/Kolkata",
}


def _inr(figure: str) -> VendorAmount:
    return VendorAmount(Decimal(figure), "INR")


def _usd(figure: str) -> VendorAmount:
    return VendorAmount(Decimal(figure), "USD")


def _over_plivo(answer: Callable[[httpx.Request], httpx.Response]) -> PlivoCarrier:
    transport = httpx.MockTransport(answer)
    return PlivoCarrier(httpx.AsyncClient(transport=transport, base_url="https://carrier.test"))


@pytest.fixture(autouse=True)
def _plivo_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "plivo_auth_id", "MA1")
    monkeypatch.setattr(get_settings(), "plivo_auth_token", "token")


@pytest.fixture
def confirm(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """What an operator confirmed in the console about Plivo's figures."""

    def confirmed(
        *, balance: str | None = None, charge: str | None = None, rate: str | None = None
    ) -> None:
        cfg = get_settings()
        monkeypatch.setattr(cfg, "plivo_balance_currency", balance)
        monkeypatch.setattr(cfg, "plivo_charge_currency", charge)
        monkeypatch.setattr(cfg, "plivo_inr_per_usd", None if rate is None else Decimal(rate))

    confirmed()
    return confirmed


@pytest.fixture
def plivo() -> Iterator[Callable[[Any], None]]:
    """Plivo answering what the test says."""
    before = dict(carriers._CARRIERS)

    def answers(body: Any) -> None:
        def answer(request: httpx.Request) -> httpx.Response:
            if isinstance(body, Exception):
                raise body
            if isinstance(body, int):
                return httpx.Response(body, json={"error": "no"})
            return httpx.Response(200, json=body)

        carriers.install_carrier(_over_plivo(answer))

    yield answers
    carriers._CARRIERS.clear()
    carriers._CARRIERS.update(before)


@pytest_asyncio.fixture
async def fresh_balance() -> AsyncIterator[None]:
    await get_redis().delete(kept.KEY)
    # Failures other tests recorded in the last few minutes count toward the engine's error
    # spike, which an unreachable read here would then tip over.
    async with untenanted_session() as session:
        await session.execute(text("DELETE FROM platform_engine_health WHERE engine = 'pipecat'"))
    yield
    await get_redis().delete(kept.KEY)


# --- what Plivo says ------------------------------------------------------------------------


def test_the_hangup_notice_carries_plivos_charge_where_it_states_one() -> None:
    over = {"CallUUID": "c1", "CallStatus": "completed", "Duration": "75", "AnswerTime": "x"}
    charged = read_event("plivo", {**over, "TotalCost": "0.57000", "BillDuration": "90"})
    assert charged is not None and charged.charged == CarrierCharge(
        amount=VendorAmount(Decimal("0.57000"), None), billed_s=90, source="callback"
    )
    for unreadable in ("", "abc", "-1", "NaN"):
        stated = read_event("plivo", {**over, "TotalCost": unreadable})
        assert stated is not None and stated.charged is None
    exotel = read_event("exotel", {"CallSid": "e1", "Status": "completed", "TotalCost": "1"})
    assert exotel is not None and exotel.charged is None


async def test_the_call_record_carries_plivos_charge_and_rate() -> None:
    record = {
        "call_uuid": "c1",
        "call_duration": 75,
        "answer_time": "2026-12-11 10:00:00+05:30",
        "billed_duration": 90,
        "total_amount": "0.57000",
        "total_rate": "0.38000",
    }
    found = await _over_plivo(lambda r: httpx.Response(200, json=record)).call("c1")
    assert found is not None and found.charged == CarrierCharge(
        amount=VendorAmount(Decimal("0.57000"), None),
        rate=VendorAmount(Decimal("0.38000"), None),
        billed_s=90,
        source="record",
    )
    older = {**record, "billed_duration": None, "bill_duration": 60, "total_rate": None}
    found = await _over_plivo(lambda r: httpx.Response(200, json=older)).call("c1")
    assert found is not None and found.charged is not None
    assert (found.charged.billed_s, found.charged.rate) == (60, None)
    bare = {"call_uuid": "c1", "call_duration": 75}
    found = await _over_plivo(lambda r: httpx.Response(200, json=bare)).call("c1")
    assert found is not None and found.charged is None


async def test_a_calls_whole_charge_keeps_its_streams_apart_in_their_own_currency(
    confirm: Callable[..., None],
) -> None:
    confirm(charge="INR")
    record = {"call_uuid": "c1", "call_duration": 75, "total_amount": "0.57", "total_rate": "0.38"}
    streams = {
        "objects": [
            {"stream_id": "s1", "billed_amount": "0.00300"},
            {"stream_id": "s2", "billed_amount": "0.00100"},
            {"stream_id": "s3"},
            "not a stream",
        ]
    }

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/Stream/"):
            assert request.url.params["limit"] == "20"
            return httpx.Response(200, json=streams)
        return httpx.Response(200, json=record)

    whole = await _over_plivo(answer).charge("c1")
    assert whole is not None and (whole.source, whole.amount, whole.streams) == (
        "whole",
        _inr("0.57"),
        _usd("0.00400"),
    )

    unbilled = _over_plivo(lambda r: httpx.Response(200, json={"objects": [{"stream_id": "s1"}]}))
    assert await unbilled.stream_charges("c1") is None
    none_yet = _over_plivo(lambda r: httpx.Response(200, json={"call_uuid": "c1"}))
    assert await none_yet.charge("c1") is None


async def test_our_account_is_read_as_plivo_states_it() -> None:
    seen: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json=ACCOUNT)

    held = await _over_plivo(answer).account()
    assert seen == ["/v1/Account/MA1/"]
    assert (held.balance, held.currency, held.region) == (
        VendorAmount(Decimal("1.80900"), None),
        None,
        None,
    )
    assert (held.account_type, held.billing_mode, held.auto_recharge) == (
        "standard",
        "prepaid",
        False,
    )
    named = read_account({"cash_credits": "x", "currency": "INR", "data_region": "india"})
    assert (named.balance, named.currency, named.region, named.auto_recharge) == (
        None,
        "INR",
        "india",
        None,
    )


def test_the_account_note_says_unknown_for_a_region_plivo_does_not_state() -> None:
    said = account_note(ACCOUNT)
    assert "Account type: standard, billing prepaid." in said
    assert "Balance 1.80900 credits (unit not confirmed" in said
    assert "Data region: UNKNOWN" in said
    trial = account_note({"account_type": "developer", "currency": "INR", "cash_credits": "5"})
    assert "(a free trial)" in trial and "Balance 5 credits, 5 rupees." in trial
    assert "billing not stated" in trial
    assert "Data region: india." in account_note({"region": "india"})
    assert "Balance" not in account_note({})


@pytest.fixture
def probe_answers(monkeypatch: pytest.MonkeyPatch) -> Callable[[httpx.Response], None]:
    real = httpx.AsyncClient

    def answers(response: httpx.Response) -> None:
        monkeypatch.setattr(
            secret_probes.httpx,
            "AsyncClient",
            lambda **kw: real(transport=httpx.MockTransport(lambda r: response), **kw),
        )

    return answers


async def test_the_plivo_probe_says_what_account_the_token_opens(
    probe_answers: Callable[[httpx.Response], None],
) -> None:
    probe_answers(httpx.Response(200, json=ACCOUNT))
    found = await probe_credential("plivo_auth_token", "candidate")
    assert found.outcome == "accepted"
    assert "only that it authenticates" in found.detail
    assert "Account type: standard" in found.detail and "Data region: UNKNOWN" in found.detail

    probe_answers(httpx.Response(200, text="not json"))
    plain = await probe_credential("plivo_auth_token", "candidate")
    assert plain.outcome == "accepted" and "Data region" not in plain.detail

    probe_answers(httpx.Response(200, json=["a list"]))
    listed = await probe_credential("plivo_auth_token", "candidate")
    assert listed.outcome == "accepted" and "Data region" not in listed.detail

    probe_answers(httpx.Response(401, json=ACCOUNT))
    refused = await probe_credential("plivo_auth_token", "candidate")
    assert refused.outcome == "rejected" and "Data region" not in refused.detail


# --- the balance watch ----------------------------------------------------------------------


async def test_nothing_is_read_without_plivo_keys(
    monkeypatch: pytest.MonkeyPatch, fresh_balance: None
) -> None:
    monkeypatch.setattr(get_settings(), "plivo_auth_id", None)
    monkeypatch.setattr(get_settings(), "plivo_auth_token", None)
    before = dict(carriers._CARRIERS)
    carriers.install_carrier(None)
    try:
        with alert_scope() as raised:
            assert await carrier_balance.watch_carrier_balance({}) == "not_configured"
    finally:
        carriers._CARRIERS.clear()
        carriers._CARRIERS.update(before)
    assert raised == [] and await kept.kept_balance() is None


@pytest.mark.parametrize(
    ("figure", "outcome", "alarm"),
    [
        ("2500.00", "ok", []),
        ("1999.99", "low", ["carrier_balance_low"]),
        ("499.50", "critical", ["carrier_balance_critical"]),
    ],
)
async def test_the_balance_is_kept_and_alarmed_below_each_figure(
    plivo: Callable[[Any], None],
    fresh_balance: None,
    confirm: Callable[..., None],
    figure: str,
    outcome: str,
    alarm: list[str],
) -> None:
    confirm(balance="INR")
    plivo({**ACCOUNT, "cash_credits": figure})
    with alert_scope() as raised:
        assert await carrier_balance.watch_carrier_balance({}) == outcome
    assert raised == alarm
    held = await kept.kept_balance()
    assert held is not None and held.balance == figure and held.failures == 0
    assert (held.account_type, held.billing_mode, held.currency) == ("standard", "prepaid", None)


async def test_a_figure_of_zero_turns_its_alarm_off(
    plivo: Callable[[Any], None],
    fresh_balance: None,
    confirm: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    confirm(balance="INR")
    monkeypatch.setattr(get_settings(), "plivo_balance_warning", 0)
    monkeypatch.setattr(get_settings(), "plivo_balance_critical", 0)
    plivo({**ACCOUNT, "cash_credits": "0.10"})
    with alert_scope() as raised:
        assert await carrier_balance.watch_carrier_balance({}) == "ok"
    assert raised == []


@pytest.mark.parametrize(
    "answer", [httpx.ConnectError("down"), 401, {**ACCOUNT, "cash_credits": None}]
)
async def test_a_balance_not_read_twice_in_a_row_is_alarmed_and_the_last_figure_kept(
    plivo: Callable[[Any], None],
    fresh_balance: None,
    confirm: Callable[..., None],
    answer: Any,
) -> None:
    confirm(balance="INR")
    plivo(ACCOUNT)
    await carrier_balance.watch_carrier_balance({})
    plivo(answer)
    with alert_scope() as raised:
        assert await carrier_balance.watch_carrier_balance({}) == "unread"
    assert raised == [], "one failed read is a blip"
    with alert_scope() as raised:
        assert await carrier_balance.watch_carrier_balance({}) == "unread"
    assert raised == ["carrier_balance_unread"]
    held = await kept.kept_balance()
    assert held is not None and held.balance == "1.80900" and held.failures == 2
    assert held.tried_at is not None and held.read_at is not None
    assert held.tried_at >= held.read_at

    plivo({**ACCOUNT, "cash_credits": "9000"})
    assert await carrier_balance.watch_carrier_balance({}) == "ok"
    held = await kept.kept_balance()
    assert held is not None and held.failures == 0


@pytest.fixture
def alarms(monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, str], list[str]]:
    """What each alarm said, and the codes closed."""
    said: dict[str, str] = {}
    closed: list[str] = []
    for module in (carrier_balance, carrier_charges):
        monkeypatch.setattr(
            module, "alert", lambda _stage, code, *, detail, **kw: said.update({code: detail})
        )
        monkeypatch.setattr(module, "resolve_alert", lambda _stage, code, **kw: closed.append(code))
    return said, closed


async def test_the_real_accounts_twelve_and_a_half_credits_are_a_thousand_rupees(
    plivo: Callable[[Any], None],
    fresh_balance: None,
    confirm: Callable[..., None],
    alarms: tuple[dict[str, str], list[str]],
) -> None:
    """19 Dec 2026: the API said 12.5, Plivo's console ₹1,000, and we paged "below 500"."""
    said, closed = alarms
    plivo({**ACCOUNT, "cash_credits": "12.5"})
    assert await carrier_balance.watch_carrier_balance({}) == "unconfirmed"
    assert set(said) == {"carrier_unit_not_confirmed"}
    assert "nobody has recorded what that is in" in said["carrier_unit_not_confirmed"]
    assert {"carrier_balance_low", "carrier_balance_critical"} <= set(closed), (
        "a balance alarm raised on the wrong unit is closed"
    )

    said.clear()
    confirm(balance="USD")
    assert await carrier_balance.watch_carrier_balance({}) == "unconfirmed", "no rate, no rupees"

    said.clear()
    closed.clear()
    confirm(balance="USD", rate="80")
    assert await carrier_balance.watch_carrier_balance({}) == "low"
    assert "₹1,000 (12.5 credits), below ₹2,000" in said["carrier_balance_low"]
    assert {"carrier_unit_not_confirmed", "carrier_balance_critical"} <= set(closed)

    said.clear()
    plivo({**ACCOUNT, "cash_credits": "24.99987"})
    assert await carrier_balance.watch_carrier_balance({}) == "low"
    assert "₹1,999.99 (24.99987 credits), below ₹2,000" in said["carrier_balance_low"]

    said.clear()
    plivo({**ACCOUNT, "cash_credits": "5"})
    assert await carrier_balance.watch_carrier_balance({}) == "critical"
    assert "₹400 (5 credits), below ₹500" in said["carrier_balance_critical"]


async def test_nothing_left_is_critical_whatever_it_is_counted_in(
    plivo: Callable[[Any], None], fresh_balance: None, confirm: Callable[..., None]
) -> None:
    plivo({**ACCOUNT, "cash_credits": "0.00000"})
    with alert_scope() as raised:
        assert await carrier_balance.watch_carrier_balance({}) == "critical"
    assert raised == ["carrier_balance_critical"]


async def test_a_currency_the_answer_names_wins_over_the_console(
    plivo: Callable[[Any], None], fresh_balance: None, confirm: Callable[..., None]
) -> None:
    confirm(balance="USD", rate="80")
    plivo({**ACCOUNT, "cash_credits": "1000", "currency": "inr"})
    assert await carrier_balance.watch_carrier_balance({}) == "low"
    held = await kept.kept_balance()
    assert held is not None and held.shown() == "₹1,000 (1000 credits)"
    assert BalanceReading().shown() is None


async def test_a_reading_that_cannot_be_kept_or_read_back_is_nobodys_error(
    monkeypatch: pytest.MonkeyPatch, fresh_balance: None
) -> None:
    await get_redis().set(kept.KEY, json.dumps({"balance": "1", "unknown_field": 1}))
    assert await kept.kept_balance() is None

    class Broken:
        async def get(self, key: str) -> str:
            raise ConnectionError("redis down")

        async def set(self, key: str, value: str) -> None:
            raise ConnectionError("redis down")

    monkeypatch.setattr(kept, "get_redis", Broken)
    assert await kept.kept_balance() is None
    await kept.keep_balance(BalanceReading(balance="1"))


def test_a_balance_that_is_not_a_number_is_unread() -> None:
    cfg = get_settings()
    assert standing(None, cfg) == "unread"
    assert standing(BalanceReading(), cfg) == "unread"
    assert standing(BalanceReading(balance="lots"), cfg) == "unread"


async def test_the_set_up_page_shows_the_last_reading(
    plivo: Callable[[Any], None], fresh_balance: None, confirm: Callable[..., None]
) -> None:
    headers = await _operator()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as http:
        empty = await http.get("/v1/ops/engine-setup/pipecat/carrier-balance", headers=headers)
        assert empty.status_code == 200, empty.text
        assert empty.json()["standing"] == "unread" and empty.json()["balance"] is None
        assert empty.json()["configured"] is True and empty.json()["read_at"] is None

        plivo({**ACCOUNT, "cash_credits": "18.75"})
        await carrier_balance.watch_carrier_balance({})
        shown = await http.get("/v1/ops/engine-setup/pipecat/carrier-balance", headers=headers)
        body = shown.json()
        assert (body["balance"], body["standing"]) == ("18.75", "unconfirmed")
        assert body["shown"] == "18.75 (unit not confirmed)"

        # Confirming the unit applies to the reading already held.
        confirm(balance="USD", rate="80")
        shown = await http.get("/v1/ops/engine-setup/pipecat/carrier-balance", headers=headers)
        body = shown.json()
        assert (body["shown"], body["standing"]) == ("₹1,500 (18.75 credits)", "low")
        assert (body["warning"], body["critical"]) == (2000, 500)
        assert body["read_at"] is not None and body["failures"] == 0

        other = await http.get("/v1/ops/engine-setup/bolna/carrier-balance", headers=headers)
        assert other.status_code == 404


# --- each call's charge ---------------------------------------------------------------------


@dataclass
class Held:
    tenant_id: UUID
    call_id: UUID
    carrier_call_id: str


_MADE: list[Held] = []


@pytest_asyncio.fixture(autouse=True)
async def _calls_taken_away() -> AsyncIterator[None]:
    """Calls made here are taken away again: the open-call sweep reads every account's."""
    yield
    while _MADE:
        held = _MADE.pop()
        async with tenant_session(held.tenant_id) as session:
            await session.execute(
                text("DELETE FROM voice_calls WHERE id = :id"), {"id": held.call_id}
            )


async def _a_call(carrier: str = "plivo") -> Held:
    created = await create_org_with_receptionist(
        name="Charged Stores",
        slug=f"charge-{uuid.uuid4().hex[:8]}",
        vertical_template="retail",
        billing_email=None,
        created_by=None,
    )
    tenant_id, call_id, ccid = UUID(str(created["id"])), uuid7(), f"c-{uuid.uuid4()}"
    async with tenant_session(tenant_id) as session:
        assert await records.insert_call(
            session,
            call_id=call_id,
            tenant_id=tenant_id,
            engine_agent_ref=f"pipecat:{tenant_id}:{uuid.uuid4()}",
            direction="outbound",
            carrier=carrier,  # type: ignore[arg-type]
            carrier_call_id=ccid,
            status="in_progress",
            time_limit_s=600,
            facts=CallFacts(person="+919876500011", ours="+918040000001"),
        )
        await session.execute(
            text("UPDATE voice_calls SET opened_at = now(), answered_at = now() WHERE id = :id"),
            {"id": call_id},
        )
    _MADE.append(Held(tenant_id, call_id, ccid))
    return _MADE[-1]


async def _row(held: Held) -> records.CallRow:
    async with tenant_session(held.tenant_id) as session:
        row = await records.load_call(session, held.call_id)
    assert row is not None
    return row


ENDED = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def _ended(held: Held, *, seconds: int = 75, charge: CarrierCharge | None = None) -> CarrierEvent:
    return CarrierEvent(
        carrier="plivo",
        carrier_call_id=held.carrier_call_id,
        status="completed",
        terminal=True,
        duration_s=seconds,
        ended_at=ENDED,
        charged=charge,
    )


@pytest_asyncio.fixture
async def ledger() -> AsyncIterator[str]:
    key = carrier_charges.ledger_key(ENDED.astimezone(IST).date())
    await get_redis().delete(key)
    yield key
    await get_redis().delete(key)


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []

    async def enqueue(job: str, payload: dict[str, Any], **kw: Any) -> str:
        sent.append({"job": job, **payload, "job_id": kw["job_id"]})
        return "id"

    monkeypatch.setattr(carrier_charges, "enqueue", enqueue)
    return sent


async def test_a_charge_on_the_notice_is_kept_with_the_call_and_in_its_day(
    ledger: str, queued: list[dict[str, Any]]
) -> None:
    held = await _a_call()
    notice = CarrierCharge(amount=_inr("0.57"), billed_s=90, source="callback")
    await voice_calls.apply_event(held.tenant_id, held.call_id, _ended(held, charge=notice))
    facts = (await _row(held)).facts()
    assert facts.charged is not None and (facts.charged.amount, facts.charged.source) == (
        "0.57",
        "callback",
    )
    assert facts.person == "+919876500011", "the rest of the facts are kept"
    entry = json.loads(await get_redis().hget(ledger, str(held.call_id)) or "{}")
    assert (entry["call"], entry["seconds"], entry["source"]) == ("0.57", 75, "callback")
    assert [q["job"] for q in queued] == ["read_carrier_charge"], "its streams are read after"

    async def note(charge: CarrierCharge) -> None:
        async with tenant_session(held.tenant_id) as session:
            row = await records.load_call(session, held.call_id, lock=True)
            assert row is not None
            await carrier_charges.note_charge(session, row, charge, seconds=75, at=ENDED)

    # The record alone replaces the notice with the call; only the whole charge, the record and
    # its streams, replaces a figure in the day; nothing earlier replaces the whole one.
    await note(CarrierCharge(amount=_inr("0.76"), rate=_inr("0.38"), source="record"))
    facts = (await _row(held)).facts()
    assert facts.charged is not None and (facts.charged.amount, facts.charged.rate) == (
        "0.76",
        "0.38",
    )
    entry = json.loads(await get_redis().hget(ledger, str(held.call_id)) or "{}")
    assert entry["source"] == "callback"

    whole = CarrierCharge(amount=_inr("0.76"), source="whole", streams=_usd("0.02"))
    await note(whole)
    await note(CarrierCharge(amount=_inr("0.76"), source="record"))
    await note(notice)
    facts = (await _row(held)).facts()
    assert facts.charged is not None
    assert (facts.charged.source, facts.charged.streams) == ("whole", "0.02")
    assert facts.charged.currency == "INR"
    entry = json.loads(await get_redis().hget(ledger, str(held.call_id)) or "{}")
    assert "amount" not in entry, "rupees and dollars are not summed"
    assert (entry["call"], entry["streams"], entry["source"]) == (
        "0.76",
        "0.02",
        "whole",
    )


async def test_no_usage_cost_is_taken_from_plivos_charge(
    ledger: str, queued: list[dict[str, Any]]
) -> None:
    held = await _a_call()
    charge = CarrierCharge(amount=_inr("99"), source="record")
    await voice_calls.apply_event(held.tenant_id, held.call_id, _ended(held, charge=charge))
    async with tenant_session(held.tenant_id) as session:
        written = await session.execute(
            text("SELECT count(*) FROM usage_events WHERE tenant_id = :t AND unit_cost_paid = 99"),
            {"t": held.tenant_id},
        )
        assert written.scalar_one() == 0


async def test_an_answered_call_without_a_charge_has_its_record_read_afterwards(
    ledger: str, queued: list[dict[str, Any]]
) -> None:
    held = await _a_call()
    await voice_calls.apply_event(held.tenant_id, held.call_id, _ended(held))
    assert [(q["job"], q["carrier_call_id"], q["seconds"]) for q in queued] == [
        ("read_carrier_charge", held.carrier_call_id, 75)
    ]
    assert queued[0]["job_id"] == f"read_carrier_charge:{held.call_id}"
    assert await get_redis().hlen(ledger) == 0


async def test_an_unanswered_call_or_another_carriers_is_not_asked_about(
    ledger: str, queued: list[dict[str, Any]]
) -> None:
    held = await _a_call()
    await voice_calls.apply_event(held.tenant_id, held.call_id, _ended(held, seconds=0))
    exotel = await _a_call("exotel")
    event = CarrierEvent(
        carrier="exotel",
        carrier_call_id=exotel.carrier_call_id,
        status="completed",
        terminal=True,
        duration_s=40,
    )
    await voice_calls.apply_event(exotel.tenant_id, exotel.call_id, event)
    assert queued == [] and await get_redis().hlen(ledger) == 0


async def test_a_read_that_cannot_be_queued_still_settles_the_call(
    ledger: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*args: Any, **kwargs: Any) -> str:
        raise ConnectionError("redis down")

    monkeypatch.setattr(carrier_charges, "enqueue", broken)
    held = await _a_call()
    await voice_calls.apply_event(held.tenant_id, held.call_id, _ended(held))
    assert (await _row(held)).carrier_over_at is not None


async def test_a_charge_that_cannot_be_put_in_its_day_is_still_kept_with_the_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Broken:
        async def hsetnx(self, *args: Any) -> None:
            raise ConnectionError("redis down")

    monkeypatch.setattr(carrier_charges, "get_redis", Broken)
    held = await _a_call()
    charge = CarrierCharge(amount=_inr("0.38"))
    await voice_calls.apply_event(held.tenant_id, held.call_id, _ended(held, charge=charge))
    assert (await _row(held)).facts().charged is not None


class _Says(PlivoCarrier):
    def __init__(self, said: CarrierEvent | None, streams: VendorAmount | Exception | None) -> None:
        super().__init__()
        self.said, self.streams = said, streams

    async def call(self, carrier_call_id: str) -> CarrierEvent | None:
        return self.said

    async def stream_charges(self, carrier_call_id: str) -> VendorAmount | None:
        if isinstance(self.streams, Exception):
            raise self.streams
        return self.streams


@pytest.fixture
def says() -> Iterator[Callable[..., None]]:
    before = dict(carriers._CARRIERS)
    yield lambda said, streams=None: carriers.install_carrier(_Says(said, streams))
    carriers._CARRIERS.clear()
    carriers._CARRIERS.update(before)


def _payload(held: Held) -> dict[str, Any]:
    return {
        "tenant_id": str(held.tenant_id),
        "call_id": str(held.call_id),
        "carrier_call_id": held.carrier_call_id,
        "seconds": 75,
        "at": ENDED.isoformat(),
    }


async def test_the_record_read_afterwards_is_kept_and_a_missing_one_asked_again(
    ledger: str, says: Callable[..., None]
) -> None:
    held = await _a_call()
    says(_ended(held))
    with pytest.raises(Retry):
        await carrier_charges.read_carrier_charge({"job_try": 1}, _payload(held))
    says(None)
    assert await carrier_charges.read_carrier_charge({"job_try": 3}, _payload(held)) == (
        "not_stated"
    )

    record = CarrierCharge(amount=_inr("0.38"), rate=_inr("0.38"), source="record")
    says(_ended(held, charge=record), unreachable_error(httpx.ConnectError("down")))
    with pytest.raises(Retry):
        await carrier_charges.read_carrier_charge({"job_try": 1}, _payload(held))
    assert (await carrier_charges.read_carrier_charge({"job_try": 3}, _payload(held))).startswith(
        "unread:"
    )

    says(_ended(held, charge=record), _usd("0.003"))
    assert await carrier_charges.read_carrier_charge({"job_try": 1}, _payload(held)) == "noted"
    facts = (await _row(held)).facts()
    assert facts.charged is not None
    assert (facts.charged.source, facts.charged.rate, facts.charged.streams) == (
        "whole",
        "0.38",
        "0.003",
    )
    entry = json.loads(await get_redis().hget(ledger, str(held.call_id)) or "{}")
    assert (entry["call"], entry["streams"], entry["seconds"]) == ("0.38", "0.003", 75)

    gone = Held(held.tenant_id, uuid7(), held.carrier_call_id)
    assert await carrier_charges.read_carrier_charge({"job_try": 1}, _payload(gone)) == "no_call"


async def test_a_call_whose_facts_were_cleared_keeps_only_its_day(
    ledger: str, queued: list[dict[str, Any]]
) -> None:
    held = await _a_call()
    async with tenant_session(held.tenant_id) as session:
        await session.execute(
            text("UPDATE voice_calls SET dial_sealed = NULL WHERE id = :id"), {"id": held.call_id}
        )
    charge = CarrierCharge(amount=_inr("0.38"), source="record")
    await voice_calls.apply_event(held.tenant_id, held.call_id, _ended(held, charge=charge))
    assert (await _row(held)).dial_sealed is None
    assert await get_redis().hexists(ledger, str(held.call_id))


# --- the morning's comparison ---------------------------------------------------------------


YESTERDAY = (datetime.now(IST) - timedelta(days=1)).date()
NOON = datetime(YESTERDAY.year, YESTERDAY.month, YESTERDAY.day, 12, tzinfo=IST)


@dataclass
class _Price:
    inr_per_min: Decimal
    effective_from: datetime


@pytest_asyncio.fixture
async def day(confirm: Callable[..., None]) -> AsyncIterator[Callable[..., Any]]:
    """Yesterday's ledger, on an account whose charges are confirmed to be rupees."""
    confirm(charge="INR")
    key = carrier_charges.ledger_key(YESTERDAY)
    await get_redis().delete(key)

    async def put(
        call: str,
        seconds: int,
        at: datetime = NOON,
        raw: str | None = None,
        streams: str | None = None,
    ) -> None:
        entry = raw or json.dumps(
            {"call": call, "streams": streams, "seconds": seconds, "at": at.isoformat()}
        )
        await get_redis().hset(key, str(uuid.uuid4()), entry)

    yield put
    await get_redis().delete(key)


def _prices(
    monkeypatch: pytest.MonkeyPatch, pick: Callable[[datetime], _Price | None]
) -> list[datetime]:
    asked: list[datetime] = []

    async def attested(session: Any, *, engine: str, at: datetime) -> dict[str, _Price]:
        assert engine == "pipecat"
        asked.append(at)
        found = pick(at)
        return {} if found is None else {CARRIER_RATE_KEY: found}

    monkeypatch.setattr(carrier_charges, "attested_minute_prices", attested)
    return asked


LONG_AGO = datetime(2026, 1, 1, tzinfo=UTC)


async def test_a_day_with_nothing_stated_is_not_checked(day: Callable[..., Any]) -> None:
    assert await carrier_charges.check_carrier_charges({}) == "nothing"
    await day("", 0, raw="not json")
    assert await carrier_charges.check_carrier_charges({}) == "nothing"
    await day("", 0, raw=json.dumps({"call": "1", "seconds": 1, "at": "2026-12-10T12:00:00"}))
    assert await carrier_charges.check_carrier_charges({}) == "nothing", "a bare time is no instant"


async def test_charges_close_to_our_line_price_are_quiet(
    day: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = _prices(monkeypatch, lambda at: _Price(Decimal("0.40"), LONG_AGO))
    # 75 s is 90 s at our 30-second step: 1.5 minutes, 0.60; 20 s is 0.20.
    await day("0.60", 75)
    await day("0.21", 20, NOON + timedelta(hours=1))
    with alert_scope() as raised:
        assert await carrier_charges.check_carrier_charges({}) == "within:1.25"
    assert raised == [] and len(asked) == 1, "one price read covers a day it did not change"


async def test_charges_far_from_our_line_price_are_alarmed(
    day: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _prices(monkeypatch, lambda at: _Price(Decimal("0.40"), LONG_AGO) if at < NOON else None)
    await day("0.80", 30, NOON - timedelta(hours=1))
    await day("0.10", 30, NOON + timedelta(hours=1))
    with alert_scope() as raised:
        assert await carrier_charges.check_carrier_charges({}) == "apart:300.00"
    assert raised == ["carrier_charge_variance"]


async def test_the_price_a_call_had_at_its_own_instant_is_used(
    day: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    def pick(at: datetime) -> _Price:
        return _Price(Decimal("0.40"), LONG_AGO) if at < NOON else _Price(Decimal("0.80"), NOON)

    asked = _prices(monkeypatch, pick)
    await day("0.20", 30, NOON - timedelta(hours=1))
    await day("0.40", 30, NOON + timedelta(hours=1))
    assert await carrier_charges.check_carrier_charges({}) == "within:0.00"
    assert len(asked) == 3


async def test_a_day_with_no_line_price_is_said_to_be_unchecked(
    day: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _prices(monkeypatch, lambda at: None)
    await day("0.60", 75)
    with alert_scope() as raised:
        assert await carrier_charges.check_carrier_charges({}) == "unpriced"
    assert raised == ["carrier_charges_unchecked"]


async def test_free_calls_compare_equal_and_charges_on_nothing_of_ours_do_not(
    day: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _prices(monkeypatch, lambda at: _Price(Decimal("0.40"), LONG_AGO))
    await day("0", 0)
    assert await carrier_charges.check_carrier_charges({}) == "within:0"
    await day("0.50", 0, NOON + timedelta(minutes=5))
    with alert_scope() as raised:
        assert await carrier_charges.check_carrier_charges({}) == "apart:None"
    assert raised == ["carrier_charge_variance"]


async def test_dollar_charges_are_compared_in_rupees_at_plivos_own_rate(
    day: Callable[..., Any], monkeypatch: pytest.MonkeyPatch, confirm: Callable[..., None]
) -> None:
    _prices(monkeypatch, lambda at: _Price(Decimal("0.376"), LONG_AGO))
    # One minute at ₹0.376 is 0.0047 dollars at Plivo's 80.
    await day("0.0047", 60)
    confirm(charge="USD", rate="80")
    assert await carrier_charges.check_carrier_charges({}) == "within:0.00"
    # The stream's charge is added in rupees too: 0.0047 dollars more doubles it.
    await day("0", 0, streams="0.0047")
    with alert_scope() as raised:
        assert await carrier_charges.check_carrier_charges({}) == "apart:100.00"
    assert raised == ["carrier_charge_variance"]


@pytest.mark.parametrize(
    ("charge", "rate", "call", "streams", "says"),
    [
        # Nobody has confirmed the unit: never a cost alarm, with a hint where there is one.
        (None, None, "0.0047", None, "this looks like dollars, not rupees"),
        (None, "80", "0.376", None, "this looks like rupees, not dollars"),
        (None, "80", "0.05", None, "nobody has recorded what Plivo's call charges are counted in."),
        # Confirmed as one and sitting where the other would put it.
        ("INR", "80", "0.0047", None, "recorded as rupees, and this looks like dollars"),
        ("USD", "80", "0.376", None, "recorded as dollars, and this looks like rupees"),
        # Dollars with no rate to turn them, in the call or only in its stream.
        ("USD", None, "0.0047", None, "Plivo's rupees for one dollar are not recorded"),
        ("INR", None, "0.376", "0.003", "Plivo's rupees for one dollar are not recorded"),
    ],
)
async def test_a_charge_in_doubt_asks_for_its_unit_and_raises_no_cost_alarm(
    day: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
    confirm: Callable[..., None],
    alarms: tuple[dict[str, str], list[str]],
    charge: str | None,
    rate: str | None,
    call: str,
    streams: str | None,
    says: str,
) -> None:
    said, _ = alarms
    _prices(monkeypatch, lambda at: _Price(Decimal("0.376"), LONG_AGO))
    monkeypatch.setattr(get_settings(), "usd_inr_rate_override", True)
    monkeypatch.setattr(get_settings(), "usd_inr_rate", Decimal("95"))
    await day(call, 60, streams=streams)
    confirm(charge=charge, rate=rate)
    assert await carrier_charges.check_carrier_charges({}) == "unit_not_confirmed"
    assert set(said) == {"carrier_unit_not_confirmed"}
    assert says in said["carrier_unit_not_confirmed"]


async def test_a_ledger_that_cannot_be_read_checks_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken:
        async def hgetall(self, key: str) -> dict[str, str]:
            raise ConnectionError("redis down")

    monkeypatch.setattr(carrier_charges, "get_redis", Broken)
    assert await carrier_charges.compare_day(date(2026, 12, 10)) is None


async def test_the_morning_check_reads_platform_prices_without_a_tenant() -> None:
    async with untenanted_session() as session:
        found = await carrier_charges.attested_minute_prices(
            session, engine="pipecat", at=datetime.now(UTC)
        )
    assert isinstance(found, dict)


async def test_a_call_to_a_clients_number_is_charged_as_read_from_its_sub_account(
    ledger: str,
) -> None:
    """D-1126: a call on a client's number is its sub-account's; our account may not hold it."""
    held = await _a_call()
    sub = f"SA{uuid.uuid4().hex[:18].upper()}"
    async with tenant_session(held.tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO carrier_accounts (id, tenant_id, carrier, name, vendor_ref, status) "
                "VALUES (:id, :t, 'plivo', 'whyb-x', :ref, 'active')"
            ),
            {"id": uuid7(), "t": held.tenant_id, "ref": sub},
        )
    record = CarrierCharge(amount=_inr("0.38"), rate=_inr("0.38"), source="record")
    acted: list[str] = []

    class _Main(_Says):
        async def acting_as(self, subaccount: str) -> PlivoCarrier:
            acted.append(subaccount)
            return _Says(_ended(held, charge=record), _usd("0"))

    before = dict(carriers._CARRIERS)
    carriers.install_carrier(_Main(None, None))
    try:
        assert await carrier_charges.read_carrier_charge({"job_try": 1}, _payload(held)) == "noted"
    finally:
        carriers._CARRIERS.clear()
        carriers._CARRIERS.update(before)
    assert acted == [sub]
    assert (await _row(held)).facts().charged is not None
