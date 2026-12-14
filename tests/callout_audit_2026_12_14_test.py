"""Defects of the outbound-call lane audit: a person's tries spent on calls nobody made, a try
that never came, and a campaign that stopped calling while its voice platform answered.

Run: uv run pytest -q tests/callout_audit_2026_12_14_test.py
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from apps.api.agents import service as agents_service
from apps.api.agents.service import dial_was_not_placed
from apps.api.campaigns import results as campaign_results
from apps.api.campaigns import service as campaigns
from apps.api.core.alerting import alert_scope
from apps.api.core.errors import ProblemError
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.crm.attention import failed_calls
from apps.api.db.session import tenant_session
from apps.api.engine import carriers, dial_lines, dial_pace, outage, plivo_calls, vendor_http
from apps.api.engine import voice_records as records
from apps.api.engine.acting import on_engine
from apps.api.engine.capabilities import DIAL_PRECONDITION_FAILED
from apps.api.engine.carrier_refusals import (
    NUMBER_NOT_ON_ACCOUNT,
    NUMBER_PAPERS_SUSPENDED,
    note_setup_refusal,
    setup_refusal,
)
from apps.api.engine.carriers import PlivoCarrier, read_event, refused_for_our_account
from apps.api.engine.fake import FakeEngine
from apps.api.engine.pipecat import PipecatEngine
from apps.api.engine.vendor_http import (
    DialsQueuedError,
    EngineRateLimitedError,
    EngineRejectedError,
    unreachable_error,
    unreadable_problem,
)
from apps.api.follow_ups import runner
from apps.workers import callbacks as callback_worker
from apps.workers import campaign_dispatch, voice_calls
from apps.workers.voice_calls import apply_event
from calevate_shared.engine import CallContext
from sqlalchemy import text
from tests import engine_dial_hold_test as hold
from tests import plivo_call_reconcile_test as plivo_lists
from tests import recall_contact_settlement_test as recall
from tests.campaign_dispatch_audit_test import (  # noqa: F401 - autouse fixtures
    _daytime,
    _launched,
    _roomy_platform_pool,
    _settle_what_this_module_started,
    _tick_one_campaign,
)
from tests.follow_ups_runs_test import _call_follow_up, _callbacks_of, _lead, _run, _start, _tick
from tests.lead_dial_routes_test import (
    _client,
    _dialable_tenant,
    _finished_call,
    _outbound_calls,
)
from tests.lead_dial_routes_test import _lead as _button_lead
from tests.own_call_loop_test import CALLER, carrier, make_place  # noqa: F401 - fixture
from tests.own_loop_fakes import FakeCarrier
from tests.plivo_call_reconcile_test import _fresh_numbers, plivo  # noqa: F401 - fixtures


async def _lost(*_args: object, **_kwargs: object) -> str:
    raise unreachable_error(httpx.ReadTimeout("no answer"))


# --- a dial the phone company took and would not place for our account


@pytest.mark.parametrize(
    ("fields", "ours"),
    [
        ({"HangupCauseName": "Canceled (Out Of Credits)"}, True),
        ({"HangupCauseCode": "1010"}, True),
        ({"HangupCauseCode": "2030"}, True),
        ({"HangupCauseCode": "3030"}, True),
        ({"HangupCauseCode": "3140"}, True),
        # About the number rung: given back, it would be dialled for ever.
        ({"HangupCauseName": "Destination Number Barred"}, False),
        ({"HangupCauseName": "No Answer"}, False),
    ],
)
async def test_a_dial_refused_for_our_account_after_it_was_taken_spends_nobodys_try(
    carrier: FakeCarrier,  # noqa: F811
    fields: dict[str, str],
    ours: bool,
) -> None:
    place = await make_place()
    handle = await PipecatEngine().start_outbound_call(
        place.ref, CALLER, CallContext(from_e164=place.e164)
    )
    tenant_id, call_id = records.parse_call_ref(handle)
    row = await records.read_call(handle)
    event = read_event(
        "plivo", {"CallUUID": row.carrier_call_id, "CallStatus": "completed", **fields}
    )
    assert event is not None and refused_for_our_account("plivo", event.cause) is ours
    with alert_scope() as raised:
        await apply_event(tenant_id, call_id, event)
    snapshot = await PipecatEngine().get_execution(handle)
    assert snapshot.not_placed_reason == ("refused" if ours else None)
    assert ("engine_dial_setup_refused" in raised) is ours
    if ours:
        assert snapshot.status == "failed"


# --- the read before the phone company is asked to ring ----------------------------------------


@pytest.mark.parametrize(
    ("failure", "code", "alarm"),
    [
        (EngineRejectedError(status=404), NUMBER_NOT_ON_ACCOUNT, "carrier_number_not_on_account"),
        (unreachable_error(httpx.ReadTimeout("slow")), outage.OUTAGE_HOLD_CODE, None),
        (EngineRejectedError(status=502), outage.OUTAGE_HOLD_CODE, None),
        (EngineRateLimitedError(retry_after_s=1), DialsQueuedError(retry_after_s=None).code, None),
        (EngineRejectedError(status=401), "engine_rejected", None),
        (unreadable_problem(), DIAL_PRECONDITION_FAILED, None),
    ],
    ids=["number-gone", "timeout", "5xx", "429", "401", "unreadable"],
)
async def test_a_failed_look_at_our_number_is_never_a_call_that_may_have_rung(
    carrier: FakeCarrier,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    failure: ProblemError,
    code: str,
    alarm: str | None,
) -> None:
    async def number_record(_e164: str) -> tuple[str | None, str | None]:
        raise failure

    monkeypatch.setattr(carrier, "number_record", number_record)
    place = await make_place()
    with alert_scope() as raised, pytest.raises(ProblemError) as refused:
        await PipecatEngine().start_outbound_call(
            place.ref, CALLER, CallContext(from_e164=place.e164)
        )
    assert refused.value.code == code and dial_was_not_placed(refused.value)
    assert carrier.dials == []
    if alarm is not None:
        assert alarm in raised


# --- the try after a dial whose answer was lost -------------------------------------------------


async def test_a_follow_up_call_whose_answer_was_lost_still_has_its_next_try(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The engine did place it and nobody answered: the step left as "not reached" with its
    tries unused, because the next one is booked only when a call goes out."""
    tenant_id, agent_id, *_ = await _dialable_tenant()
    follow_up_id = await _call_follow_up(tenant_id, agent_id, retries=1, retry_minutes=30)
    lead_id, _phone = await _lead(tenant_id, agent_id)
    run_id = await _start(tenant_id, follow_up_id, lead_id)
    await runner.drive(tenant_id, run_id)

    async def can_say(*_args: object) -> bool:
        return True

    monkeypatch.setattr(FakeEngine, "start_outbound_call", _lost)
    monkeypatch.setattr(callback_worker, "can_still_say", can_say)
    assert (await _tick(tenant_id))["dialled"] == 1
    assert (runner.callback_key(run_id, "s1", 1), "scheduled") in await _callbacks_of(
        tenant_id, run_id
    )
    call_id = (await _run(tenant_id, follow_up_id))["waiting_call_id"]
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE calls SET status = 'no_answer' WHERE id = :c"), {"c": call_id}
        )
        assert await runner.on_call_ended(session, call_id=call_id) == []
    assert (await _run(tenant_id, follow_up_id))["attempt"] == 1


