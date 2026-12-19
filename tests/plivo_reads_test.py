"""Reads of our Plivo account: recordings it holds, its published India prices, and what kind
of line a campaign number is. Plivo is a mock transport throughout."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import unquote

import httpx
import pytest
from apps.api.billing.cost_attestations import attest_cost
from apps.api.billing.engine_minutes import attest_engine_minute_price
from apps.api.campaigns import line_types
from apps.api.compliance.audit import write_audit
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.core.vendor_money import VendorAmount
from apps.api.db.session import untenanted_session
from apps.api.engine import carriers, plivo_reads
from apps.api.engine.carriers import PlivoCarrier
from apps.api.engine.plivo_reads import LookupRefusedError, PlivoLookup
from apps.api.engine.vendor_http import EngineRejectedError
from apps.api.main import app
from apps.api.ops import carrier_list_price, carrier_recordings_routes
from apps.api.ops.carrier_recordings_routes import delete_confirmation
from apps.workers import plivo_reads as jobs
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from tests.campaign_controls_test import _account, _campaign
from tests.campaign_controls_test import _client as campaigns_client
from tests.model_pricing_test import _purge_table
from tests.own_loop_fakes import LOOP_SETTINGS
from whyb_shared.config import Settings

_NOTE = "plivo-reads-test fixture"
NOW = datetime(2026, 12, 11, 6, 41, tzinfo=UTC)
Answer = Callable[[httpx.Request], httpx.Response]


@pytest.fixture(autouse=True)
def _deployment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in LOOP_SETTINGS.items():
        monkeypatch.setattr(get_settings(), name, value)


@pytest.fixture
def raised(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, dict[str, str]]]:
    seen: list[tuple[str, str, dict[str, str]]] = []

    def collect(_stage: str, code: str, *, detail: str | None = None, **ids: str) -> None:
        seen.append((code, detail or "", ids))

    monkeypatch.setattr(jobs, "alert", collect)
    return seen


#: Client sub-accounts (D-1126) the stand-in account holds; none unless a test adds one.
SUBS: dict[str, Answer] = {}


def _carrier(answer: Answer, sent: list[httpx.Request]) -> PlivoCarrier:
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/v1/Account/MATEST/Subaccount/"):
            sub = path.removeprefix("/v1/Account/MATEST/Subaccount/").strip("/")
            rows = [{"auth_id": a, "auth_token": f"t-{a}", "enabled": True} for a in SUBS]
            if sub:
                return httpx.Response(200, json=next(r for r in rows if r["auth_id"] == sub))
            return httpx.Response(200, json={"objects": rows, "meta": {"total_count": len(rows)}})
        sent.append(request)
        for sub, sub_answer in SUBS.items():
            if f"/Account/{sub}/" in path:
                return sub_answer(request)
        return answer(request)

    return PlivoCarrier(
        httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="https://carrier.test")
    )


def _held(monkeypatch: pytest.MonkeyPatch, answer: Answer) -> list[httpx.Request]:
    sent: list[httpx.Request] = []
    monkeypatch.setitem(carriers._CARRIERS, "plivo", _carrier(answer, sent))
    return sent


def _row(n: int, **extra: Any) -> dict[str, Any]:
    return {
        "recording_id": f"rec-{n}",
        "call_uuid": f"call-{n}",
        "add_time": "2026-12-10 16:15:15.852059+05:30",
        "recording_duration_ms": "345100.00000",
        "recording_format": "mp3",
        "recording_type": "normal",
        "recording_url": f"https://media.example.test/{n}.mp3",
        "from_number": "919876500011",
        **extra,
    }


def _pages(rows: list[dict[str, Any]], total: int | None = None) -> Answer:
    def answer(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params.get("offset", "0"))
        return httpx.Response(
            200,
            json={
                "meta": {"total_count": len(rows) if total is None else total},
                "objects": rows[offset : offset + plivo_reads.PAGE],
            },
        )

    return answer


# --- the engine reads -------------------------------------------------------------------------


async def test_recordings_are_listed_over_the_documented_window_page_by_page() -> None:
    sent: list[httpx.Request] = []
    rows = [_row(n) for n in range(25)] + [{"recording_id": ""}]
    listed = await plivo_reads.list_recordings(now=NOW, client=_carrier(_pages(rows), sent))
    assert [r.url.path for r in sent] == ["/v1/Account/MATEST/Recording/"] * 2
    first = sent[0].url.params
    assert first["add_time__gte"] == "2026-11-12 06:41" and first["limit"] == "20"
    assert [r.url.params["offset"] for r in sent] == ["0", "20"]
    assert listed.total == 26 and len(listed.recordings) == 25
    one = listed.recordings[0]
    assert (one.recording_id, one.call_id, one.duration_s, one.kind) == (
        "rec-0",
        "call-0",
        345,
        "normal",
    )
    assert one.added_at == datetime(2026, 12, 10, 10, 45, 15, 852059, tzinfo=UTC)
    assert not hasattr(one, "recording_url")


async def test_a_listing_stops_at_the_page_bound_and_reads_odd_fields_as_absent() -> None:
    sent: list[httpx.Request] = []
    rows = [_row(n, add_time="soon", recording_duration_ms="x") for n in range(400)]
    rows[0] = _row(0, add_time="2026-12-10 16:15:15", recording_duration_ms=True)
    listed = await plivo_reads.list_recordings(now=NOW, client=_carrier(_pages(rows), sent))
    assert len(sent) == plivo_reads.MOST_PAGES and listed.total == 400
    assert listed.recordings[0].added_at is None and listed.recordings[0].duration_s is None
    assert listed.recordings[1].added_at is None and listed.recordings[1].duration_s is None


async def test_a_listing_without_meta_counts_what_it_read() -> None:
    sent: list[httpx.Request] = []

    def answer(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"meta": "none", "objects": [_row(1), "junk"]})

    listed = await plivo_reads.list_recordings(now=NOW, client=_carrier(answer, sent))
    assert listed.total == 1


async def test_one_recording_is_read_and_an_absent_one_is_none() -> None:
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/rec-1/"):
            return httpx.Response(200, json=_row(1))
        return httpx.Response(404, json={"error": "not found"})

    client = _carrier(answer, sent)
    found = await plivo_reads.get_recording("rec-1", client=client)
    assert found is not None and found.call_id == "call-1"
    assert await plivo_reads.get_recording("rec-2", client=client) is None
    with pytest.raises(ValueError):
        await plivo_reads.get_recording(" ", client=client)


async def test_a_recording_is_deleted_once_and_a_refusal_is_raised() -> None:
    sent: list[httpx.Request] = []
    answers = iter(
        [httpx.Response(204), httpx.Response(404, json={}), httpx.Response(403, json={})]
    )
    client = _carrier(lambda _request: next(answers), sent)
    assert await plivo_reads.delete_recording("rec-1", client=client) is True
    assert await plivo_reads.delete_recording("rec-1", client=client) is False
    with pytest.raises(EngineRejectedError):
        await plivo_reads.delete_recording("rec-1", client=client)
    assert {r.method for r in sent} == {"DELETE"}
    assert sent[0].url.path == "/v1/Account/MATEST/Recording/rec-1/"


async def test_the_india_price_list_is_read_as_plivo_states_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "plivo_price_list_currency", None)
    sent: list[httpx.Request] = []
    body = {
        "country_iso": "IN",
        "phone_numbers": {"local": {"rate": "2.50000"}},
        "voice": {
            "inbound": {"local": {"rate": "0.00850"}},
            "outbound": {"local": {"rate": 0.0075}, "rates": []},
        },
    }
    client = _carrier(lambda _request: httpx.Response(200, json=body), sent)
    listed = await plivo_reads.india_price_list(client=client)
    assert sent[0].url.params["country_iso"] == "IN"
    assert listed.inbound_per_min == VendorAmount(Decimal("0.00850"), None)
    assert listed.outbound_per_min == VendorAmount(Decimal("0.0075"), None)
    assert listed.number_month == VendorAmount(Decimal("2.50000"), None)
    assert (listed.currency, listed.currency_from) == (None, None)


async def test_a_price_list_naming_its_currency_or_missing_figures_says_so() -> None:
    sent: list[httpx.Request] = []
    body = {"currency": "inr", "voice": {"inbound": "x", "outbound": {"local": {"rate": "NaN"}}}}
    client = _carrier(lambda _request: httpx.Response(200, json=body), sent)
    listed = await plivo_reads.india_price_list(client=client)
    assert listed.currency == "INR"
    assert (listed.inbound_per_min, listed.outbound_per_min, listed.number_month) == (
        None,
        None,
        None,
    )


def _lookup(answer: Answer, sent: list[httpx.Request]) -> PlivoLookup:
    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return answer(request)

    return PlivoLookup(
        httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="https://lookup.test")
    )


async def test_lookup_names_a_line_type() -> None:
    sent: list[httpx.Request] = []
    body = {"phone_number": "+919876500011", "carrier": {"type": "mobile", "name": "Jio"}}
    found = await _lookup(lambda _r: httpx.Response(200, json=body), sent).line_type(
        "+919876500011"
    )
    assert found.line_type == "mobile"
    assert unquote(sent[0].url.path) == "/v1/Number/+919876500011"
    assert sent[0].url.params["type"] == "carrier"


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(403, json={"error_code": 403, "message": "Account is forbidden"}),
        httpx.Response(200, json={"carrier": {"type": "satellite"}}),
        httpx.Response(200, json={"phone_number": "+919876500011"}),
    ],
)
async def test_lookup_refuses_a_refusal_or_an_answer_without_a_line_type(
    response: httpx.Response,
) -> None:
    with pytest.raises(LookupRefusedError):
        await _lookup(lambda _r: response, []).line_type("+919876500011")


async def test_lookup_without_keys_is_refused_and_builds_its_own_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    held = PlivoLookup()
    first = held._http()
    assert str(first.base_url) == "https://lookup.plivo.com" and held._http() is first
    monkeypatch.setattr(get_settings(), "plivo_auth_token", None)
    with pytest.raises(LookupRefusedError):
        await held.line_type("+919876500011")
    assert plivo_reads.lookup() is plivo_reads.lookup()


# --- the recording sweep ----------------------------------------------------------------------


async def test_the_sweep_skips_without_keys(
    monkeypatch: pytest.MonkeyPatch, raised: list[Any]
) -> None:
    monkeypatch.setattr(get_settings(), "plivo_auth_id", None)
    assert await jobs.sweep_carrier_recordings({}) == "skipped"
    assert raised == []


async def test_the_sweep_is_quiet_when_plivo_holds_nothing(
    monkeypatch: pytest.MonkeyPatch, raised: list[Any]
) -> None:
    _held(monkeypatch, _pages([]))
    assert await jobs.sweep_carrier_recordings({}) == "none"
    assert raised == []


async def test_the_sweep_alarms_with_the_count_and_call_ids_and_no_link(
    monkeypatch: pytest.MonkeyPatch, raised: list[Any]
) -> None:
    _held(monkeypatch, _pages([_row(n) for n in range(12)], total=40))
    assert await jobs.sweep_carrier_recordings({}) == "found"
    [(code, detail, ids)] = raised
    assert code == "plivo_recordings_found" and ids == {"count": "40"}
    assert "call-0" in detail and "and 2 more" in detail
    assert "http" not in detail and "9876500011" not in detail


async def test_the_sweep_alarms_on_recordings_without_call_ids(
    monkeypatch: pytest.MonkeyPatch, raised: list[Any]
) -> None:
    _held(monkeypatch, _pages([_row(1, call_uuid=None)]))
    assert await jobs.sweep_carrier_recordings({}) == "found"
    assert "unnamed" in raised[0][1] and "more" not in raised[0][1]


# --- the price check --------------------------------------------------------------------------


@pytest.fixture
async def attested() -> AsyncIterator[Callable[[str, str], Any]]:
    async def attest(minute: str, rent: str) -> None:
        actor = uuid.uuid4()
        at = datetime.now(UTC) - timedelta(seconds=30, microseconds=uuid.uuid4().int % 10**6)
        async with untenanted_session() as session:
            await session.execute(
                text(
                    "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                    "VALUES (:id, 'Prices', 'superadmin', now(), now())"
                ),
                {"id": actor},
            )
            await attest_engine_minute_price(
                session,
                engine="pipecat",
                rate_key="carrier",
                inr_per_min=Decimal(minute),
                effective_from=at,
                source_note=_NOTE,
                actor_id=actor,
            )
            await attest_cost(
                session,
                subject="carrier_number_month",
                value=Decimal(rent),
                effective_from=at,
                source_note=_NOTE,
                actor_id=actor,
            )

    yield attest
    engine = create_async_engine(Settings().alembic_database_url or "")
    try:
        async with engine.begin() as conn:
            await _purge_table(conn, "platform_engine_minute_prices", "source_note", [_NOTE])
            await _purge_table(conn, "platform_cost_attestations", "source_note", [_NOTE])
    finally:
        await engine.dispose()


def _prices(inbound: str, outbound: str, rent: str, **extra: Any) -> Answer:
    body = {
        "phone_numbers": {"local": {"rate": rent}},
        "voice": {
            "inbound": {"local": {"rate": inbound}},
            "outbound": {"local": {"rate": outbound}},
        },
        **extra,
    }
    return lambda _request: httpx.Response(200, json=body)


async def test_the_price_check_skips_without_keys(
    monkeypatch: pytest.MonkeyPatch, raised: list[Any]
) -> None:
    monkeypatch.setattr(get_settings(), "plivo_auth_token", None)
    assert await jobs.check_carrier_prices({}) == "skipped"


async def test_prices_in_an_unknown_currency_are_kept_and_not_compared(
    monkeypatch: pytest.MonkeyPatch, raised: list[Any]
) -> None:
    monkeypatch.setattr(get_settings(), "plivo_price_list_currency", None)
    _held(monkeypatch, _prices("0.0085", "0.0075", "1.00"))
    assert await jobs.check_carrier_prices({}) == "not_compared"
    assert raised[0][0] == "plivo_price_not_compared" and raised[0][2] == {"currency": "unknown"}
    kept = await carrier_list_price.last_reading()
    assert kept is not None and kept.outbound_per_min == "0.0075" and kept.currency is None


async def test_prices_stated_in_dollars_are_not_compared_with_rupees(
    monkeypatch: pytest.MonkeyPatch, raised: list[Any]
) -> None:
    monkeypatch.setattr(get_settings(), "plivo_price_list_currency", "INR")
    _held(monkeypatch, _prices("0.0085", "0.0075", "1.00", currency="USD"))
    assert await jobs.check_carrier_prices({}) == "not_compared"
    assert "Plivo's rupees for one dollar are not recorded" in raised[0][1]
    kept = await carrier_list_price.last_reading()
    assert kept is not None and (kept.currency, kept.currency_from) == ("USD", "answer")


async def test_dollar_prices_are_compared_in_rupees_at_plivos_own_rate(
    monkeypatch: pytest.MonkeyPatch, raised: list[Any], attested: Any
) -> None:
    await attested("0.376", "200")
    monkeypatch.setattr(get_settings(), "plivo_price_list_currency", "USD")
    monkeypatch.setattr(get_settings(), "plivo_inr_per_usd", Decimal("80"))
    _held(monkeypatch, _prices("0.0047", "0.0047", "2.5"))
    assert await jobs.check_carrier_prices({}) == "same"
    _held(monkeypatch, _prices("0.0047", "0.0047", "3.1"))
    assert await jobs.check_carrier_prices({}) == "drift"
    assert [code for code, _, _ in raised] == ["plivo_price_drift"]
    assert "number rent ₹248.0 against ₹200" in raised[0][1]
    kept = await carrier_list_price.last_reading()
    assert kept is not None and kept.number_month == "3.1", "kept as Plivo stated it"


async def test_prices_recorded_as_rupees_that_look_like_dollars_ask_first(
    monkeypatch: pytest.MonkeyPatch, raised: list[Any], attested: Any
) -> None:
    await attested("0.376", "200")
    monkeypatch.setattr(get_settings(), "plivo_price_list_currency", "INR")
    monkeypatch.setattr(get_settings(), "plivo_inr_per_usd", Decimal("80"))
    _held(monkeypatch, _prices("0.0047", "0.0047", "2.5"))
    assert await jobs.check_carrier_prices({}) == "not_compared"
    [(code, detail, _)] = raised
    assert code == "plivo_price_not_compared"
    assert "recorded as rupees" in detail and "look like dollars" in detail


async def test_rupee_prices_within_the_tolerance_raise_nothing(
    monkeypatch: pytest.MonkeyPatch, raised: list[Any], attested: Any
) -> None:
    await attested("0.38", "200")
    monkeypatch.setattr(get_settings(), "plivo_price_list_currency", "INR")
    _held(monkeypatch, _prices("0.40", "0.38", "210"))
    assert await jobs.check_carrier_prices({}) == "same"
    assert raised == []


async def test_rupee_prices_past_the_tolerance_alarm_and_never_reach_a_cost(
    monkeypatch: pytest.MonkeyPatch, raised: list[Any], attested: Any
) -> None:
    await attested("0.38", "200")
    monkeypatch.setattr(get_settings(), "plivo_price_list_currency", "INR")
    monkeypatch.setattr(get_settings(), "plivo_price_drift_pct", 5)
    _held(monkeypatch, _prices("0.38", "0.45", "260"))
    assert await jobs.check_carrier_prices({}) == "drift"
    [(code, detail, ids)] = raised
    assert code == "plivo_price_drift" and ids == {"figures": "2"}
    assert "outbound minute ₹0.45" in detail and "number rent ₹260" in detail
    assert "inbound" not in detail
    async with untenanted_session() as session:
        rows = (
            await session.execute(
                text("SELECT count(*) FROM platform_engine_minute_prices WHERE inr_per_min = 0.45")
            )
        ).scalar_one()
    assert rows == 0


def test_a_figure_with_nothing_to_compare_never_drifts() -> None:
    assert not jobs._drifted(None, Decimal(1), 10)
    assert not jobs._drifted(Decimal(1), None, 10)
    assert not jobs._drifted(Decimal(1), Decimal(0), 10)
    assert jobs._drifted(Decimal("1.2"), Decimal(1), 10)


async def test_the_price_screen_shows_the_last_reading_beside_the_attested(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await get_redis().delete(carrier_list_price.KEY)
    token = await _admin_token()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as client:
        before = await client.get("/v1/ops/engine-minute-prices", headers=_bearer(token))
        await carrier_list_price.keep(
            carrier_list_price.ListPriceReading(
                inbound_per_min="0.0085",
                outbound_per_min="0.0075",
                number_month="1.00",
                currency=None,
                currency_from=None,
                read_at=NOW.isoformat(),
            )
        )
        after = await client.get("/v1/ops/engine-minute-prices", headers=_bearer(token))
    assert before.status_code == 200 and before.json()["carrier_list_price"] is None
    shown = after.json()["carrier_list_price"]
    assert shown["outbound_per_min"] == "0.0075" and shown["currency"] is None


async def test_a_malformed_or_unreachable_reading_is_no_reading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await get_redis().set(carrier_list_price.KEY, json.dumps({"nope": 1}))
    assert await carrier_list_price.last_reading() is None
    await get_redis().set(carrier_list_price.KEY, "not json")
    assert await carrier_list_price.last_reading() is None

    class Broken:
        async def get(self, _key: str) -> None:
            from redis.exceptions import ConnectionError as RedisDown

            raise RedisDown("down")

    monkeypatch.setattr(carrier_list_price, "get_redis", Broken)
    assert await carrier_list_price.last_reading() is None


# --- the recordings screen --------------------------------------------------------------------


async def _admin_token() -> str:
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Recordings', 'superadmin', now(), now())"
            ),
            {"id": admin_id},
        )
    return f"dev:admin:{admin_id}"


def _bearer(token: str, **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", **extra}


async def test_the_recordings_screen_lists_and_deletes_one_behind_step_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deleted: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "DELETE":
            deleted.append(path)
            return httpx.Response(204)
        if path.endswith("/Recording/"):
            return _pages([_row(1)])(request)
        if path.endswith("/rec-1/"):
            return httpx.Response(200, json=_row(1))
        return httpx.Response(404, json={})

    _held(monkeypatch, answer)
    token = await _admin_token()
    started = datetime.now(UTC)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as client:
        listed = await client.get("/v1/ops/carrier-recordings", headers=_bearer(token))
        one = await client.get("/v1/ops/carrier-recordings/rec-1", headers=_bearer(token))
        absent = await client.get("/v1/ops/carrier-recordings/rec-9", headers=_bearer(token))
        bare = await client.delete("/v1/ops/carrier-recordings/rec-1", headers=_bearer(token))
        wrong = await client.delete(
            "/v1/ops/carrier-recordings/rec-1",
            headers=_bearer(token, **{"X-Confirm-Action": delete_confirmation("rec-2")}),
        )
        gone = await client.delete(
            "/v1/ops/carrier-recordings/rec-9",
            headers=_bearer(token, **{"X-Confirm-Action": delete_confirmation("rec-9")}),
        )
        done = await client.delete(
            "/v1/ops/carrier-recordings/rec-1",
            headers=_bearer(token, **{"X-Confirm-Action": delete_confirmation("rec-1")}),
        )
    assert listed.status_code == 200, listed.text
    assert listed.json()["connected"] is True and listed.json()["total"] == 1
    assert "recording_url" not in listed.json()["recordings"][0]
    assert one.status_code == 200 and one.json()["call_id"] == "call-1"
    assert absent.status_code == 404 and gone.status_code == 404
    assert bare.status_code >= 400 and wrong.status_code >= 400
    assert done.status_code == 200, done.text
    assert deleted == ["/v1/Account/MATEST/Recording/rec-1/"]
    async with untenanted_session() as session:
        audited = dict(
            (
                await session.execute(
                    text(
                        "SELECT action, count(*) FROM audit_log "
                        "WHERE action LIKE 'platform.carrier_recording_%'"
                        " AND object_id = 'rec-1' AND at >= :t GROUP BY action"
                    ),
                    {"t": started},
                )
            ).all()
        )
    # One row for the look (the absent one discloses nothing), and the delete asked and done.
    assert audited == {
        "platform.carrier_recording_read": 1,
        "platform.carrier_recording_deleted_requested": 1,
        "platform.carrier_recording_deleted": 1,
    }


async def test_a_recording_gone_between_reading_and_deleting_is_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []

    async def gone(recording_id: str, *, subaccount: str | None = None) -> bool:
        # Nobody else's audited write waits while the vendor answers.
        async with untenanted_session() as session:
            await session.execute(text("SET LOCAL lock_timeout = '1s'"))
            await write_audit(session, action="test.while_the_vendor_answers")
        asked.append(recording_id)
        return False

    _held(monkeypatch, lambda _request: httpx.Response(200, json=_row(1)))
    monkeypatch.setattr(carrier_recordings_routes, "delete_recording", gone)
    token = await _admin_token()
    started = datetime.now(UTC)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as client:
        done = await client.delete(
            "/v1/ops/carrier-recordings/rec-1",
            headers=_bearer(token, **{"X-Confirm-Action": delete_confirmation("rec-1")}),
        )
    assert done.status_code == 404
    assert done.json()["type"].endswith("/carrier_recording_not_found")
    assert asked == ["rec-1"]
    async with untenanted_session() as session:
        rows = await session.execute(
            text(
                "SELECT action FROM audit_log WHERE object_id = 'rec-1' AND at >= :t "
                "AND action LIKE 'platform.carrier_recording_deleted%'"
            ),
            {"t": started},
        )
        # Asked for and not done: no row says it was deleted.
        assert list(rows.scalars()) == ["platform.carrier_recording_deleted_requested"]


async def test_the_recordings_screen_without_keys_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "plivo_auth_id", None)
    token = await _admin_token()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as client:
        listed = await client.get("/v1/ops/carrier-recordings", headers=_bearer(token))
        one = await client.get("/v1/ops/carrier-recordings/rec-1", headers=_bearer(token))
    assert listed.status_code == 200 and listed.json()["connected"] is False
    assert one.status_code >= 400 and one.json()["type"].endswith("/carrier_not_configured")


# --- the landline lookup ----------------------------------------------------------------------


class _Lookup:
    def __init__(self, kinds: dict[str, str], refuse: bool = False) -> None:
        self.kinds = kinds
        self.refuse = refuse
        self.asked: list[str] = []

    async def line_type(self, e164: str) -> plivo_reads.LineLookup:
        self.asked.append(e164)
        if self.refuse:
            raise LookupRefusedError("status 403")
        return plivo_reads.LineLookup(line_type=self.kinds.get(e164, "mobile"))  # type: ignore[arg-type]


@pytest.fixture
async def switched_on(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    monkeypatch.setattr(get_settings(), "plivo_lookup_on", True)
    await get_redis().delete(line_types.STOOD_DOWN_KEY)
    yield
    await get_redis().delete(line_types.STOOD_DOWN_KEY)


async def _queued(campaign_id: uuid.UUID) -> int:
    async with untenanted_session() as session:
        return int(
            (
                await session.execute(
                    text(
                        "SELECT count(*) FROM outbox_messages WHERE job = :j "
                        "AND payload->>'campaign_id' = :c"
                    ),
                    {"j": line_types.LOOKUP_JOB, "c": str(campaign_id)},
                )
            ).scalar_one()
        )


async def test_an_upload_queues_its_lookup_only_while_the_switch_is_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    account = await _account()
    monkeypatch.setattr(get_settings(), "plivo_lookup_on", False)
    quiet = await _campaign(account, contacts=2)
    monkeypatch.setattr(get_settings(), "plivo_lookup_on", True)
    checked = await _campaign(account, contacts=2)
    assert await _queued(quiet) == 0 and await _queued(checked) == 1


async def test_each_number_is_looked_up_once_and_landlines_are_counted_and_left_out(
    monkeypatch: pytest.MonkeyPatch, switched_on: None, raised: list[Any]
) -> None:
    account = await _account()
    campaign_id = await _campaign(account, contacts=3)
    fake = _Lookup({"+919876500001": "fixed"})
    monkeypatch.setattr(jobs, "lookup", lambda: fake)
    payload = {"tenant_id": str(account.tenant_id), "campaign_id": str(campaign_id)}
    assert await jobs.look_up_campaign_lines({}, payload) == "done"
    assert await jobs.look_up_campaign_lines({}, payload) == "done"
    assert len(fake.asked) == 3
    key = line_types.cache_key(account.tenant_id, "+919876500001")
    assert "9876500001" not in key and await get_redis().ttl(key) > 170 * 86400
    async with campaigns_client() as client:
        counted = await client.get(
            f"/v1/campaigns/{campaign_id}/landlines", headers=account.headers
        )
        dropped = await client.post(
            f"/v1/campaigns/{campaign_id}/landlines/leave-out", headers=account.headers
        )
        again = await client.get(f"/v1/campaigns/{campaign_id}/landlines", headers=account.headers)
        missing = await client.get(
            f"/v1/campaigns/{uuid.uuid4()}/landlines", headers=account.headers
        )
        none_left = await client.post(
            f"/v1/campaigns/{campaign_id}/landlines/leave-out", headers=account.headers
        )
    assert counted.json() == {"landlines": 1, "checked": 3, "total": 3, "checking": True}
    assert dropped.json() == {"left_out": 1, "already": 0, "malformed": 0}
    assert again.json()["landlines"] == 0 and again.json()["total"] == 2
    assert missing.status_code == 404
    assert none_left.json()["left_out"] == 0
    assert raised == []


async def test_a_refusal_stands_the_lookup_down_and_alarms_once(
    monkeypatch: pytest.MonkeyPatch, switched_on: None, raised: list[Any]
) -> None:
    account = await _account()
    campaign_id = await _campaign(account, contacts=2)
    fake = _Lookup({}, refuse=True)
    monkeypatch.setattr(jobs, "lookup", lambda: fake)
    payload = {"tenant_id": str(account.tenant_id), "campaign_id": str(campaign_id)}
    assert await jobs.look_up_campaign_lines({}, payload) == "stood_down"
    async with untenanted_session() as session:
        assert await line_types.stand_down(session) is False
        assert await line_types.lookup_switched_on(session) is False
    assert await jobs.look_up_campaign_lines({}, payload) == "off"
    assert [code for code, _detail, _ids in raised] == ["plivo_lookup_stood_down"]
    assert len(fake.asked) == 1
    # A new save of the switch is a new revision, which re-arms it.
    await get_redis().set(line_types.STOOD_DOWN_KEY, "-1")
    async with untenanted_session() as session:
        assert await line_types.lookup_switched_on(session) is True


async def test_the_lookup_is_off_while_the_switch_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "plivo_lookup_on", False)
    payload = {"tenant_id": str(uuid.uuid4()), "campaign_id": str(uuid.uuid4())}
    assert await jobs.look_up_campaign_lines({}, payload) == "off"


async def test_a_long_list_queues_the_rest_when_the_budget_runs_out(
    monkeypatch: pytest.MonkeyPatch, switched_on: None
) -> None:
    account = await _account()
    campaign_id = await _campaign(account, contacts=2)
    queued: list[tuple[str, Any]] = []

    async def enqueue(job: str, payload: Any, *, job_id: str) -> str:
        queued.append((job, payload))
        return job_id

    monkeypatch.setattr(jobs, "enqueue", enqueue)
    monkeypatch.setattr(jobs, "LOOKUP_BUDGET_S", -1.0)
    monkeypatch.setattr(jobs, "lookup", lambda: _Lookup({}))
    payload = {"tenant_id": str(account.tenant_id), "campaign_id": str(campaign_id)}
    assert await jobs.look_up_campaign_lines({}, payload) == "more"
    assert queued == [(jobs.LOOKUP_JOB, payload)]


def test_the_job_is_queued_under_the_name_it_is_registered_by() -> None:
    assert jobs.LOOKUP_JOB == line_types.LOOKUP_JOB == jobs.look_up_campaign_lines.__name__


async def test_known_types_of_no_numbers_asks_nothing() -> None:
    assert await line_types.known_types(uuid.uuid4(), []) == {}


def test_a_line_type_key_differs_per_client() -> None:
    phone = "+919876500001"
    assert line_types.cache_key(uuid.uuid4(), phone) != line_types.cache_key(uuid.uuid4(), phone)


# --- each client's own sub-account (D-1126) ---------------------------------------------------

SUB = "SA2025RK4E639VJFZAMM"


@pytest.fixture
def one_sub(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setitem(SUBS, SUB, lambda _request: httpx.Response(404, json={}))
    yield


async def test_a_sub_accounts_recordings_are_listed_with_its_filter_and_taken_once(
    one_sub: None,
) -> None:
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("subaccount") == SUB:
            return _pages([_row(1), _row(2)])(request)
        return _pages([_row(1)])(request)

    listed = await plivo_reads.list_recordings(now=NOW, client=_carrier(answer, sent))
    assert sorted(r.recording_id for r in listed.recordings) == ["rec-1", "rec-2"]
    assert {r.subaccount for r in listed.recordings} == {SUB}
    assert listed.total == 2


async def test_a_sub_accounts_recording_is_read_and_deleted_as_that_sub_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []

    def sub_answer(request: httpx.Request) -> httpx.Response:
        asked.append(f"{request.method} {request.url.path}")
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(200, json=_row(7))

    monkeypatch.setitem(SUBS, SUB, sub_answer)
    sent: list[httpx.Request] = []
    client = _carrier(lambda _request: httpx.Response(404, json={}), sent)
    found = await plivo_reads.get_recording("rec-7", client=client)
    assert found is not None and found.subaccount == SUB
    assert await plivo_reads.delete_recording("rec-7", client=client, subaccount=SUB)
    assert asked == [
        f"GET /v1/Account/{SUB}/Recording/rec-7/",
        f"DELETE /v1/Account/{SUB}/Recording/rec-7/",
    ]
