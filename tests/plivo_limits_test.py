"""Plivo's limits and refusals, in our words: lines full, calls a second, a 429, and a number it
will not call from (`engine/carrier_refusals.py`, `engine/dial_pace.py`).

Plivo is a stand-in over a mock transport answering what its pages say it answers
(`voice/api/calls`, `voice/concepts/account-limits`, `voice/troubleshooting/hangup-causes`, read
11 Dec 2026)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest
from apps.api.agents.service import dial_was_not_placed
from apps.api.core.alerting import alert_scope
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.engine import carrier_refusals, dial_pace, pipecat, vendor_http
from apps.api.engine import voice_records as records
from apps.api.engine.carrier_refusals import (
    NUMBER_NOT_ON_ACCOUNT,
    NUMBER_PAPERS_NOT_ACCEPTED,
    NUMBER_PAPERS_SUSPENDED,
    note_setup_refusal,
    papers_hold,
    plivo_dial_refusal,
    setup_refusal,
)
from apps.api.engine.carriers import PlivoCarrier, lines_were_full, read_event
from apps.api.engine.pipecat import PipecatEngine
from apps.api.engine.vendor_http import (
    LINES_BUSY_CODE,
    EngineRateLimitedError,
    EngineRejectedError,
    vendor_request,
)
from apps.api.reliability.engine_intake_keys import engine_callback_secret
from apps.workers.voice_calls import apply_event
from calevate_shared.engine import CallContext
from sqlalchemy import text
from tests.own_call_loop_test import CALLER, carrier, make_place  # noqa: F401 - fixture
from tests.own_loop_fakes import LOOP_SETTINGS, FakeCarrier

OURS = "+918040000001"
WAY: dict[str, Any] = {
    "to": CALLER,
    "caller_id": OURS,
    "ref": f"pipecat:{uuid.uuid4()}:{uuid.uuid4()}",
    "time_limit_s": 60,
    "movable": False,
}
#: Plivo's own sentences (`voice/api/calls`, India errors), with a number in each.
NOT_RENTED = (
    "from parameter is invalid. +912212345678 is not associated with your account. Use a "
    "phone number rented on your account."
)
NOT_ACCEPTED = (
    "from number +912212345678 cannot place calls as its compliance application is not in "
    "'accepted' status."
)
SUSPENDED = (
    "from number +912212345678 cannot place calls as its compliance application is 'suspended'."
)


@pytest.fixture(autouse=True)
def _plivo_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in LOOP_SETTINGS.items():
        monkeypatch.setattr(get_settings(), name, value)


def _plivo(status: int, body: Any, sent: list[httpx.Request] | None = None) -> PlivoCarrier:
    def handle(request: httpx.Request) -> httpx.Response:
        if sent is not None:
            sent.append(request)
        return httpx.Response(status, json=body)

    return PlivoCarrier(
        httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="https://carrier.test")
    )


async def _refused(plivo: PlivoCarrier) -> ProblemError:
    with pytest.raises(ProblemError) as refused:
        await plivo.dial(**WAY)
    return refused.value


# --- lines full ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "said",
    ["Concurrency Limit Breached", "Series Concurrency Limit Breached for 91140"],
)
async def test_plivos_line_limit_is_lines_busy_and_spends_nobodys_attempt(said: str) -> None:
    refused = await _refused(_plivo(403, {"api_id": "a-1", "error": said}))
    assert refused.code == LINES_BUSY_CODE and not isinstance(refused, EngineRejectedError)
    assert dial_was_not_placed(refused) and pipecat._nobody_rung(refused)


async def test_any_other_403_stays_a_refusal_an_operator_hears_about() -> None:
    refused = await _refused(_plivo(403, {"api_id": "a-1", "error": "IP not in allowlist"}))
    assert isinstance(refused, EngineRejectedError) and refused.vendor_status == 403


async def test_a_vendor_without_a_reader_keeps_its_403_as_a_rejection() -> None:
    """Bolna's path passes no reader, so Plivo's words mean nothing there."""
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(403, json={"error": "Concurrency Limit Breached"})
        ),
        base_url="https://vendor.test",
    )
    with pytest.raises(EngineRejectedError):
        await vendor_request(client, "POST", "/call", engine="bolna", route="/call")


def test_a_reader_ignores_a_body_without_a_sentence() -> None:
    assert plivo_dial_refusal(403, None) is None
    assert plivo_dial_refusal(403, {"error": {"details": {}}}) is None
    assert plivo_dial_refusal(500, {"error": "Concurrency Limit Breached"}) is None


@pytest.mark.parametrize(
    ("fields", "full"),
    [
        ({"HangupCauseName": "Concurrency Limit Breached"}, True),
        ({"HangupCauseCode": "5030"}, True),
        ({"HangupCauseName": "Canceled (Simultaneous dial limit reached)"}, True),
        ({"HangupCauseCode": "1020"}, True),
        ({"HangupCauseName": "Canceled (Out Of Credits)"}, False),
        ({"HangupCauseCode": "4010"}, False),
    ],
)
def test_a_dial_dropped_for_full_lines_is_told_apart_by_its_cause(
    fields: dict[str, str], full: bool
) -> None:
    event = read_event("plivo", {"CallUUID": "c-1", "CallStatus": "completed", **fields})
    assert event is not None and (event.status == "failed" or not full)
    assert lines_were_full("plivo", event.cause) is full
    assert not lines_were_full("exotel", "Concurrency Limit Breached")


async def test_a_queued_dial_dropped_for_full_lines_is_reported_not_placed(
    carrier: FakeCarrier,  # noqa: F811
) -> None:
    place = await make_place()
    handle = await PipecatEngine().start_outbound_call(
        place.ref, CALLER, CallContext(from_e164=place.e164)
    )
    tenant_id, call_id = records.parse_call_ref(handle)
    row = await records.read_call(handle)
    assert row.carrier_call_id is not None
    event = read_event(
        "plivo",
        {"CallUUID": row.carrier_call_id, "CallStatus": "completed", "HangupCauseCode": "5030"},
    )
    assert event is not None
    await apply_event(tenant_id, call_id, event)
    snapshot = await PipecatEngine().get_execution(handle)
    assert (snapshot.status, snapshot.not_placed_reason) == ("failed", "lines_full")


async def test_a_call_that_failed_for_another_cause_is_not_called_lines_full(
    carrier: FakeCarrier,  # noqa: F811
) -> None:
    place = await make_place()
    handle = await PipecatEngine().start_outbound_call(
        place.ref, CALLER, CallContext(from_e164=place.e164)
    )
    tenant_id, call_id = records.parse_call_ref(handle)
    row = await records.read_call(handle)
    event = read_event(
        "plivo",
        {
            "CallUUID": row.carrier_call_id,
            "CallStatus": "completed",
            "HangupCauseName": "Unallocated number",
        },
    )
    assert event is not None
    await apply_event(tenant_id, call_id, event)
    snapshot = await PipecatEngine().get_execution(handle)
    assert (snapshot.status, snapshot.not_placed_reason) == ("failed", None)


# --- the REST throttle ----------------------------------------------------------------------------


def _throttled_then(
    times: int, then: httpx.Response, sent: list[httpx.Request]
) -> Callable[[httpx.Request], httpx.Response]:
    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if len(sent) <= times:
            return httpx.Response(429, json={"api_id": "a-1", "error": "Too Many Requests"})
        return then

    return handle


@pytest.fixture
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(vendor_http.asyncio, "sleep", sleep)
    return slept


async def test_plivos_429_without_retry_after_is_retried_with_backoff(
    _no_sleep: list[float],
) -> None:
    sent: list[httpx.Request] = []
    plivo = PlivoCarrier(
        httpx.AsyncClient(
            transport=httpx.MockTransport(
                _throttled_then(2, httpx.Response(201, json={"request_uuid": "r-9"}), sent)
            ),
            base_url="https://carrier.test",
        )
    )
    assert await plivo.dial(**WAY) == "r-9"
    assert len(sent) == 3 and len(_no_sleep) == 2


async def test_plivos_429_that_does_not_clear_is_a_throttle_not_a_rejection(
    _no_sleep: list[float],
) -> None:
    sent: list[httpx.Request] = []
    plivo = PlivoCarrier(
        httpx.AsyncClient(
            transport=httpx.MockTransport(_throttled_then(99, httpx.Response(201), sent)),
            base_url="https://carrier.test",
        )
    )
    refused = await _refused(plivo)
    assert isinstance(refused, EngineRateLimitedError) and refused.retry_after_s is None
    assert len(sent) == vendor_http.THROTTLE_MAX_ATTEMPTS and dial_was_not_placed(refused)


# --- calls a second -------------------------------------------------------------------------------


async def test_dials_are_spaced_to_the_accounts_calls_a_second(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(dial_pace.asyncio, "sleep", sleep)
    waits = [await dial_pace.take_dial_slot("plivo", 2) for _ in range(3)]
    assert waits[0] == 0
    # One start every half second; Redis's clock moves a little between the three.
    assert 0.4 < waits[1] <= 0.5 and 0.9 < waits[2] <= 1.0
    assert slept == waits[1:]
    # Another carrier keeps its own schedule.
    assert await dial_pace.take_dial_slot("exotel", 2) == 0


async def test_a_dial_whose_turn_is_too_far_off_is_refused_as_a_throttle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(dial_pace.asyncio, "sleep", sleep)
    for _ in range(6):
        await dial_pace.take_dial_slot("plivo", 1)
    with pytest.raises(EngineRateLimitedError) as refused:
        await dial_pace.take_dial_slot("plivo", 1)
    assert refused.value.retry_after_s is not None and refused.value.retry_after_s > 5
    assert dial_was_not_placed(refused.value)


async def test_without_redis_a_dial_goes_unpaced(monkeypatch: pytest.MonkeyPatch) -> None:
    class Down:
        async def eval(self, *_args: Any) -> Any:
            raise ConnectionError("down")

    monkeypatch.setattr(dial_pace, "get_redis", lambda: Down())
    assert await dial_pace.take_dial_slot("plivo", 2) == 0


async def test_a_plivo_dial_takes_its_turn_at_the_consoles_rate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[tuple[str, int]] = []

    async def take(carrier_name: str, per_second: int) -> float:
        asked.append((carrier_name, per_second))
        return 0.0

    monkeypatch.setattr("apps.api.engine.carriers.take_dial_slot", take)
    monkeypatch.setattr(get_settings(), "plivo_calls_per_second", 7)
    assert await _plivo(201, {"request_uuid": "r-1"}).dial(**WAY) == "r-1"
    assert asked == [("plivo", 7)]


async def test_a_plivo_dial_names_where_plivo_goes_when_our_answer_fails() -> None:
    sent: list[httpx.Request] = []
    assert await _plivo(201, {"request_uuid": "r-1"}, sent).dial(**WAY) == "r-1"
    asked = json.loads(sent[0].content)
    fallback = urlsplit(asked["fallback_url"])
    query = dict(parse_qsl(fallback.query))
    assert asked["fallback_method"] == "POST"
    assert fallback.path.endswith("/plivo/answer-fallback")
    assert query["ref"] == WAY["ref"] and query["callback_key"] == engine_callback_secret("pipecat")
    assert CALLER[3:] not in asked["fallback_url"]


# --- a number Plivo will not call from -----------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "code"),
    [
        (NOT_RENTED, NUMBER_NOT_ON_ACCOUNT),
        (NOT_ACCEPTED, NUMBER_PAPERS_NOT_ACCEPTED),
        (SUSPENDED, NUMBER_PAPERS_SUSPENDED),
    ],
)
async def test_each_indian_refusal_of_a_number_has_its_own_code(said: str, code: str) -> None:
    refused = await _refused(_plivo(400, {"api_id": "a-1", "error": said}))
    assert refused.code == code and refused.status == 422
    assert "Plivo" not in refused.detail and "+91" not in refused.detail
    assert dial_was_not_placed(refused) and pipecat._nobody_rung(refused)


async def test_any_other_400_is_still_the_generic_refusal() -> None:
    refused = await _refused(_plivo(400, {"api_id": "a-1", "error": "to parameter is invalid"}))
    assert isinstance(refused, EngineRejectedError) and refused.vendor_status == 400


async def _application(tenant_id: uuid.UUID) -> tuple[str, str | None] | None:
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT status, filed_by FROM number_applications WHERE account = 'plivo' "
                    "AND tenant_id = :t"
                ),
                {"t": tenant_id},
            )
        ).first()
    return None if row is None else (str(row[0]), str(row[1]))


async def test_a_suspension_holds_the_business_until_an_operator_clears_it(
    carrier: FakeCarrier,  # noqa: F811
) -> None:
    place = await make_place()
    carrier.refuse = setup_refusal(NUMBER_PAPERS_SUSPENDED)
    with alert_scope() as raised, pytest.raises(ProblemError) as refused:
        await PipecatEngine().start_outbound_call(
            place.ref, CALLER, CallContext(from_e164=place.e164)
        )
    assert refused.value.code == NUMBER_PAPERS_SUSPENDED
    assert "carrier_number_papers_suspended" in raised
    assert await _application(place.tenant) == ("suspended", "hand")

    # Plivo is not asked again: the hold refuses first.
    carrier.refuse = None
    with pytest.raises(ProblemError) as held:
        await PipecatEngine().start_outbound_call(
            place.ref, CALLER, CallContext(from_e164=place.e164)
        )
    assert held.value.code == NUMBER_PAPERS_SUSPENDED and carrier.dials == []

    async with tenant_session(place.tenant) as session:
        await session.execute(
            text("UPDATE number_applications SET status = 'accepted' WHERE tenant_id = :t"),
            {"t": place.tenant},
        )
    await PipecatEngine().start_outbound_call(place.ref, CALLER, CallContext(from_e164=place.e164))
    assert len(carrier.dials) == 1


async def test_a_suspension_moves_an_existing_application_and_keeps_its_filing(
    carrier: FakeCarrier,  # noqa: F811
) -> None:
    place = await make_place()
    async with tenant_session(place.tenant) as session:
        await session.execute(
            text(
                "INSERT INTO number_applications (id, tenant_id, account, status, vendor_ref, "
                "filed_by, sent_at) VALUES (:id, :t, 'plivo', 'accepted', 'app-1', 'request', "
                "now())"
            ),
            {"id": uuid.uuid4(), "t": place.tenant},
        )
    await note_setup_refusal(
        setup_refusal(NUMBER_PAPERS_SUSPENDED), tenant_id=place.tenant, caller_id=place.e164
    )
    assert await _application(place.tenant) == ("suspended", "request")


async def test_a_suspension_of_a_line_that_is_not_the_business_holds_nobody(
    carrier: FakeCarrier,  # noqa: F811
) -> None:
    place = await make_place()
    with alert_scope() as raised:
        await note_setup_refusal(
            setup_refusal(NUMBER_PAPERS_SUSPENDED), tenant_id=place.tenant, caller_id=OURS
        )
    assert raised == ["carrier_number_papers_suspended"]
    assert await _application(place.tenant) is None
    assert await papers_hold(place.tenant, OURS) is None


@pytest.mark.parametrize(
    ("code", "alarm"),
    [
        (NUMBER_NOT_ON_ACCOUNT, "carrier_number_not_on_account"),
        (NUMBER_PAPERS_NOT_ACCEPTED, "carrier_number_papers_not_accepted"),
    ],
)
async def test_the_other_refusals_are_alarmed_and_hold_nothing(
    carrier: FakeCarrier,  # noqa: F811
    code: str,
    alarm: str,
) -> None:
    place = await make_place()
    carrier.refuse = setup_refusal(code)
    with alert_scope() as raised, pytest.raises(ProblemError):
        await PipecatEngine().start_outbound_call(
            place.ref, CALLER, CallContext(from_e164=place.e164)
        )
    assert alarm in raised and await _application(place.tenant) is None


async def test_a_refusal_that_is_not_about_set_up_is_not_alarmed_here(
    carrier: FakeCarrier,  # noqa: F811
) -> None:
    place = await make_place()
    with alert_scope() as raised:
        await carrier_refusals.note_setup_refusal(
            ProblemError(kind="transient", code=LINES_BUSY_CODE, title="t", detail="d"),
            tenant_id=place.tenant,
            caller_id=place.e164,
        )
    assert raised == []