async def test_a_call_back_held_for_calls_starting_too_fast_says_the_lines_are_busy() -> None:
    assert (
        callback_worker._WAIT_REFUSALS[EngineRateLimitedError(retry_after_s=None).code]
        == callback_worker.LINES_BUSY_REASON
    )


# --- call back about a call, after one that never went out --------------------------------------


async def test_a_call_back_proved_never_placed_can_be_pressed_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The answer to the first press was lost and the platform later said it holds no such call.
    The button kept answering for that press, so the person could never be called back."""
    tenant_id, agent_id, _slug, headers = await _dialable_tenant()
    lead_id, phone = await _button_lead(tenant_id, agent_id)
    parent = await _finished_call(tenant_id, agent_id, lead_id, phone)
    original = FakeEngine.start_outbound_call
    monkeypatch.setattr(FakeEngine, "start_outbound_call", _lost)
    async with _client() as http:
        assert (await http.post(f"/v1/calls/{parent}/callback", headers=headers)).status_code >= 500
    monkeypatch.setattr(FakeEngine, "start_outbound_call", original)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE calls SET status = 'failed', not_placed_reason = 'dial_lost' "
                "WHERE status = 'queued'"
            )
        )
    async with _client() as http:
        again = await http.post(f"/v1/calls/{parent}/callback", headers=headers)
    assert again.status_code == 200 and again.json()["status"] == "queued", again.text
    assert [status for _phone, status in await _outbound_calls(tenant_id)].count("queued") == 1


# --- what the people list says of somebody nobody rang ------------------------------------------


async def test_a_lost_dial_leaves_the_person_not_called(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id, campaign_id = await hold._campaign(("9876690001",))
    engine = hold._Engine(failure=httpx.ReadTimeout("no answer"))
    hold._use(monkeypatch, engine)
    hold._quiet_alarms(monkeypatch)
    await _tick_one_campaign(tenant_id, campaign_id)
    await hold._age_calls(tenant_id, 11)
    engine.down = False
    assert await campaign_dispatch._resolve_unconfirmed_dials(tenant_id, campaign_id) == 1
    assert await _pointer(tenant_id, campaign_id) == ("pending", 0, None, None)


@pytest.mark.parametrize(
    ("reason", "rule"), [("lines_full", "carrier_lines_busy"), ("refused", "engine_rejected")]
)
async def test_a_refusal_the_tick_died_before_writing_is_settled_as_one(
    reason: str, rule: str
) -> None:
    tenant_id, campaign_id, call_id, _ecid = await recall._dialled(
        "9876690002" if reason == "lines_full" else "9876690003"
    )
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE calls SET status = 'failed', not_placed_reason = :r WHERE id = :c"),
            {"r": reason, "c": call_id},
        )
        await session.execute(
            text(
                "UPDATE campaign_contacts SET last_attempt_at = now() - interval '1 hour' "
                "WHERE campaign_id = :c"
            ),
            {"c": campaign_id},
        )
        assert await campaign_dispatch._give_back_undialled(session, campaign_id) == 1
        waiting = (
            await session.execute(
                text("SELECT waiting_rule FROM campaign_contacts WHERE campaign_id = :c"),
                {"c": campaign_id},
            )
        ).scalar()
        totals = await campaign_results.summary(
            session, campaign_id=campaign_id, include_spend=False
        )
        listed = await failed_calls(session)
    assert waiting == rule
    assert listed.items == [], "it is tried again by itself: nothing for the owner to do"
    assert (totals["calls"], totals["tried"]) == (0, 0)
    assert await _pointer(tenant_id, campaign_id) == ("pending", 0, None, None)


async def _pointer(tenant_id: uuid.UUID, campaign_id: uuid.UUID) -> tuple[Any, ...]:
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT status, attempts, last_call_id, last_attempt_at "
                    "FROM campaign_contacts WHERE campaign_id = :c"
                ),
                {"c": campaign_id},
            )
        ).one()
    return tuple(row)


# --- a finished list and an upload ----------------------------------------------------------------


async def test_people_added_as_the_list_runs_out_are_still_called() -> None:
    """The upload commits between the tick's "nobody is left" and its "completed": they sat on a
    finished campaign nobody calls from."""
    tenant_id, _agent, campaign_id, _number, _template = await _launched(phones=("9876690004",))
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE campaigns SET classification = 'service' WHERE id = :c AND "
                "status = 'running'"
            ),
            {"c": campaign_id},
        )
        await session.execute(
            text("UPDATE campaign_contacts SET status = 'connected' WHERE campaign_id = :c"),
            {"c": campaign_id},
        )

    async def settle() -> bool:
        async with tenant_session(tenant_id) as session:
            return await campaign_dispatch._settle_finished_campaign(
                session, tenant_id=tenant_id, campaign_id=campaign_id
            )

    async with tenant_session(tenant_id) as upload:
        await campaigns.add_contacts(
            upload,
            tenant_id=tenant_id,
            campaign_id=campaign_id,
            contacts=[{"phone": "9876690005", "name": "Late"}],
        )
        finishing = asyncio.create_task(settle())
        # It has counted nobody and waits on the upload.
        await asyncio.sleep(1)
        assert not finishing.done()
    assert await finishing is False
    async with tenant_session(tenant_id) as session:
        status = (
            await session.execute(
                text("SELECT status FROM campaigns WHERE id = :c"), {"c": campaign_id}
            )
        ).scalar()
    assert status == "running"


# --- an engine being left, held and answering again ---


async def test_a_hold_on_the_engine_being_left_is_lifted_by_its_own_campaigns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The tick probes the selected engine only and a held campaign dials nobody, so nothing
    asked the other one: its campaigns waited an hour after it was answering again."""
    tenant_id, campaign_id = await hold._campaign(("9876690006",))
    engine = hold._Engine(failure=None)
    engine.down = False
    monkeypatch.setattr("apps.api.engine.outage.get_engine", lambda: engine)
    hold._quiet_alarms(monkeypatch)

    async def on_the_old_one(*_args: object, **_kwargs: object) -> str:
        return "bolna"

    async def nothing_dialled(*_args: object, **_kwargs: object) -> list[object]:
        return []

    monkeypatch.setattr(campaign_dispatch, "engine_of_holder", on_the_old_one)
    with on_engine("bolna"):
        await outage.note_dial_failure()
        await outage.note_dial_failure()
        assert await outage.hold_is_on()
    # The gates below it are not what this is about.
    monkeypatch.setattr(campaign_dispatch, "dispatch_blockers", nothing_dialled)
    await _tick_one_campaign(tenant_id, campaign_id)
    with on_engine("bolna"):
        assert not await outage.hold_is_on()
    assert engine.probes == 1
    await get_redis().delete(*outage.state_keys())


# --- a business the phone company stopped -------------------------------------------------------


async def test_a_campaign_the_phone_company_stopped_says_so(
    carrier: FakeCarrier,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every dial is refused before it is made, and the campaign read as running."""
    place = await make_place()
    monkeypatch.setattr(get_settings(), "engine", "pipecat")
    campaign_id = uuid.uuid4()
    async with tenant_session(place.tenant) as session:
        await session.execute(
            text(
                "UPDATE phone_numbers SET provider = 'pipecat', direction = 'both', "
                "engine_number_ref = 'plivo:1' WHERE id = :n"
            ),
            {"n": place.number_id},
        )
        await session.execute(
            text(
                "INSERT INTO campaigns (id, tenant_id, agent_id, number_id, name, classification, "
                "status, concurrency, created_at, updated_at) VALUES (:id, :t, :a, :n, 'Offers', "
                "'service', 'running', 1, now(), now())"
            ),
            {"id": campaign_id, "t": place.tenant, "a": place.agent, "n": place.number_id},
        )

    async def rules() -> set[str]:
        async with tenant_session(place.tenant) as session:
            found = await campaigns.not_calling_reasons(
                session, tenant_id=place.tenant, campaign_id=campaign_id, agent_status="live"
            )
        return {blocker.rule for blocker in found}

    assert NUMBER_PAPERS_SUSPENDED not in await rules()
    await note_setup_refusal(
        setup_refusal(NUMBER_PAPERS_SUSPENDED), tenant_id=place.tenant, caller_id=place.e164
    )
    assert NUMBER_PAPERS_SUSPENDED in await rules()


# --- a campaign whose agent was archived while we held it ---


async def test_a_campaign_whose_agent_was_archived_stays_paused_when_maintenance_ends() -> None:
    tenant_id, agent_id, campaign_id, _number, _template = await _launched(phones=("9876690007",))
    window = uuid.uuid4()
    from apps.api.db.session import untenanted_session

    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO platform_maintenance_windows (id, reason, starts_at, ends_at) "
                "VALUES (:id, 'An agent archived inside it.', :from, :to)"
            ),
            {
                "id": window,
                "from": datetime.now(UTC),
                "to": datetime.now(UTC) + timedelta(hours=1),
            },
        )
    try:
        async with tenant_session(tenant_id) as session:
            assert campaign_id in await campaigns.pause_campaigns_for_maintenance(
                session, window_id=window
            )
            await session.execute(
                text("UPDATE agents SET status = 'archived', archived_at = now() WHERE id = :a"),
                {"a": agent_id},
            )
            assert (
                await campaigns.resume_campaigns_after_maintenance(session, window_id=window) == []
            )
            row = (
                await session.execute(
                    text("SELECT status, paused_by_maintenance_id FROM campaigns WHERE id = :c"),
                    {"c": campaign_id},
                )
            ).one()
        assert tuple(row) == ("paused", None)
    finally:
        async with untenanted_session() as session:
            await session.execute(
                text("DELETE FROM platform_maintenance_windows WHERE id = :id"), {"id": window}
            )


# --- one client's burst of new leads ---


async def _client_dial(tenant_id: uuid.UUID, agent_id: uuid.UUID) -> str:
    async with tenant_session(tenant_id) as session:
        return await agents_service.dispatch_call(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            lead_id=None,
            phone_e164=f"+9198{uuid.uuid4().int % 10**8:08d}",
        )


def _on_an_engine_with_a_ceiling(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dial_lines, "engine_concurrency_cap", lambda _cfg=None: 5000)
    monkeypatch.setattr(agents_service, "engine_concurrency_cap", lambda _cfg=None: 5000)


async def _forget_holds(*tenants: uuid.UUID) -> None:
    await get_redis().delete(
        dial_lines._backoff_key(), *(dial_lines._backoff_key(t) for t in tenants)
    )


async def test_a_burst_past_our_own_pace_stops_no_other_clients_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A dial too far down our own queue was held as if the phone company had refused it, so one
    client's burst of leads paused every client's calls for a minute."""
    _on_an_engine_with_a_ceiling(monkeypatch)
    burst, other = await _dialable_tenant(), await _dialable_tenant()
    original = FakeEngine.start_outbound_call

    async def far_down_the_queue(*_args: object, **_kwargs: object) -> str:
        await get_redis().set(dial_pace.pace_key("plivo"), "99999999999999", px=2000)
        await dial_pace.take_dial_slot("plivo", 2)
        raise AssertionError("no turn was near")

    try:
        monkeypatch.setattr(FakeEngine, "start_outbound_call", far_down_the_queue)
        with pytest.raises(DialsQueuedError):
            await _client_dial(burst[0], burst[1])
        monkeypatch.setattr(FakeEngine, "start_outbound_call", original)
        assert await dial_lines.dial_backoff_remaining_s(burst[0]) == 0
        assert await _client_dial(other[0], other[1])
        assert await _client_dial(burst[0], burst[1])
    finally:
        await _forget_holds(burst[0], other[0])


async def test_a_clients_own_account_refused_holds_that_client_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _on_an_engine_with_a_ceiling(monkeypatch)
    mine, other = await _dialable_tenant(), await _dialable_tenant()
    original = FakeEngine.start_outbound_call

    async def refused(*_args: object, **_kwargs: object) -> str:
        exc = EngineRateLimitedError(retry_after_s=90)
        exc.one_client = True
        raise exc

    try:
        monkeypatch.setattr(FakeEngine, "start_outbound_call", refused)
        with pytest.raises(EngineRateLimitedError):
            await _client_dial(mine[0], mine[1])
        monkeypatch.setattr(FakeEngine, "start_outbound_call", original)
        with pytest.raises(ProblemError) as held:
            await _client_dial(mine[0], mine[1])
        assert held.value.code == "engine_rate_limited"
        assert await dial_lines.dial_backoff_remaining_s() == 0
        async with tenant_session(mine[0]) as session:
            assert (
                await agents_service.campaign_dial_backoff_s(
                    session, agent_id=mine[1], number_id=None, via=None
                )
                > 60
            )
        assert await _client_dial(other[0], other[1])
    finally:
        await _forget_holds(mine[0], other[0])


async def test_a_sub_accounts_throttle_says_whose_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_wait(_seconds: float) -> None:
        return None

    monkeypatch.setattr(vendor_http.asyncio, "sleep", no_wait)
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(429, json={})),
        base_url="https://plivo.test",
    )
    with pytest.raises(EngineRateLimitedError) as refused:
        await carriers._SubaccountScope(client, "SA1", "token").ping()
    assert refused.value.one_client


async def test_a_campaign_person_behind_our_own_queue_waits_only_for_their_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, campaign_id = await hold._campaign(("9876690010", "9876690011"))

    async def queued(*_args: object, **_kwargs: object) -> str:
        raise DialsQueuedError(retry_after_s=6)

    monkeypatch.setattr(FakeEngine, "start_outbound_call", queued)
    assert (await _tick_one_campaign(tenant_id, campaign_id))["blocked"] == 2
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT status, attempts, next_attempt_at < now() + interval '30 seconds' "
                    "FROM campaign_contacts WHERE campaign_id = :c"
                ),
                {"c": campaign_id},
            )
        ).all()
    assert [tuple(row) for row in rows] == [("pending", 0, True)] * 2


async def test_a_leads_call_behind_our_own_queue_goes_out_on_the_next_tick(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id, *_ = await _dialable_tenant()
    follow_up_id = await _call_follow_up(tenant_id, agent_id)
    lead_id, _phone = await _lead(tenant_id, agent_id)
    run_id = await _start(tenant_id, follow_up_id, lead_id)
    await runner.drive(tenant_id, run_id)
    original = FakeEngine.start_outbound_call

    async def queued(*_args: object, **_kwargs: object) -> str:
        raise DialsQueuedError(retry_after_s=6)

    monkeypatch.setattr(FakeEngine, "start_outbound_call", queued)
    assert (await _tick(tenant_id))["dialled"] == 0
    monkeypatch.setattr(FakeEngine, "start_outbound_call", original)
    assert (await _tick(tenant_id))["dialled"] == 1


# --- a dial whose answer Plivo never gave us ---


async def _unanswered_dial(shop: plivo_lists.Business) -> str:
    """As `pipecat._dial` leaves one the phone company answered 5xx, or not at all."""
    call_id = uuid.uuid4()
    async with tenant_session(shop.tenant) as session:
        await records.insert_call(
            session,
            call_id=call_id,
            tenant_id=shop.tenant,
            engine_agent_ref=f"pipecat:{shop.tenant}:{uuid.uuid4()}",
            direction="outbound",
            carrier="plivo",
            carrier_call_id=None,
            status="queued",
            time_limit_s=600,
            facts=records.CallFacts(person=plivo_lists.PERSON, ours=shop.number),
        )
        await session.execute(
            text("UPDATE voice_calls SET created_at = now() - interval '20 minutes' WHERE id = :i"),
            {"i": call_id},
        )
    return records.call_ref(shop.tenant, call_id)


def _ended(shop: plivo_lists.Business, **more: Any) -> dict[str, Any]:
    began = datetime.now(UTC) - timedelta(minutes=19)
    return {
        "call_uuid": "c-lost",
        "call_direction": "outbound",
        "from_number": shop.number.lstrip("+"),
        "to_number": plivo_lists.PERSON.lstrip("+"),
        "initiation_time": began.isoformat(sep=" "),
        "end_time": (began + timedelta(seconds=30)).isoformat(sep=" "),
        "call_duration": 0,
        "hangup_cause_name": "No Answer",
        **more,
    }


async def test_a_dial_plivo_holds_nowhere_spends_no_try(plivo: plivo_lists.Plivo) -> None:  # noqa: F811
    shop = await plivo_lists._business()
    earlier = datetime.now(UTC) - timedelta(hours=2)
    # An earlier call to the same person, and somebody else's, are not this dial.
    plivo.records = [
        _ended(shop, call_uuid="c-old", initiation_time=earlier.isoformat(sep=" ")),
        _ended(shop, call_uuid="c-else", to_number="919800000000"),
    ]
    plivo.live_call("c-live", shop.number, "+919800000001")
    plivo.live.append("c-just-ended")
    handle = await _unanswered_dial(shop)
    await voice_calls.sweep_voice_calls({})
    snapshot = await PipecatEngine().get_execution(handle)
    assert (snapshot.status, snapshot.not_placed_reason) == ("failed", "dial_lost")


async def test_a_dial_plivo_did_place_ends_as_plivo_says(plivo: plivo_lists.Plivo) -> None:  # noqa: F811
    shop = await plivo_lists._business()
    row = _ended(shop)
    plivo.records = [row]
    plivo.details[("c-lost", "")] = row
    handle = await _unanswered_dial(shop)
    await voice_calls.sweep_voice_calls({})
    snapshot = await PipecatEngine().get_execution(handle)
    assert (snapshot.status, snapshot.not_placed_reason) == ("no_answer", None)


@pytest.mark.parametrize("where", ["live", "queued"])
async def test_a_dial_plivo_still_has_is_left_to_ring(
    plivo: plivo_lists.Plivo,  # noqa: F811
    where: str,
) -> None:
    shop = await plivo_lists._business()
    add = plivo.live_call if where == "live" else plivo.queued_call
    add("c-lost", shop.number, plivo_lists.PERSON)
    handle = await _unanswered_dial(shop)
    await voice_calls.sweep_voice_calls({})
    row = await records.read_call(handle)
    assert row.settled_at is None
    assert row.carrier_call_id == plivo_lists._named("c-lost"), "asked about by its id from now on"


@pytest.mark.parametrize(
    "why", ["unnamed", "undated", "too-many-live", "too-many-records", "number-gone"]
)
async def test_lists_that_prove_nothing_leave_the_dial_as_one_that_may_have_rung(
    plivo: plivo_lists.Plivo,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    why: str,
) -> None:
    shop = await plivo_lists._business()
    if why == "unnamed":
        plivo.queued_call("c-bare")
    elif why == "undated":
        plivo.records = [_ended(shop, initiation_time="2026-12-14 10:00:00")]
    elif why == "too-many-live":
        monkeypatch.setattr(plivo_calls, "MOST_PAGES", 0)
    elif why == "too-many-records":
        monkeypatch.setattr(plivo_calls, "MOST_RECORD_PAGES", 1)
        plivo.records = [_ended(shop, to_number="919800000000")] * 25
    else:

        async def gone(*_args: object) -> tuple[None, None]:
            raise EngineRejectedError(status=404)

        monkeypatch.setattr(PlivoCarrier, "number_record", gone)
    handle = await _unanswered_dial(shop)
    await voice_calls.sweep_voice_calls({})
    row = await records.read_call(handle)
    assert (row.status, row.cause) == ("failed", "never_heard_of")


async def test_a_silent_plivo_is_asked_again_rather_than_guessed_about(
    plivo: plivo_lists.Plivo,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def refused(*_args: object) -> tuple[None, None]:
        raise EngineRejectedError(status=503)

    monkeypatch.setattr(PlivoCarrier, "number_record", refused)
    handle = await _unanswered_dial(await plivo_lists._business())
    await voice_calls.sweep_voice_calls({})
    assert (await records.read_call(handle)).settled_at is None


async def test_a_campaign_person_whose_dial_plivo_never_placed_keeps_their_try() -> None:
    tenant_id, campaign_id, call_id, _ecid = await recall._dialled("9876690012")
    async with tenant_session(tenant_id) as session:
        assert (
            await campaign_dispatch.resolve_campaign_contact(
                session,
                tenant_id=tenant_id,
                call_id=call_id,
                call_status="failed",
                not_placed="dial_lost",
            )
            == "pending"
        )
    assert await _pointer(tenant_id, campaign_id) == ("pending", 0, None, None)


# --- the big red switch ---


async def test_nobody_reads_calling_under_the_halt_when_nothing_was_placed() -> None:
    """The halted tick left a person it had claimed and not dialled as "calling" until the switch
    was lifted; a dial that may have rung is still left to its call."""
    tenant_id, campaign_id, call_id, _ecid = await recall._dialled("9876690013")
    ringing, ringing_campaign, *_ = await recall._dialled("9876690014")
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE campaign_contacts SET last_call_id = NULL, "
                "last_attempt_at = now() - interval '10 minutes' WHERE campaign_id = :c"
            ),
            {"c": campaign_id},
        )
        await session.execute(
            text("UPDATE calls SET status = 'completed' WHERE id = :c"), {"c": call_id}
        )
    async with recall._halted():
        assert await campaign_dispatch.dispatch_campaign_tick({}) == "halted_by_big_red_switch"
    assert (await _pointer(tenant_id, campaign_id))[:2] == ("pending", 0)
    assert (await _pointer(ringing, ringing_campaign))[:2] == ("dialing", 1)


async def test_a_call_back_nobody_was_rung_for_reads_waiting_under_the_halt() -> None:
    tenant_id, agent_id, *_ = await _dialable_tenant()
    follow_up_id = await _call_follow_up(tenant_id, agent_id)
    lead_id, _phone = await _lead(tenant_id, agent_id)
    run_id = await _start(tenant_id, follow_up_id, lead_id)
    await runner.drive(tenant_id, run_id)
    await _tick(tenant_id)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE calls SET status = 'failed', not_placed_reason = 'refused' "
                "WHERE status = 'queued'"
            )
        )
    async with recall._halted():
        await campaign_dispatch.dispatch_campaign_tick({})
    assert await _callbacks_of(tenant_id, run_id) == [
        (runner.callback_key(run_id, "s1", 0), "scheduled")
    ]


@pytest.mark.parametrize("step", ["scan", "one-client"])
async def test_a_settling_that_fails_never_lets_the_halt_go(
    monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    async def broken(*_args: object, **_kwargs: object) -> list[object]:
        raise RuntimeError("no database")

    if step == "scan":
        monkeypatch.setattr(campaign_dispatch, "_tenants_with_work", broken)
    else:
        await recall._dialled("9876690015")
        monkeypatch.setattr(campaign_dispatch, "_give_back_undialled", broken)
    with alert_scope() as raised:
        async with recall._halted():
            assert await campaign_dispatch._run_tick() == "halted_by_big_red_switch"
    assert ("dispatch_tenant_failed" in raised) is (step == "one-client")
