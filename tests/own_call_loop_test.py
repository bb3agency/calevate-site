"""Our own call loop, seen from the API and the workers (D-1097): the agents and calls it holds,
the session a call is given, the report it files, and what settles a call nobody reported."""

from __future__ import annotations

import asyncio
import base64
import json
import re
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID
from xml.etree import ElementTree

import carrier_routes
import httpx
import pytest
import webhook_routes
from apps.api.agents.engine_moves import leave_engine_agent
from apps.api.agents.handoff import HANDOFF_CAME_BACK_SAY, HANDOFF_DEGRADED_SAY
from apps.api.agents.service import (
    CREDIT_STOP_MESSAGE,
    INBOUND_SILENCE_TRUTHFUL_ANSWER,
    can_forward_line,
    dial_was_not_placed,
)
from apps.api.compliance.deletion import request_erasure
from apps.api.core.alerting import alert_scope
from apps.api.core.context import Principal
from apps.api.core.errors import ProblemError
from apps.api.core.queue import WORKER_MAX_TRIES
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.crm.lead_dial import place_lead_call
from apps.api.db.base import uuid7
from apps.api.db.session import (
    dialled_number_session,
    tenant_session,
    untenanted_session,
    voice_call_session,
)
from apps.api.engine import acting_on, carriers, outage, pipecat, reset_engine_cache
from apps.api.engine import voice_records as records
from apps.api.engine.capabilities import DIAL_PRECONDITION_FAILED
from apps.api.engine.carriers import CarrierEvent
from apps.api.engine.in_call_actions import (
    CALL_ID_HEADER,
    SECRET_HEADER,
    ActionDefinition,
    ActionParam,
)
from apps.api.engine.own_stack import nudge_line
from apps.api.engine.pipecat import PipecatEngine
from apps.api.engine.pipecat_actions import PipecatActions
from apps.api.engine.vendor_http import EngineRejectedError
from apps.api.forwarding.testing import LookupVerdict
from apps.api.kb import service as kb_service
from apps.api.main import app
from apps.api.reliability import call_claims, loop_reading, untaken_callers
from apps.api.reliability.call_claims import (
    came_back_claim,
    forward_claim,
    hand_over_claim,
    inbound_claim,
    placed_claim,
    unnamed_claim,
)
from apps.api.reliability.engine_actions import KNOWLEDGE_ACTION_NAME, _store_secret
from apps.api.reliability.engine_intake_keys import (
    engine_callback_secret,
    seal_delivery,
    sign_call_claim,
)
from apps.api.worker import voice_service as service
from apps.workers import dial_recall, pipeline, recording_watch, retention, voice_calls
from apps.workers.storage import StorageUnavailableError, recording_key
from main import app as voice_app
from redis.exceptions import RedisError
from sqlalchemy import text
from tests.call_mistakes_flow_test import BOARD as MISTAKES_BOARD
from tests.call_mistakes_flow_test import _operator as mistakes_operator
from tests.conftest import (
    INSERT_HANDOFF_MEMBER_SQL,
    SET_BUSINESS_HOURS_SQL,
    FakeS3,
    accept_agreements,
    create_org_with_receptionist,
    fund_wallet,
)
from tests.own_loop_fakes import (
    LOOP_SETTINGS,
    FakeCarrier,
    a_report,
    loop_says,
    plivo_holds_the_test_token,
    sign_as_plivo,
)
from whyb_shared import spoken_lines, voice_lines
from whyb_shared.carrier import NOT_TAKEN_MESSAGE
from whyb_shared.engine import (
    TRUTHFUL_ANSWER_MARKER,
    AgentConfig,
    CallContext,
    HandoffSpec,
    RecallOutcome,
)
from whyb_shared.voice_session import (
    END_CALL,
    LINE_TOOLS,
    SESSIONS_PATH,
    CallSpend,
    ReportedTurn,
    ToolRun,
    VoiceSession,
)

CALLER = "+919876500011"
STAFF = "+919876500099"
SECRET = "s" * 40


@dataclass(frozen=True, slots=True)
class Place:
    """A client whose live agent answers one number on our own loop."""

    tenant: UUID
    agent: UUID
    ref: str
    number_id: UUID
    e164: str


@pytest.fixture
def carrier(monkeypatch: pytest.MonkeyPatch, s3: FakeS3) -> Iterator[FakeCarrier]:
    cfg = get_settings()
    for name, value in LOOP_SETTINGS.items():
        monkeypatch.setattr(cfg, name, value)
    monkeypatch.setattr(pipecat, "loop_reading", loop_says("takes_calls"))
    # How fast a busy test machine answers is not what any of this is about.
    monkeypatch.setattr(service, "OPEN_BUDGET_S", 60.0)
    before = dict(carriers._CARRIERS)
    fake = FakeCarrier()
    carriers.install_carrier(fake)
    yield fake
    carriers._CARRIERS.clear()
    carriers._CARRIERS.update(before)


def config(tenant: UUID, agent: UUID, **more: Any) -> AgentConfig:
    return AgentConfig(
        **{
            "tenant_id": str(tenant),
            "agent_id": str(agent),
            "name": "Meera",
            "direction": "both",
            "system_prompt": "Answer questions about the shop.",
            "opening_line": "Hello, this is an AI assistant and the call is recorded.",
            "engine_voice_id": "sarvam-v4-kavitha",
            **more,
        }
    )


async def make_place(**more: Any) -> Place:
    created = await create_org_with_receptionist(
        name="Own Loop Stores",
        slug=f"loop-{uuid.uuid4().hex[:8]}",
        vertical_template="retail",
        billing_email=None,
        created_by=None,
    )
    tenant, agent = UUID(str(created["id"])), UUID(str(created["agent_id"]))
    await fund_wallet(tenant)
    ref = await PipecatEngine().create_agent(config(tenant, agent, **more))
    number_id, e164 = uuid7(), f"+9180{uuid.uuid4().int % 10**8:08d}"
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "UPDATE agents SET status = 'live', direction = 'both', engine_agent_ref = :ref "
                "WHERE id = :id"
            ),
            {"ref": ref, "id": agent},
        )
        await session.execute(
            text(
                "INSERT INTO phone_numbers (id, tenant_id, agent_id, e164, series, dlt_status, "
                "direction, created_at, updated_at) VALUES (:id, :tid, :aid, :e, '140', "
                "'registered', 'inbound', now(), now())"
            ),
            {"id": number_id, "tid": tenant, "aid": agent, "e": e164},
        )
        await _route(session, tenant, agent, ref)
    return Place(tenant, agent, ref, number_id, e164)


async def _route(
    session: Any, tenant: UUID, agent: UUID, ref: str, line: UUID | None = None
) -> None:
    await session.execute(
        text(
            "INSERT INTO engine_agent_routes (engine, engine_agent_ref, tenant_id, agent_id, "
            "inbound_line_id, active, created_at, updated_at) VALUES ('pipecat', :ref, :tid, "
            ":aid, :line, true, now(), now())"
        ),
        {"ref": ref, "tid": tenant, "aid": agent, "line": line},
    )
    await _store_secret(session, engine="pipecat", engine_agent_ref=ref, secret=SECRET)


@pytest.fixture
async def place(carrier: FakeCarrier) -> Place:
    return await make_place()


@pytest.fixture
async def loop(carrier: FakeCarrier) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://api",
        headers={"Authorization": f"Bearer {LOOP_SETTINGS['voice_worker_api_token']}"},
    ) as client:
        yield client


def _signed(claim: str, carrier_call_id: str) -> dict[str, Any]:
    return {
        "carrier": "plivo",
        "carrier_call_id": carrier_call_id,
        "claim": claim,
        "signature": sign_call_claim(claim),
    }


async def rings(
    loop: httpx.AsyncClient, to: str, *, call: str | None = None, caller: str = CALLER
) -> dict[str, Any]:
    """Somebody rings `to`, and the audio reaches our loop."""
    call = call or f"in-{uuid.uuid4()}"
    claim = inbound_claim(call, from_number=caller, to_number=to)
    answer = await loop.post(f"{SESSIONS_PATH}/open", json=_signed(claim, call))
    assert answer.status_code == 200, answer.text
    return {**answer.json(), "_carrier_call_id": call}


async def dial(place: Place, **ctx: Any) -> str:
    return await PipecatEngine().start_outbound_call(
        place.ref, CALLER, CallContext(**{"from_e164": place.e164, **ctx})
    )


async def open_placed(loop: httpx.AsyncClient, handle: str) -> dict[str, Any]:
    row = await records.read_call(handle)
    call = row.carrier_call_id or f"out-{uuid.uuid4()}"
    claim = placed_claim(handle, carrier_call_id=call)
    answer = await loop.post(f"{SESSIONS_PATH}/open", json=_signed(claim, call))
    assert answer.status_code == 200, answer.text
    return dict(answer.json())


async def report(loop: httpx.AsyncClient, handle: str, **more: Any) -> httpx.Response:
    body = a_report(await records.read_call(handle), **more)
    return await loop.post(f"{SESSIONS_PATH}/{handle}/end", json=body.model_dump(mode="json"))


async def ingests(handle: str) -> int:
    async with untenanted_session() as session:
        found = await session.execute(
            text(
                "SELECT count(*) FROM outbox_messages WHERE job = 'ingest_engine_event' "
                "AND payload->>'execution_id' = :id AND payload->>'engine' = 'pipecat'"
            ),
            {"id": handle},
        )
        return int(found.scalar_one())


async def set_call(handle: str, assignment: str, **values: Any) -> None:
    tenant, call = records.parse_call_ref(handle)
    async with tenant_session(tenant) as session:
        await session.execute(
            text(f"UPDATE voice_calls SET {assignment} WHERE id = :id"), {"id": call, **values}
        )


async def callback(handle: str | None, fields: dict[str, Any], *, kind: str = "over") -> str:
    """One callback, as `voice-runtime` queues it."""
    key = f"plivo:{fields.get('CallUUID') or fields.get('DialALegUUID') or fields['CallSid']}"
    return await voice_calls.settle_carrier_event(
        {},
        {
            "carrier": "plivo",
            "key_id": key,
            "kind": kind,
            "ref": handle or "",
            "delivery": seal_delivery(
                json.dumps(fields), engine="pipecat", execution_id=key, event_name=kind
            ),
        },
    )


# --- what it holds --------------------------------------------------------------------------


def _filled(tenant: UUID, agent: UUID) -> AgentConfig:
    return config(
        tenant,
        agent,
        holder=str(uuid.uuid4()),
        places_call_backs=True,
        languages_extra=["en-IN"],
        handoff=HandoffSpec(
            destination_e164=STAFF, trigger="asks for a person", spoken_line="One moment."
        ),
        filler_lines=["Just a second."],
        engine_speaking_speed=Decimal("1.1"),
        business="Own Loop Stores",
        nudge_after_seconds=9,
        nudge_phrase="Are you there?",
    )


async def test_an_agent_comes_back_with_every_field_it_was_saved_with(place: Place) -> None:
    wanted = _filled(place.tenant, place.agent)
    hidden = [name for name, field in AgentConfig.model_fields.items() if field.exclude]
    assert hidden, "the fields a plain dump leaves out are what this store exists to keep"
    ref = await PipecatEngine().create_agent(wanted)
    held = (await records.read_agent(ref)).config
    for name in AgentConfig.model_fields:
        if name != "webhook_url":
            assert getattr(held, name) == getattr(wanted, name), name


async def test_one_holder_is_one_record_and_a_line_is_its_own(place: Place) -> None:
    engine = PipecatEngine()
    again = await engine.create_agent(config(place.tenant, place.agent, name="Renamed"))
    line = await engine.create_agent(config(place.tenant, place.agent, holder=str(uuid.uuid4())))
    assert again == place.ref != line
    assert (await records.read_agent(place.ref)).config.name == "Renamed"


async def test_neither_table_nor_its_wider_reads_show_another_clients_rows(
    place: Place, loop: httpx.AsyncClient
) -> None:
    other = await make_place()
    handle = await dial(place)
    _, call = records.parse_call_ref(handle)
    async with tenant_session(other.tenant) as session:
        for table in ("voice_calls", "pipecat_agents"):
            seen = await session.execute(
                text(f"SELECT count(*) FROM {table} WHERE tenant_id = :t"), {"t": place.tenant}
            )
            assert seen.scalar_one() == 0, table
        for statement in ("UPDATE voice_calls SET cause = 'x'", "DELETE FROM voice_calls"):
            done = await session.execute(text(f"{statement} WHERE id = :id"), {"id": call})
            assert done.rowcount == 0  # type: ignore[attr-defined]
    async with voice_call_session(str(call)) as session:
        rows = (await session.execute(text("SELECT id FROM voice_calls"))).scalars().all()
        assert rows == [call]
        changed = await session.execute(text("UPDATE voice_calls SET cause = 'x'"))
        assert changed.rowcount == 0  # type: ignore[attr-defined]
    async with dialled_number_session(place.e164) as session:
        numbers = (await session.execute(text("SELECT e164 FROM phone_numbers"))).scalars().all()
        assert numbers == [place.e164]
    async with voice_call_session("nothing") as session:
        assert (await session.execute(text("SELECT id FROM voice_calls"))).first() is None


async def test_nothing_about_the_person_is_readable_in_the_call_row(place: Place) -> None:
    handle = await dial(place, lead_name="Lakshmi", context_note="asked about sofas")
    tenant, call = records.parse_call_ref(handle)
    async with tenant_session(tenant) as session:
        stored = (
            await session.execute(
                text("SELECT row_to_json(v)::text FROM voice_calls v WHERE id = :id"), {"id": call}
            )
        ).scalar_one()
    assert all(word not in stored for word in (CALLER, CALLER[3:], "Lakshmi", "sofas"))


# --- dialling -------------------------------------------------------------------------------


async def test_a_dial_writes_the_call_first_and_rings_once_however_often_it_is_asked(
    place: Place, carrier: FakeCarrier
) -> None:
    call_id = str(uuid7())
    handle = await dial(place, call_id=call_id, max_call_seconds=120)
    assert await dial(place, call_id=call_id) == handle
    (rung,) = carrier.dials
    assert rung["to"] == CALLER and rung["caller_id"] == place.e164
    assert rung["ref"] == handle and rung["time_limit_s"] == 180
    row = await records.read_call(handle)
    assert str(row.id) == call_id and row.time_limit_s == 120 and row.carrier_call_id
    assert await PipecatEngine().find_placed_call(call_id) == handle


@pytest.mark.parametrize(
    "setting",
    [
        "sarvam_voice_api_key",
        "gemini_api_key",
        "voice_worker_stream_url",
        "voice_worker_api_token",
        "webhook_base_url",
    ],
)
async def test_a_missing_setting_refuses_by_name_before_anybody_is_rung(
    place: Place, carrier: FakeCarrier, monkeypatch: pytest.MonkeyPatch, setting: str
) -> None:
    monkeypatch.setattr(get_settings(), setting, "")
    with pytest.raises(ProblemError) as refused:
        await dial(place)
    assert refused.value.code == DIAL_PRECONDITION_FAILED
    assert carrier.dials == []
    # The client reads this, and it names no provider.
    assert setting.upper() not in str(refused.value.detail)


async def test_a_dial_with_no_number_to_show_is_refused(place: Place, carrier: FakeCarrier) -> None:
    with pytest.raises(ProblemError):
        await dial(place, from_e164=None)
    assert carrier.dials == []


async def test_a_dial_the_phone_company_refuses_is_over_and_an_unsure_one_stays_open(
    place: Place, carrier: FakeCarrier
) -> None:
    sure, unsure = str(uuid7()), str(uuid7())
    carrier.refuse = EngineRejectedError(status=400)
    with pytest.raises(ProblemError):
        await dial(place, call_id=sure)
    carrier.refuse = ProblemError(
        kind="transient", code="engine_unavailable", title="t", detail="d"
    )
    with pytest.raises(ProblemError):
        await dial(place, call_id=unsure)
    refused = await records.read_call(records.call_ref(place.tenant, UUID(sure)))
    open_ = await records.read_call(records.call_ref(place.tenant, UUID(unsure)))
    assert refused.over and not open_.over


async def test_nobody_is_rung_while_our_loop_would_not_speak_to_them(
    place: Place, carrier: FakeCarrier, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The phone company takes a dial whatever our loop is doing, and whoever picks up hears
    silence: a campaign would ring its whole list that way."""
    await get_redis().delete(*outage.state_keys())
    call_id = str(uuid7())
    try:
        with acting_on("pipecat"):
            monkeypatch.setattr(pipecat, "loop_reading", loop_says("full"))
            with pytest.raises(ProblemError) as busy:
                await dial(place, call_id=call_id)
            assert dial_was_not_placed(busy.value) and not await outage.hold_is_on()
            # The last three of its ten places are for people who ring in.
            monkeypatch.setattr(pipecat, "loop_reading", loop_says("takes_calls", calls=7))
            with pytest.raises(ProblemError) as busy:
                await dial(place, call_id=call_id)
            assert dial_was_not_placed(busy.value)
            monkeypatch.setattr(pipecat, "loop_reading", loop_says("down"))
            for _ in range(outage.TRIP_AFTER_FAILURES):
                with pytest.raises(ProblemError) as refused:
                    await dial(place, call_id=call_id)
                assert dial_was_not_placed(refused.value)
                assert refused.value.code in outage.ENGINE_DOWN_CODES
            assert await outage.hold_is_on()
    finally:
        await get_redis().delete(*outage.state_keys())
    assert carrier.dials == []
    with pytest.raises(EngineRejectedError):
        await records.read_call(records.call_ref(place.tenant, UUID(call_id)))


async def test_the_halt_stops_a_dial_on_its_own_carrier_while_new_numbers_go_to_another(
    place: Place, carrier: FakeCarrier, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stopping a dial needs only the keys of the carrier it went out on (D-1112). Moving new
    numbers to a carrier whose keys are not in yet must not leave the big red switch unable to
    stop the dials already ringing on the old one."""
    handle = await dial(place)
    cfg = get_settings()
    monkeypatch.setattr(cfg, "carrier", "exotel")
    for key in ("exotel_account_sid", "exotel_api_key", "exotel_api_token"):
        monkeypatch.setattr(cfg, key, None)
    engine = PipecatEngine()
    assert not engine.holds_credentials()
    row = await records.read_call(handle)
    queued = dial_recall.QueuedDial(place.tenant, row.id, handle)
    assert await dial_recall.can_be_asked(engine, queued)
    # A dial we hold no record of is still asked, so its failure is counted, never skipped.
    assert await engine.can_end_call(records.call_ref(place.tenant, uuid7()))


async def test_a_call_called_off_is_never_recorded_as_not_rung(
    place: Place, carrier: FakeCarrier, loop: httpx.AsyncClient
) -> None:
    engine, handle = PipecatEngine(), await dial(place)
    assert await engine.end_call(handle) is RecallOutcome.UNKNOWN
    assert carrier.hung_up == [(await records.read_call(handle)).carrier_call_id]
    await open_placed(loop, handle)
    assert await engine.end_call(handle) is RecallOutcome.ALREADY_RUNNING
    await engine.hang_up_call(handle)
    assert len(carrier.hung_up) == 2


async def test_a_recall_while_the_dial_is_being_placed_hangs_it_up_once_placed(
    place: Place, carrier: FakeCarrier, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A number put on the do-not-call list while its dial is still on its way to the phone
    company: the recall waits for the phone company's id and hangs that call up."""
    engine = PipecatEngine()
    recalled: list[asyncio.Task[RecallOutcome]] = []
    placing = carrier.dial

    async def slow_dial(**kwargs: Any) -> str:
        recalled.append(asyncio.create_task(engine.end_call(kwargs["ref"])))
        await asyncio.sleep(0.6)
        return await placing(**kwargs)

    monkeypatch.setattr(carrier, "dial", slow_dial)
    handle = await dial(place)
    assert await recalled[0] is RecallOutcome.UNKNOWN
    assert carrier.hung_up == [(await records.read_call(handle)).carrier_call_id]


# --- the session ----------------------------------------------------------------------------


async def test_a_placed_calls_session_is_whole_and_opening_it_again_gives_the_same_one(
    place: Place, loop: httpx.AsyncClient
) -> None:
    handle = await dial(place, opening="Hello {{caller_name}}, an AI calling.", lead_name="Lakshmi")
    first = await open_placed(loop, handle)
    assert await open_placed(loop, handle) == {**first, "recording_url": first["recording_url"]}
    session = VoiceSession.model_validate(first)
    assert session.engine_call_id == handle and session.direction == "outbound"
    assert TRUTHFUL_ANSWER_MARKER in session.system_prompt
    assert "{{" not in session.system_prompt and "{{" not in session.first_words
    assert session.keys.sarvam.get_secret_value() == LOOP_SETTINGS["sarvam_voice_api_key"]
    assert session.keys.cartesia is None
    row = await records.read_call(handle)
    assert row.status == "in_progress" and row.prompt_sha256 == session.prompt_sha256


async def test_what_the_loop_stopped_is_on_the_operators_call_mistakes_page(
    place: Place, loop: httpx.AsyncClient
) -> None:
    """From the loop's report to the page: the sealed report, the call row, the count over every
    client and the board's "stopped before callers heard them"."""
    _admin, operator = await mistakes_operator()

    async def on_the_page() -> dict[str, Any]:
        body = (await loop.get(MISTAKES_BOARD, headers=operator)).json()
        return {item["kind"]: item for item in body["items"]}

    before = await on_the_page()
    handle = await dial(place)
    await open_placed(loop, handle)
    stops = [
        {"kind": "brackets", "action": "dropped", "count": 2},
        {"kind": "brackets", "action": "retried", "count": 1},
        {"kind": "third_person", "action": "noted", "count": 5},
    ]
    assert (await report(loop, handle, speech_stops=stops)).status_code == 200
    with acting_on("pipecat"):
        snapshot = await PipecatEngine().get_execution(handle)
        await pipeline._upsert_call(place.tenant, place.agent, snapshot, place.ref)
    after = await on_the_page()
    assert after["brackets"]["stopped"] - before["brackets"]["stopped"] == 3
    assert after["brackets"]["state"] in ("stopped", "reaching", "back")
    assert after["third_person"]["stopped"] == before["third_person"]["stopped"]


async def test_a_call_is_sent_the_loops_lines_and_the_consoles_waits(
    place: Place, loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the founder saves is said and kept on the next call, with no deploy of the loop."""
    monkeypatch.setattr(get_settings(), "own_loop_goodbye_wait_ms", 2500)
    monkeypatch.setattr(get_settings(), "own_loop_wrap_up_seconds", 45)
    handle = await dial(place)
    language = (await open_placed(loop, handle))["speaking"]["language"]
    spoken_lines.install({("trouble", language): "The founder wrote this."})
    try:
        session = await open_placed(loop, handle)
    finally:
        spoken_lines.install(None)
    assert session["own_lines"][language] == {
        **voice_lines.lines_for(language),
        "trouble": "The founder wrote this.",
    }
    assert session["manners"]["goodbye_wait_ms"] == 2500
    assert session["manners"]["wrap_up_s"] == 45


async def test_a_call_that_comes_in_is_the_numbers_agents_and_on_the_clients_screen(
    place: Place, loop: httpx.AsyncClient
) -> None:
    opened = await rings(loop, place.e164)
    again = await rings(loop, place.e164, call=opened["_carrier_call_id"])
    assert again["engine_call_id"] == opened["engine_call_id"]
    _, call = records.parse_call_ref(opened["engine_call_id"])
    async with tenant_session(place.tenant) as session:
        shown = (
            await session.execute(
                text(
                    "SELECT agent_id, direction, from_e164, to_e164, status FROM calls "
                    "WHERE id = :id"
                ),
                {"id": call},
            )
        ).one()
    assert tuple(shown) == (place.agent, "inbound", CALLER, place.e164, "in_progress")


async def test_a_number_on_a_line_is_answered_as_the_line(
    place: Place, loop: httpx.AsyncClient
) -> None:
    line = uuid7()
    ref = await PipecatEngine().create_agent(
        config(place.tenant, place.agent, holder=str(line), system_prompt="Only take bookings.")
    )
    async with tenant_session(place.tenant) as session:
        await session.execute(
            text(
                "INSERT INTO inbound_lines (id, tenant_id, name, agent_id, engine_agent_ref, "
                "published_at) VALUES (:id, :tid, 'Bookings', :aid, :ref, now())"
            ),
            {"id": line, "tid": place.tenant, "aid": place.agent, "ref": ref},
        )
        await session.execute(
            text("UPDATE phone_numbers SET inbound_line_id = :l, agent_id = NULL WHERE id = :n"),
            {"l": line, "n": place.number_id},
        )
        await _route(session, place.tenant, place.agent, ref, line)
    opened = await rings(loop, place.e164)
    assert "Only take bookings." in opened["system_prompt"]
    assert (await records.read_call(opened["engine_call_id"])).engine_agent_ref == ref


async def test_a_forwarding_tests_arrival_is_counted_by_the_phone_companys_id(
    place: Place, loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Our loop may ask for one call twice at once, and each asking mints an id of its own: by
    that id one arrival reads as two, and a line that takes one call at a time is told it takes
    two."""
    counted: list[str | None] = []

    async def arrival(_session: Any, *, engine_call_id: str | None, **_: Any) -> LookupVerdict:
        counted.append(engine_call_id)
        return LookupVerdict(test_id=None, caller_hidden=False)

    monkeypatch.setattr(service, "record_lookup_arrival", arrival)
    session = await rings(loop, place.e164)
    row = await records.read_call(session["engine_call_id"])
    assert counted == [row.carrier_call_id] and row.carrier_call_id


async def test_a_number_our_carrier_holds_goes_on_answering_after_its_agent_moved(
    place: Place, loop: httpx.AsyncClient
) -> None:
    """Moved to Bolna, the agent keeps what it had here for the numbers that did not move."""
    moved_to = f"bolna:{uuid.uuid4()}"
    async with tenant_session(place.tenant) as session:
        await session.execute(
            text(
                "INSERT INTO engine_agent_routes (engine, engine_agent_ref, tenant_id, agent_id, "
                "active, created_at, updated_at) VALUES ('bolna', :ref, :t, :a, true, now(), now())"
            ),
            {"ref": moved_to, "t": place.tenant, "a": place.agent},
        )
        await session.execute(
            text("UPDATE agents SET engine_agent_ref = :ref WHERE id = :a"),
            {"ref": moved_to, "a": place.agent},
        )
        await leave_engine_agent(
            session,
            tenant_id=place.tenant,
            agent_id=place.agent,
            ref=place.ref,
        )
    opened = await rings(loop, place.e164)
    assert (await records.read_call(opened["engine_call_id"])).engine_agent_ref == place.ref
    # Every reason not to answer still applies to it.
    await PipecatEngine().override_call_script(
        place.ref, opening_line="We are closed.", system_prompt="Say the shop is closed."
    )
    assert (await rings(loop, place.e164))["first_words"] == "We are closed."
    await _tenant_sql(place, "UPDATE agents SET status = 'paused' WHERE id = :a")
    assert (await rings(loop, place.e164))["reason"] == "agent_off"


async def _tenant_sql(place: Place, statement: str, **values: Any) -> None:
    async with tenant_session(place.tenant) as session:
        await session.execute(
            text(statement), {"t": place.tenant, "a": place.agent, "n": place.number_id, **values}
        )


@pytest.mark.parametrize(
    ("statement", "reason"),
    [
        ("UPDATE agents SET status = 'paused' WHERE id = :a", "agent_off"),
        (
            "UPDATE agents SET inbound_silence_reason = :silence, "
            "inbound_silenced_at = now() WHERE id = :a",
            "agent_unsafe",
        ),
        ("UPDATE agents SET direction = 'outbound' WHERE id = :a", "no_agent"),
        ("UPDATE agents SET engine_agent_ref = 'ag_other' WHERE id = :a", "agent_elsewhere"),
        ("UPDATE organizations SET status = 'churned' WHERE id = :t", "account_closed"),
        ("UPDATE phone_numbers SET agent_id = NULL WHERE id = :n", "no_agent"),
        ("UPDATE phone_numbers SET released_at = now() WHERE id = :n", "number_unknown"),
        ("DELETE FROM pipecat_agents WHERE agent_id = :a", "not_published"),
        (
            "INSERT INTO phone_number_holds (id, tenant_id, number_id, reason) VALUES "
            "(gen_random_uuid(), :t, :n, 'agent_stopped')",
            "number_held",
        ),
    ],
)
async def test_a_call_no_agent_may_take_is_refused_in_one_word(
    place: Place, loop: httpx.AsyncClient, statement: str, reason: str
) -> None:
    values = {"silence": INBOUND_SILENCE_TRUTHFUL_ANSWER} if ":silence" in statement else {}
    if "phone_number_holds" in statement:
        from apps.api.agents.models import NUMBER_HOLD_REASONS

        statement = statement.replace("agent_stopped", NUMBER_HOLD_REASONS[0])
    await _tenant_sql(place, statement, **values)
    refused = await rings(loop, place.e164)
    assert {k: v for k, v in refused.items() if k != "_carrier_call_id"} == {
        "refused": True,
        "reason": reason,
    }


async def test_a_person_ringing_our_test_number_back_is_refused_without_an_alarm(
    loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The shared test number is ours, not an account's: a call back to it is not a number
    somebody forgot to point away."""
    monkeypatch.setattr(get_settings(), "trial_caller_number", "+919000000123")
    with alert_scope() as raised:
        assert (await rings(loop, "+919000000123"))["reason"] == "platform_line"
        assert (await rings(loop, "+919000000124"))["reason"] == "number_unknown"
    assert raised == ["voice_call_refused"]


async def test_a_call_that_arrives_without_our_keys_is_refused_and_alarmed(
    place: Place, loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "gemini_api_key", "")
    with alert_scope() as raised:
        assert (await rings(loop, place.e164))["reason"] == "not_set_up"
    assert raised == ["voice_call_refused"]


async def test_an_account_with_no_credit_answers_with_the_neutral_line(
    place: Place, loop: httpx.AsyncClient
) -> None:
    await fund_wallet(place.tenant, "-10000.00")
    opened = await rings(loop, place.e164)
    assert opened["first_words"].endswith(CREDIT_STOP_MESSAGE)
    assert "Answer questions about the shop." not in opened["system_prompt"]
    assert opened["tools"] == [] and opened["manners"]["end_when_finished"]
    assert (await PipecatEngine().get_execution(opened["engine_call_id"])).turned_away


async def test_a_stopped_agent_says_its_stop_and_nothing_else(
    place: Place, loop: httpx.AsyncClient
) -> None:
    await PipecatEngine().override_call_script(
        place.ref, opening_line="We are closed.", system_prompt="Say the shop is closed."
    )
    opened = await rings(loop, place.e164)
    assert opened["first_words"] == "We are closed."
    assert "Say the shop is closed." in opened["system_prompt"]
    assert (await PipecatEngine().get_execution(opened["engine_call_id"])).turned_away
    # Publishing lifts it.
    await PipecatEngine().update_agent(place.ref, config(place.tenant, place.agent))
    again = await rings(loop, place.e164)
    assert again["first_words"] != "We are closed."
    assert not (await PipecatEngine().get_execution(again["engine_call_id"])).turned_away


# --- who may ask ----------------------------------------------------------------------------


@pytest.mark.parametrize("header", ["", "Bearer ", "Bearer wrong", f"Bearer {'w' * 39}"])
async def test_only_our_loop_is_listened_to(
    place: Place, loop: httpx.AsyncClient, header: str
) -> None:
    handle = await dial(place)
    body = a_report(await records.read_call(handle)).model_dump(mode="json")
    for path, sent in (
        ("open", {"carrier": "plivo", "carrier_call_id": "x"}),
        (f"{handle}/end", body),
        (f"{handle}/so-far", body),
        (f"{handle}/leaving", None),
        (f"{handle}/hand-over", None),
    ):
        answer = await loop.post(
            f"{SESSIONS_PATH}/{path}", json=sent, headers={"Authorization": header}
        )
        assert answer.status_code == 401, path


async def test_a_stranger_is_refused_before_any_body_is_read(
    place: Place, loop: httpx.AsyncClient
) -> None:
    """A body that does not parse is still a 401 without our secret: a 422 would describe the
    shape of a session request and a call report to whoever asked."""
    handle = await dial(place)
    for path in ("open", f"{handle}/end"):
        answer = await loop.post(
            f"{SESSIONS_PATH}/{path}", json={"nonsense": 1}, headers={"Authorization": ""}
        )
        assert answer.status_code == 401, path
        assert "carrier" not in answer.text


async def test_nothing_is_accepted_while_no_secret_is_set(
    carrier: FakeCarrier, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "voice_worker_api_token", "")
    assert not service.verify_loop("") and not service.verify_loop("Bearer unset")


async def test_a_forged_or_moved_claim_opens_nothing(place: Place, loop: httpx.AsyncClient) -> None:
    other = await make_place()
    mine, theirs = await dial(place), await dial(other)
    row = await records.read_call(mine)
    good = placed_claim(mine, carrier_call_id=row.carrier_call_id or "")

    async def asked(**change: Any) -> str:
        body = {**_signed(good, row.carrier_call_id or ""), **change}
        with alert_scope() as raised:
            answer = (await loop.post(f"{SESSIONS_PATH}/open", json=body)).json()
        assert raised == ["voice_call_refused"]
        return str(answer["reason"])

    assert await asked(signature="0" * 64) == "claim_not_ours"
    assert (
        await asked(claim=placed_claim(theirs, carrier_call_id=row.carrier_call_id or ""))
        == "claim_not_ours"
    )
    assert await asked(carrier_call_id="somebody-elses") == "claim_not_ours"
    # A held number's forward document is ours, and opens no call.
    forward = forward_claim(to="+919876500099")
    assert await asked(claim=forward, signature=sign_call_claim(forward)) == "claim_not_ours"
    assert (await records.read_call(theirs)).opened_at is None


async def test_a_hand_over_claim_opens_no_stream(place: Place, loop: httpx.AsyncClient) -> None:
    """The address that dials the person carries a claim we signed, naming the call; it is not
    a stream's, and opening one with it would give a stranger who read it the call's agent."""
    handle = await dial(place)
    row = await records.read_call(handle)
    call = row.carrier_call_id or ""
    moved = hand_over_claim(handle, to=STAFF, caller_id=place.e164)
    with alert_scope() as raised:
        answer = (await loop.post(f"{SESSIONS_PATH}/open", json=_signed(moved, call))).json()
    assert answer["reason"] == "claim_not_ours" and raised == ["voice_call_refused"]
    assert (await records.read_call(handle)).opened_at is None


async def test_an_old_claim_opens_no_new_call_but_still_reopens_its_own(
    place: Place, loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    handle = await dial(place)
    row = await records.read_call(handle)
    long_ago = datetime.now(UTC).timestamp() - call_claims.CLAIM_FRESH_S - 5
    with monkeypatch.context() as then:
        then.setattr(call_claims.time, "time", lambda: long_ago)
        stale = placed_claim(handle, carrier_call_id=row.carrier_call_id or "")
        rang = inbound_claim("in-old", from_number=CALLER, to_number=place.e164)
    for claim, call in ((stale, row.carrier_call_id or ""), (rang, "in-old")):
        answer = await loop.post(f"{SESSIONS_PATH}/open", json=_signed(claim, call))
        assert answer.json()["reason"] == "claim_expired"
    await open_placed(loop, handle)
    again = await loop.post(f"{SESSIONS_PATH}/open", json=_signed(stale, row.carrier_call_id or ""))
    assert again.json()["engine_call_id"] == handle


async def test_a_call_that_is_over_is_not_opened_again(
    place: Place, loop: httpx.AsyncClient
) -> None:
    handle = await dial(place)
    await open_placed(loop, handle)
    await report(loop, handle)
    assert (await open_placed(loop, handle))["reason"] == "call_over"


async def test_a_stream_whose_address_carries_nothing_is_believed_only_from_the_phone_company(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier
) -> None:
    call = f"in-{uuid.uuid4()}"
    body = {"carrier": "plivo", "carrier_call_id": call, "to_number": place.e164}
    assert (await loop.post(f"{SESSIONS_PATH}/open", json=body)).json()["reason"] == "call_unknown"
    carrier.said[call] = CarrierEvent(
        carrier="plivo",
        carrier_call_id=call,
        status="in_progress",
        terminal=False,
        direction="inbound",
        from_number=CALLER,
        to_number=place.e164,
    )
    opened = (await loop.post(f"{SESSIONS_PATH}/open", json=body)).json()
    assert opened["direction"] == "inbound"


async def test_strangers_who_name_calls_do_not_use_up_our_requests_to_the_phone_company(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []

    async def call(carrier_call_id: str) -> CarrierEvent | None:
        asked.append(carrier_call_id)
        return None

    monkeypatch.setattr(carrier, "call", call)
    monkeypatch.setattr(service, "UNSIGNED_A_MINUTE", 3)
    for key in await get_redis().keys("whyb:voice:unsigned:*"):
        await get_redis().delete(key)
    for number in range(12):
        body = {"carrier": "plivo", "carrier_call_id": f"made-up-{number}"}
        assert (await loop.post(f"{SESSIONS_PATH}/open", json=body)).json()["refused"]
    # Twelve in a moment can fall in two minutes.
    assert 3 <= len(asked) <= 6

    await rings(loop, place.e164)


async def test_a_call_we_placed_through_a_flow_is_never_answered_as_a_callers(
    place: Place, loop: httpx.AsyncClient
) -> None:
    """Exotel's flow asks one address for every call in it, so a call we placed says only that it
    is one. Picked up before its dial had answered us, it has no row under that id yet."""
    handle = await dial(place)
    row = await records.read_call(handle)
    await set_call(handle, "carrier_call_id = NULL, carrier = 'exotel'")
    sid = uuid.uuid4().hex
    body = {**_signed(unnamed_claim(sid), sid), "carrier": "exotel"}
    assert (await loop.post(f"{SESSIONS_PATH}/open", json=body)).status_code == 503
    await set_call(handle, "carrier_call_id = :sid", sid=sid)
    opened = (await loop.post(f"{SESSIONS_PATH}/open", json=body)).json()
    assert (opened["engine_call_id"], opened["direction"]) == (row.ref, "outbound")


# --- callers our loop does not take ----------------------------------------------------------


@pytest.fixture
async def hooks(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.setattr(carrier_routes, "plivo_tokens", plivo_holds_the_test_token)
    await get_redis().delete(loop_reading.KEY)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=voice_app),
        base_url="http://hooks",
        event_hooks={"request": [sign_as_plivo]},
    ) as client:
        yield client
    await get_redis().delete(loop_reading.KEY)


def _asks(path: str, **query: str) -> str:
    key = {"callback_key": engine_callback_secret("pipecat"), **query}
    return f"{call_claims.CARRIER_PATH}/{path}?{httpx.QueryParams(key)}"


async def _loop_is(standing: loop_reading.LoopStanding, *, age_s: float = 0) -> None:
    await loop_reading.keep_reading(
        loop_reading.LoopReading(standing, taken_at=time.time() - age_s)
    )


async def _give_a_phone(place: Place, phone: str = STAFF) -> None:
    await _tenant_sql(
        place,
        "INSERT INTO heal_fallback_phones (id, tenant_id, phone_e164, created_at, updated_at) "
        "VALUES (:id, :t, :phone, now(), now())",
        id=uuid7(),
        phone=phone,
    )


def _comes_in(place: Place, call: str, caller: str = CALLER) -> dict[str, str]:
    said = {"CallUUID": call, "From": caller[1:], "To": place.e164[1:], "Direction": "inbound"}
    return {**said, "CallStatus": "ringing"}


async def _calls_of(place: Place) -> list[tuple[str, str, int | None]]:
    async with tenant_session(place.tenant) as session:
        rows = await session.execute(text("SELECT status, cause, duration_s FROM voice_calls"))
        return [(str(r[0]), str(r[1]), r[2]) for r in rows.all()]


@pytest.mark.parametrize("standing,cause", [("down", "loop_down"), ("full", "loop_full")])
async def test_a_caller_hears_a_busy_line_and_is_kept_as_missed_while_our_loop_takes_nobody(
    place: Place,
    hooks: httpx.AsyncClient,
    standing: loop_reading.LoopStanding,
    cause: str,
) -> None:
    await _loop_is(standing)
    call = f"in-{uuid.uuid4()}"
    answer = await hooks.post(_asks("plivo/answer"), data=_comes_in(place, call))
    assert '<Hangup reason="busy"/>' in answer.text and "<Stream" not in answer.text
    with alert_scope() as raised:
        await callback(
            None,
            {**_comes_in(place, call), "CallStatus": "completed", "Duration": "0"},
        )
    # The watch pages about the loop itself; each caller is not a second outage.
    assert raised == []
    assert await _calls_of(place) == [("no_answer", cause, None)]
    async with tenant_session(place.tenant) as session:
        seen = (await session.execute(text("SELECT from_e164 FROM calls"))).all()
    assert [str(row[0]) for row in seen] == [CALLER]


async def test_a_business_that_gave_a_phone_has_it_rung_and_pays_nothing(
    place: Place, hooks: httpx.AsyncClient
) -> None:
    await _loop_is("down")
    await _give_a_phone(place)
    call = f"in-{uuid.uuid4()}"
    said = (await hooks.post(_asks("plivo/answer"), data=_comes_in(place, call))).text
    dial = ElementTree.fromstring(said)
    assert [part.tag for part in dial] == ["Dial", "Hangup"]
    assert dial.findtext("Dial/Number") == STAFF[1:] and dial[0].get("callerId") == place.e164[1:]
    over = {
        **_comes_in(place, call),
        "CallStatus": "completed",
        "Duration": "95",
        "AnswerTime": "x",
    }
    assert dial[0].get("redirect") == "false" and dial[0].get("action") == dial[0].get(
        "callbackUrl"
    )
    told = str(dial[0].get("callbackUrl")).split("example.test")[-1]
    assert "/plivo/phone-result?" in told
    # The record waits for word of that phone, whose leg we pay for.
    assert await callback(None, over) == "awaiting_phone"
    with pytest.MonkeyPatch.context() as patch:
        noted: list[dict[str, Any]] = []

        async def enqueue(job: str, payload: dict[str, Any], *args: Any, **kwargs: Any) -> str:
            noted.append(payload)
            return "job"

        patch.setattr(webhook_routes, "enqueue", enqueue)
        leg = {"DialALegUUID": call, "DialBLegUUID": "b-1", "DialAction": "answer"}
        await hooks.post(told, data=leg)
        assert noted == [], "only the end of the leg says how long it was"
        await hooks.post(told, data={**leg, "DialAction": "hangup", "DialBLegDuration": "71"})
    assert await voice_calls.settle_carrier_event({}, noted[0]) == "phone:heard"
    assert await _calls_of(place) == [("failed", "loop_down", None)]
    assert await _phone_of(call) == (95, 71)
    assert await voice_calls.settle_carrier_event({}, noted[0]) == "phone:known"

    # A phone that forwards to us shows our own number: ringing it again would never end.
    again = await hooks.post(_asks("plivo/answer"), data=_comes_in(place, "in-again", place.e164))
    themselves = await hooks.post(_asks("plivo/answer"), data=_comes_in(place, "in-self", STAFF))
    assert "<Dial" not in again.text and "<Dial" not in themselves.text


async def _phone_of(call: str) -> tuple[int | None, int | None] | None:
    found = await records.find_call(call)
    assert found is not None
    leg = (await PipecatEngine().get_execution(records.call_ref(*found))).phone_leg
    return None if leg is None else (leg.caller_s, leg.person_s)


async def test_a_phones_leg_told_first_unanswered_or_never(
    place: Place, hooks: httpx.AsyncClient, carrier: FakeCarrier
) -> None:
    await _loop_is("down")
    await _give_a_phone(place)

    async def rung() -> str:
        call = f"in-{uuid.uuid4()}"
        await hooks.post(_asks("plivo/answer"), data=_comes_in(place, call))
        return call

    def ended(call: str, seconds: int) -> dict[str, str]:
        answered = {"AnswerTime": "x"} if seconds else {}
        over = {**_comes_in(place, call), "CallStatus": "completed", "Duration": str(seconds)}
        return {**over, **answered}

    first = await rung()
    leg = {"DialALegUUID": first, "DialAction": "hangup"}
    assert await callback(None, leg, kind="phone") == "phone:untold"
    told = {**leg, "DialBLegDuration": "33"}
    assert await callback(None, told, kind="phone") == "phone:kept"
    assert await callback(None, ended(first, 40)) == "closed"
    assert await _phone_of(first) == (40, 33)

    nobody = await rung()
    assert await callback(None, ended(nobody, 0)) == "closed"
    assert await _phone_of(nobody) is None
    rang_out = await rung()
    assert await callback(None, ended(rang_out, 12)) == "awaiting_phone"
    silent = {"DialALegUUID": rang_out, "DialStatus": "no-answer"}
    assert await callback(None, silent, kind="phone") == "phone:heard"
    assert await _phone_of(rang_out) == (12, 0)

    never = await rung()
    assert await callback(None, ended(never, 50)) == "awaiting_phone"
    handle = records.call_ref(*(await records.find_call(never) or pytest.fail("no call")))
    carrier.said[never] = CarrierEvent(
        carrier="plivo", carrier_call_id=never, status="completed", terminal=True, duration_s=50
    )
    await voice_calls.sweep_voice_calls({})
    assert await ingests(handle) == 0, "it has just ended"
    await set_call(handle, "carrier_over_at = now() - make_interval(mins => 3)")
    await voice_calls.sweep_voice_calls({})
    assert await _phone_of(never) == (50, None) and await ingests(handle) == 1
    late = {"DialALegUUID": never, "DialAction": "hangup", "DialBLegDuration": "44"}
    assert await callback(None, late, kind="phone") == "phone:heard"
    assert await _phone_of(never) == (50, 44) and await ingests(handle) == 2


async def test_a_rung_phone_is_still_costed_when_the_note_of_it_is_lost(
    place: Place, hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Redis does not answer, or not in time: the caller is put through all the same, the call is
    settled without waiting, and the phone's leg is added when it is told of."""
    await _loop_is("down")
    await _give_a_phone(place)

    class NoRedis:
        async def set(self, *_a: object, **_kw: object) -> None:
            raise ConnectionError("away")

        async def get(self, *_a: object) -> None:
            raise ConnectionError("away")

    async def too_slow(_call: str) -> None:
        raise TimeoutError

    call = f"in-{uuid.uuid4()}"
    with monkeypatch.context() as away:
        away.setattr(carrier_routes, "note_phone_rung", too_slow)
        said = await hooks.post(_asks("plivo/answer"), data=_comes_in(place, call))
    assert "<Dial" in said.text
    with monkeypatch.context() as away:
        away.setattr(untaken_callers, "get_redis", NoRedis)
        await untaken_callers.note_phone_rung(call)
        over = {**_rang(place, call), "Duration": "60"}
        assert await callback(None, over) == "closed"
    handle = records.call_ref(*(await records.find_call(call) or pytest.fail("no call")))
    leg = {"DialALegUUID": call, "DialAction": "hangup", "DialBLegDuration": "50"}
    assert await callback(None, leg, kind="phone") == "phone:heard"
    assert await _phone_of(call) == (60, 50) and await ingests(handle) == 2
    # Nothing is written back to a call whose facts have been cleared or erased.
    await set_call(handle, "dial_sealed = NULL")
    assert await callback(None, leg, kind="phone") == "unknown"


async def test_no_phone_is_rung_for_a_number_whose_agent_is_off(
    place: Place, hooks: httpx.AsyncClient
) -> None:
    await _loop_is("down")
    await _give_a_phone(place)
    await _tenant_sql(place, "UPDATE agents SET status = 'paused' WHERE id = :a", a=place.agent)
    said = await hooks.post(_asks("plivo/answer"), data=_comes_in(place, f"in-{uuid.uuid4()}"))
    assert "<Dial" not in said.text and 'reason="busy"' in said.text


async def test_an_old_reading_or_none_tries_the_loop(
    place: Place, hooks: httpx.AsyncClient
) -> None:
    for age in (None, loop_reading.ANSWER_READING_S + 1):
        if age is not None:
            await _loop_is("down", age_s=age)
        said = await hooks.post(_asks("plivo/answer"), data=_comes_in(place, "in-x"))
        assert "<Stream" in said.text
    handle = await dial(place)
    await _loop_is("down")
    ours = await hooks.post(_asks("plivo/answer", ref=handle), data={"CallUUID": "out-1"})
    assert "<Hangup/>" in ours.text and "<Dial" not in ours.text


async def test_a_stream_that_never_reached_the_loop_is_not_left_silent(
    place: Place, loop: httpx.AsyncClient, hooks: httpx.AsyncClient
) -> None:
    """ "Subsequent XML executes only after stream disconnects": our address is what follows the
    stream of every call that comes in."""
    call = f"in-{uuid.uuid4()}"
    first = (await hooks.post(_asks("plivo/answer"), data=_comes_in(place, call))).text
    then = str(ElementTree.fromstring(first).findtext("Redirect")).split("example.test")[-1]
    assert ElementTree.fromstring(first)[-1].tag == "Redirect"
    failed = (await hooks.post(then, data=_comes_in(place, call))).text
    assert NOT_TAKEN_MESSAGE in failed and "<Hangup/>" in failed
    await _give_a_phone(place)
    phoned = ElementTree.fromstring((await hooks.post(then, data=_comes_in(place, call))).text)
    assert [part.tag for part in phoned] == ["Dial", "Speak", "Hangup"]

    opened = await rings(loop, place.e164)
    over = await hooks.post(then, data=_comes_in(place, opened["_carrier_call_id"]))
    assert [part.tag for part in ElementTree.fromstring(over.text)] == ["Hangup"]


async def test_exotels_connect_step_rings_the_phone_only_for_a_caller_we_never_had(
    place: Place, loop: httpx.AsyncClient, hooks: httpx.AsyncClient
) -> None:
    await _give_a_phone(place)
    nobody = {"destination": {"numbers": []}}
    who = {"CallFrom": f"0{CALLER[3:]}", "CallTo": f"0{place.e164[3:]}", "Direction": "incoming"}
    call = uuid.uuid4().hex
    said = (await hooks.get(_asks("exotel/hand-over", CallSid=call, **who))).json()
    assert said["destination"] == {"numbers": [STAFF]}
    assert said["outgoing_phone_number"] == place.e164
    told = said["dial_passthru_event_url"].split("example.test")[-1]
    assert (await hooks.get(f"{told}&CallSid={call}&DialCallStatus=completed")).status_code == 200
    placed = {**who, "Direction": "outbound-dial"}
    assert (await hooks.get(_asks("exotel/hand-over", CallSid=call, **placed))).json() == nobody

    had = uuid.uuid4().hex
    claim = inbound_claim(had, from_number=CALLER, to_number=place.e164)
    body = {**_signed(claim, had), "carrier": "exotel"}
    assert (await loop.post(f"{SESSIONS_PATH}/open", json=body)).json()["direction"] == "inbound"
    assert (await hooks.get(_asks("exotel/hand-over", CallSid=had, **who))).json() == nobody


# --- callers our loop lost --------------------------------------------------------------------


async def _has(
    loop: httpx.AsyncClient, place: Place, call: str = "", *, carrier: str = "plivo"
) -> dict[str, Any]:
    """Somebody rings, and a loop that says when it leaves has them."""
    call = call or f"in-{uuid.uuid4()}"
    claim = inbound_claim(call, from_number=CALLER, to_number=place.e164)
    body = {**_signed(claim, call), "carrier": carrier, "announces": True}
    return {
        **(await loop.post(f"{SESSIONS_PATH}/open", json=body)).json(),
        "_carrier_call_id": call,
    }


def _document(answer: httpx.Response) -> Any:
    return ElementTree.fromstring(answer.text)


def _path(address: str | None) -> str:
    return str(address).split("example.test")[-1]


async def _reopened(loop: httpx.AsyncClient, document: Any, call: str) -> httpx.Response:
    query = parse_qs(urlsplit(str(document.findtext("Stream"))).query)
    said = json.loads(base64.urlsafe_b64decode(query["body"][0]))
    body = {"carrier": "plivo", "carrier_call_id": call, "claim": said["c"], "signature": said["s"]}
    return await loop.post(f"{SESSIONS_PATH}/open", json={**body, "announces": True})


async def _so_far(loop: httpx.AsyncClient, handle: str, **more: Any) -> None:
    body = a_report(await records.read_call(handle), **{"recorded": False, **more})
    told = await loop.post(f"{SESSIONS_PATH}/{handle}/so-far", json=body.model_dump(mode="json"))
    assert told.status_code == 200


_ENDED = {"CallStatus": "completed", "Duration": "140", "AnswerTime": "x"}


async def test_a_caller_whose_loop_died_goes_on_with_another_once(
    place: Place, loop: httpx.AsyncClient, hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "own_loop_reconnects", 1)
    opened = await _has(loop, place)
    handle, call = opened["engine_call_id"], opened["_carrier_call_id"]
    assert opened["comes_back"] is True
    await _so_far(loop, handle)
    assert (await PipecatEngine().get_execution(handle)).transcript == [], "the call goes on"

    live = {**_comes_in(place, call), "CallStatus": "in-progress"}
    given = _document(await hooks.post(_asks("plivo/stream-over"), data=live))
    assert [part.tag for part in given] == ["Wait", "Stream", "Redirect"]
    # The phone company may ask twice, and is told the same.
    assert len(_document(await hooks.post(_asks("plivo/stream-over"), data=live))) == 3
    early = await _reopened(loop, given, call)
    assert early.status_code == 503, "the loop may be alive, and know more"
    monkeypatch.setattr(service, "PART_REPORT_WAIT_S", -2.0)
    with alert_scope() as raised:
        back = (await _reopened(loop, given, call)).json()
        same = (await _reopened(loop, given, call)).json()
    assert raised == ["voice_loop_lost_call"]
    assert back["engine_call_id"] == handle and back["part"] == same["part"] == 1
    assert back["came_back"]["note"] == service.LINE_BROKE_SAY and back["first_words"] == ""
    assert [t["text"] for t in back["came_back"]["turns"]] == ["Namaskaram.", "Appointment kavali."]
    assert back["comes_back"] is False

    # It breaks again: once is all the console allows.
    then = _path(given.findtext("Redirect"))
    with alert_scope() as raised:
        sorry = await hooks.post(then, data=live)
    assert NOT_TAKEN_MESSAGE in sorry.text and "<Stream" not in sorry.text
    assert raised == ["voice_reconnects_used_up"]
    await report(
        loop,
        handle,
        part=1,
        cut_off=True,
        turns=[ReportedTurn(speaker="caller", text="Thank you.", start_ms=2000)],
    )
    await callback(handle, {"CallUUID": call, **_ENDED})
    assert await ingests(handle) == 1
    snapshot = await PipecatEngine().get_execution(handle)
    assert [turn.text for turn in snapshot.transcript] == [
        "Namaskaram.",
        "Appointment kavali.",
        "Thank you.",
    ]
    assert snapshot.handoff is None, "nobody was put through"
    assert snapshot.llm_usage is not None and snapshot.llm_usage.input_tokens == 1800
    assert await _calls_of(place) == [("completed", "caller_hung_up", snapshot.duration_s)]


def _turn(speaker: str, said: str, at_ms: int) -> ReportedTurn:
    return ReportedTurn(speaker=speaker, text=said, start_ms=at_ms, end_ms=at_ms + 800)


async def _drops(
    hooks: httpx.AsyncClient, loop: httpx.AsyncClient, address: str, live: dict[str, str]
) -> tuple[Any, dict[str, Any]]:
    """The stream at `address`'s call breaks and its loop dies: what the phone company is given,
    and the session the next loop gets. A claim's time is in whole seconds, and two breaks of one
    call are at least the two seconds of quiet apart."""
    await asyncio.sleep(1.1)
    given = _document(await hooks.post(address, data=live))
    assert [part.tag for part in given] == ["Wait", "Stream", "Redirect"]
    back = await _reopened(loop, given, live["CallUUID"])
    assert back.status_code == 200, back.text
    return given, back.json()


async def test_a_caller_whose_line_breaks_twice_goes_on_both_times_with_everything_said(
    place: Place, loop: httpx.AsyncClient, hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The console's default puts a caller back twice. Each loop that goes on is given every turn
    and every tool answer the ones before it kept, on the call's clock, and the third break hands
    the caller on with an alarm."""
    assert get_settings().own_loop_reconnects == 2
    monkeypatch.setattr(service, "PART_REPORT_WAIT_S", -2.0)
    opened = await _has(loop, place)
    handle, call = opened["engine_call_id"], opened["_carrier_call_id"]
    live = {**_comes_in(place, call), "CallStatus": "in-progress"}
    booked = ToolRun(name="book_visit", at_ms=2500, answer='{"status": "booked"}')
    await _so_far(
        loop,
        handle,
        turns=[_turn("agent", "Namaskaram.", 0), _turn("caller", "Book Friday.", 1200)],
        tool_runs=[booked],
    )

    given, first = await _drops(hooks, loop, _asks("plivo/stream-over"), live)
    assert first["part"] == 1 and first["comes_back"] is True and first["first_words"] == ""
    assert [t["text"] for t in first["came_back"]["turns"]] == ["Namaskaram.", "Book Friday."]
    assert [r["name"] for r in first["came_back"]["tool_runs"]] == ["book_visit"]
    began = first["came_back"]["began_ms"]
    await _so_far(loop, handle, part=1, turns=[_turn("agent", "Booked for Friday.", 300)])

    given, second = await _drops(hooks, loop, _path(given.findtext("Redirect")), live)
    assert second["part"] == 2 and second["comes_back"] is False
    turns = second["came_back"]["turns"]
    assert [t["text"] for t in turns] == ["Namaskaram.", "Book Friday.", "Booked for Friday."]
    assert turns[-1]["start_ms"] == began + 300, "on the call's clock"
    assert second["came_back"]["tool_runs"][0]["at_ms"] == 2500

    then = _path(given.findtext("Redirect"))
    with alert_scope() as raised:
        sorry = await hooks.post(then, data=live)
    assert NOT_TAKEN_MESSAGE in sorry.text and "<Stream" not in sorry.text
    assert raised == ["voice_reconnects_used_up"]
    await report(loop, handle, part=2, cut_off=True, turns=[_turn("caller", "Thanks.", 100)])
    await callback(handle, {"CallUUID": call, **_ENDED})
    assert await ingests(handle) == 1
    snapshot = await PipecatEngine().get_execution(handle)
    assert [turn.text for turn in snapshot.transcript] == [
        "Namaskaram.",
        "Book Friday.",
        "Booked for Friday.",
        "Thanks.",
    ]
    assert await _calls_of(place) == [("completed", "caller_hung_up", snapshot.duration_s)]


async def test_a_stream_that_dies_before_any_loop_opens_it_is_tried_no_more_than_allowed(
    place: Place, loop: httpx.AsyncClient, hooks: httpx.AsyncClient
) -> None:
    """A loop that takes the caller and dies at once never tells our API, so the caller is still
    held as one to put back: the count travels in the phone company's address instead."""
    opened = await _has(loop, place)
    live = {**_comes_in(place, opened["_carrier_call_id"]), "CallStatus": "in-progress"}
    address, streams = _asks("plivo/stream-over"), 0
    with alert_scope() as raised:
        for _ in range(5):
            given = _document(await hooks.post(address, data=live))
            if given.find("Stream") is None:
                break
            streams += 1
            address = _path(given.findtext("Redirect"))
    assert streams == get_settings().own_loop_reconnects == 2
    assert raised == ["voice_reconnects_used_up"]
    assert NOT_TAKEN_MESSAGE in str(given.findtext("Speak"))


async def test_with_reconnects_off_a_lost_caller_is_handed_on_at_once(
    place: Place, loop: httpx.AsyncClient, hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "own_loop_reconnects", 0)
    opened = await _has(loop, place)
    assert opened["comes_back"] is False
    live = {**_comes_in(place, opened["_carrier_call_id"]), "CallStatus": "in-progress"}
    with alert_scope() as raised:
        said = await hooks.post(_asks("plivo/stream-over"), data=live)
    assert "<Stream" not in said.text and raised == ["voice_reconnects_used_up"]


async def test_a_line_that_broke_is_not_the_calls_end_until_the_phone_company_says_so(
    place: Place, loop: httpx.AsyncClient, hooks: httpx.AsyncClient
) -> None:
    """The loop is alive and reports at once, as it does of a caller who hung up."""
    opened = await _has(loop, place)
    handle, call = opened["engine_call_id"], opened["_carrier_call_id"]
    await report(loop, handle, cut_off=True)
    assert await ingests(handle) == 0
    live = {**_comes_in(place, call), "CallStatus": "in-progress"}
    given = _document(await hooks.post(_asks("plivo/stream-over"), data=live))
    with alert_scope() as raised:
        back = (await _reopened(loop, given, call)).json()
    assert raised == [] and back["part"] == 1 and len(back["came_back"]["turns"]) == 2
    await report(loop, handle, part=1, cut_off=False, end_reason="agent_finished")
    assert await ingests(handle) == 1

    # Somebody who hung up, and then one whose hang-up was never told.
    gone = await _has(loop, place)
    await report(loop, gone["engine_call_id"], cut_off=True)
    over = {"CallUUID": gone["_carrier_call_id"], **_ENDED}
    await callback(gone["engine_call_id"], over)
    assert (await PipecatEngine().get_execution(gone["engine_call_id"])).duration_s == 42
    assert await ingests(gone["engine_call_id"]) == 1


async def test_a_process_told_to_stop_is_no_fault_and_its_last_word_replaces_what_it_had_said(
    place: Place, loop: httpx.AsyncClient, hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened = await _has(loop, place)
    handle, call = opened["engine_call_id"], opened["_carrier_call_id"]
    await _so_far(loop, handle, end_reason="shut_down", cut_off=True)
    live = {**_comes_in(place, call), "CallStatus": "in-progress"}
    given = _document(await hooks.post(_asks("plivo/stream-over"), data=live))
    monkeypatch.setattr(service, "PART_REPORT_WAIT_S", -2.0)
    with alert_scope() as raised:
        assert (await _reopened(loop, given, call)).json()["part"] == 1
        # Its recording took longer to put away than the caller was made to wait.
        await _so_far(loop, handle, turns=[])
        last = [ReportedTurn(speaker="agent", text="One last word.", start_ms=1500)]
        await report(loop, handle, end_reason="shut_down", cut_off=True, turns=last)
        await report(loop, handle, part=1, end_reason="agent_finished")
    assert raised == []
    said = [turn.text for turn in (await PipecatEngine().get_execution(handle)).transcript]
    assert "One last word." in said and len(said) == 3 and await ingests(handle) == 1


async def test_a_hang_up_nobody_told_us_of_is_asked_about(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier
) -> None:
    opened = await _has(loop, place)
    handle, call = opened["engine_call_id"], opened["_carrier_call_id"]
    await report(loop, handle, cut_off=True)
    await voice_calls.sweep_voice_calls({})
    assert await ingests(handle) == 0
    await set_call(handle, "reported_at = now() - make_interval(mins => 3)")
    carrier.said[call] = CarrierEvent(
        carrier="plivo", carrier_call_id=call, status="completed", terminal=True, duration_s=50
    )
    await voice_calls.sweep_voice_calls({})
    assert await ingests(handle) == 1 and carrier.hung_up == []
    assert (await PipecatEngine().get_execution(handle)).duration_s == 42


async def test_a_call_the_loop_ended_is_never_connected_again(
    place: Place, loop: httpx.AsyncClient, hooks: httpx.AsyncClient
) -> None:
    opened = await _has(loop, place)
    handle, call = opened["engine_call_id"], opened["_carrier_call_id"]
    live = {**_comes_in(place, call), "CallStatus": "in-progress"}
    late = await loop.post(f"{SESSIONS_PATH}/{handle}/leaving", params={"part": 1})
    assert late.status_code == 200
    assert "<Stream" in (await hooks.post(_asks("plivo/stream-over"), data=live)).text
    # Nor is anybody whose call is over.
    done = {**live, "CallStatus": "completed"}
    assert len(_document(await hooks.post(_asks("plivo/stream-over"), data=done))) == 1
    await loop.post(f"{SESSIONS_PATH}/{handle}/leaving", params={"part": 0})
    over = _document(await hooks.post(_asks("plivo/stream-over"), data=live))
    assert [part.tag for part in over] == ["Hangup"]


async def test_a_loop_from_before_is_left_as_it_was(
    place: Place, loop: httpx.AsyncClient, hooks: httpx.AsyncClient
) -> None:
    """It never says it is leaving, so a goodbye and a crash look the same."""
    opened = await rings(loop, place.e164)
    call = opened["_carrier_call_id"]
    assert opened["comes_back"] is False
    live = {**_comes_in(place, call), "CallStatus": "in-progress"}
    over = _document(await hooks.post(_asks("plivo/stream-over"), data=live))
    assert [part.tag for part in over] == ["Hangup"]
    await report(loop, opened["engine_call_id"])
    assert await ingests(opened["engine_call_id"]) == 1


async def test_somebody_we_rang_is_connected_again_and_never_sent_to_the_business(
    place: Place, loop: httpx.AsyncClient, hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "own_loop_reconnects", 1)
    await _give_a_phone(place)
    handle = await dial(place)
    call = str((await records.read_call(handle)).carrier_call_id)
    answered = {"CallUUID": call, "CallStatus": "in-progress"}
    first = _document(await hooks.post(_asks("plivo/answer", ref=handle), data=answered))
    assert (await _reopened(loop, first, call)).json()["comes_back"] is True
    then = _path(first.findtext("Redirect"))
    given = _document(await hooks.post(then, data=answered))
    assert "Stream" in [part.tag for part in given]
    # Nothing had been said, so the opening is still owed, with the notices in it.
    monkeypatch.setattr(service, "PART_REPORT_WAIT_S", -2.0)
    back = (await _reopened(loop, given, call)).json()
    assert back["part"] == 1 and "AI assistant" in back["first_words"]
    last = _document(await hooks.post(_path(given.findtext("Redirect")), data=answered))
    assert [part.tag for part in last] == ["Hangup"]


async def test_when_they_cannot_have_the_agent_back_their_business_is_rung_and_not_charged(
    place: Place, loop: httpx.AsyncClient, hooks: httpx.AsyncClient, carrier: FakeCarrier
) -> None:
    await _give_a_phone(place)
    opened = await _has(loop, place)
    handle, call = opened["engine_call_id"], opened["_carrier_call_id"]
    await _so_far(loop, handle)
    await _loop_is("down")
    noted: list[dict[str, Any]] = []

    async def enqueue(job: str, payload: dict[str, Any], *args: Any, **kwargs: Any) -> str:
        noted.append(payload)
        return "job"

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(webhook_routes, "enqueue", enqueue)
        live = {**_comes_in(place, call), "CallStatus": "in-progress"}
        phoned = _document(await hooks.post(_asks("plivo/stream-over"), data=live))
    assert [part.tag for part in phoned] == ["Dial", "Speak", "Hangup"]
    assert await voice_calls.settle_carrier_event({}, noted[0]) == "phoned"
    # They talk for longer than the agent may, and are left to.
    carrier.said[call] = CarrierEvent(
        carrier="plivo", carrier_call_id=call, status="in_progress", terminal=False
    )
    await set_call(handle, "opened_at = now() - make_interval(hours => 1)")
    await voice_calls.sweep_voice_calls({})
    assert carrier.hung_up == []
    await callback(handle, {"CallUUID": call, **_ENDED, "Duration": "1900"})
    await set_call(
        handle,
        "carrier_over_at = now() - make_interval(mins => 16), "
        "created_at = now() - make_interval(mins => 25)",
    )
    carrier.said[call] = replace(
        carrier.said[call], status="completed", terminal=True, duration_s=1900
    )
    await voice_calls.sweep_voice_calls({})
    snapshot = await PipecatEngine().get_execution(handle)
    assert snapshot.duration_s is not None and snapshot.duration_s < 60
    assert len(snapshot.transcript) == 2, "what had been said is not lost with the process"
    assert await _phone_of(call) == (1900, None)
    told = str(phoned[0].get("callbackUrl"))
    assert parse_qs(urlsplit(told).query)["ref"] == [handle]
    leg = {"DialALegUUID": call, "DialAction": "hangup", "DialBLegDuration": "1800"}
    before = await ingests(handle)
    assert await callback(handle, leg, kind="phone") == "phone:heard"
    assert await _phone_of(call) == (1900, 1800) and await ingests(handle) == before + 1


async def test_a_lost_caller_on_their_business_phone_settles_once_both_legs_are_told(
    place: Place, loop: httpx.AsyncClient, hooks: httpx.AsyncClient
) -> None:
    """The loop was alive and reported while the caller was still talking to their business."""
    opened = await _has(loop, place)
    handle, call = opened["engine_call_id"], opened["_carrier_call_id"]
    row = await records.read_call(handle)
    facts = row.facts().model_copy(update={"phoned_at": datetime.now(UTC)})
    async with tenant_session(place.tenant) as session:
        await records.save_facts(session, facts, row.id)
    await report(loop, handle, cut_off=False)
    assert await ingests(handle) == 0
    await callback(handle, {"CallUUID": call, **_ENDED, "Duration": "300"})
    assert await ingests(handle) == 0, "the phone's own leg is still to be told"
    leg = {"DialALegUUID": call, "DialAction": "hangup", "DialBLegDuration": "250"}
    assert await callback(handle, leg, kind="phone") == "phone:heard"
    snapshot = await PipecatEngine().get_execution(handle)
    assert snapshot.duration_s == 42 and await _phone_of(call) == (300, 250)
    assert await ingests(handle) == 1
    # The caller's own leg told only after the call was settled: what it adds is asked for.
    await set_call(handle, "carrier_s = NULL")
    over = {"CallUUID": call, **_ENDED, "Duration": "310"}
    assert await callback(handle, over) == "already_settled"
    assert await _phone_of(call) == (310, 250) and await ingests(handle) == 2


async def test_exotel_rings_the_business_and_gives_the_caller_back_if_it_does_not_answer(
    place: Place, loop: httpx.AsyncClient, hooks: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _give_a_phone(place)
    call = uuid.uuid4().hex
    opened = await _has(loop, place, call, carrier="exotel")
    handle = opened["engine_call_id"]
    assert opened["comes_back"] is False, "its flow cannot open another stream"
    await _so_far(loop, handle)
    noted: list[dict[str, Any]] = []

    async def enqueue(job: str, payload: dict[str, Any], *args: Any, **kwargs: Any) -> str:
        noted.append(payload)
        return "job"

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(webhook_routes, "enqueue", enqueue)
        who = {"CallFrom": f"0{CALLER[3:]}", "CallTo": f"0{place.e164[3:]}"}
        said = (await hooks.get(_asks("exotel/hand-over", CallSid=call, **who))).json()
    assert said["destination"] == {"numbers": [STAFF]}
    assert await voice_calls.settle_carrier_event({}, noted[0]) == "phoned"
    # What it says of that phone is all it says of the call's end, when somebody answered.
    assert parse_qs(urlsplit(said["dial_passthru_event_url"]).query)["ref"] == [handle]
    rang = {"CallSid": call, "DialCallStatus": "busy", "DialCallDuration": "0"}
    assert await callback(handle, rang, kind="person") == "person:busy"
    assert (await records.read_call(handle)).carrier_over_at is None
    monkeypatch.setattr(service, "PART_REPORT_WAIT_S", -2.0)
    back = await _has(loop, place, call, carrier="exotel")
    assert (back["engine_call_id"], back["part"], back["first_words"]) == (handle, 1, "")
    assert back["came_back"]["note"] == service.LINE_BROKE_SAY
    await loop.post(f"{SESSIONS_PATH}/{handle}/leaving", params={"part": 1})
    ended = (await hooks.get(_asks("exotel/hand-over", CallSid=call, **who))).json()
    assert ended == {"destination": {"numbers": []}}


async def test_exotels_word_that_the_business_has_hung_up_ends_the_call(
    place: Place, loop: httpx.AsyncClient
) -> None:
    call = uuid.uuid4().hex
    handle = (await _has(loop, place, call, carrier="exotel"))["engine_call_id"]
    talked = {"CallSid": call, "DialCallStatus": "completed", "DialCallDuration": "300"}
    row = await records.read_call(handle)
    facts = row.facts().model_copy(update={"phoned_at": datetime.now(UTC)})
    async with tenant_session(place.tenant) as session:
        await records.save_facts(session, facts, row.id)
    await callback(handle, talked, kind="person")
    assert (await records.read_call(handle)).carrier_over_at is not None


async def test_a_line_that_breaks_around_a_transfer_is_one_call_and_one_transfer(
    place: Place, loop: httpx.AsyncClient, hooks: httpx.AsyncClient, carrier: FakeCarrier
) -> None:
    await _somebody_on_duty(place)
    opened = await _has(loop, place)
    handle, call = opened["engine_call_id"], opened["_carrier_call_id"]
    await report(loop, handle, cut_off=True)
    live = {**_comes_in(place, call), "CallStatus": "in-progress"}
    given = _document(await hooks.post(_asks("plivo/stream-over"), data=live))
    again = (await _reopened(loop, given, call)).json()
    assert again["hand_over"] is not None, "a broken line is not a try"
    moved = await loop.post(f"{SESSIONS_PATH}/{handle}/hand-over")
    assert moved.json()["status"] == "connecting"
    await report(loop, handle, part=1, end_reason="handed_over", cut_off=True)
    busy = {"DialALegUUID": call, "DialStatus": "busy", "transfer": "1"}
    claim = came_back_claim(handle, carrier_call_id=call)
    back = await loop.post(
        f"{SESSIONS_PATH}/open", json={**_signed(claim, call), "announces": True}
    )
    assert back.json()["part"] == 2 and back.json()["came_back"]["note"] == HANDOFF_CAME_BACK_SAY
    assert len(back.json()["came_back"]["turns"]) == 4, "each part's words once"
    assert await callback(handle, busy, kind="person") == "person:earlier"
    await report(loop, handle, part=2, end_reason="agent_finished")
    snapshot = await PipecatEngine().get_execution(handle)
    assert len(snapshot.transcript) == 6 and await ingests(handle) == 1
    assert snapshot.handoff is not None and snapshot.handoff.outcome == "unreached"


async def test_one_business_never_has_every_place_and_its_callers_come_before_its_campaigns(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "pipecat_max_concurrent_calls", 10)
    monkeypatch.setattr(get_settings(), "own_loop_places_per_business_pct", 40)
    # Four places, of which two are kept for callers.
    await dial(place)
    await dial(place)
    with pytest.raises(ProblemError) as busy:
        await dial(place)
    assert busy.value.code == "carrier_lines_busy" and len(carrier.dials) == 2
    first, second = [await rings(loop, place.e164, caller=f"+9198765002{n:02d}") for n in (1, 2)]
    assert first["direction"] == second["direction"] == "inbound"
    call = f"in-{uuid.uuid4()}"
    with alert_scope() as raised:
        over = await rings(loop, place.e164, call=call, caller="+919876500203")
    assert over["reason"] == "business_full" and raised == []
    # Asked again, the calls it has go on.
    assert (await open_placed(loop, carrier.dials[0]["ref"]))["direction"] == "outbound"
    elsewhere = await make_place()
    assert (await rings(loop, elsewhere.e164))["direction"] == "inbound"

    ended = {
        **_comes_in(place, call, "+919876500203"),
        "CallStatus": "completed",
        "AnswerTime": "x",
    }
    await callback(None, {**ended, "Duration": "3"})
    async with tenant_session(place.tenant) as session:
        missed = await session.execute(
            text("SELECT status, cause, duration_s FROM voice_calls WHERE carrier_call_id = :c"),
            {"c": call},
        )
        assert tuple(missed.one()) == ("failed", "business_full", None)
    # One that ends gives its place back.
    await report(loop, first["engine_call_id"])
    assert (await rings(loop, place.e164))["direction"] == "inbound"


async def test_a_plan_that_allows_fewer_calls_at_once_counts_for_callers_too(
    place: Place, loop: httpx.AsyncClient
) -> None:
    await _tenant_sql(
        place,
        "INSERT INTO plans (id, tenant_id, overage_rate, concurrency_ceiling) "
        "VALUES (:id, :t, 6, 1)",
        id=uuid7(),
    )
    assert (await rings(loop, place.e164))["direction"] == "inbound"
    assert (await rings(loop, place.e164))["reason"] == "business_full"


# --- the report -----------------------------------------------------------------------------


async def test_the_report_settles_the_call_once_and_hands_it_to_the_pipeline(
    place: Place, loop: httpx.AsyncClient
) -> None:
    handle = await dial(place)
    await open_placed(loop, handle)
    with alert_scope() as raised:
        assert (await report(loop, handle)).status_code == 200
        assert (await report(loop, handle, turns=[])).status_code == 200
    assert raised == []
    assert await ingests(handle) == 1
    call = await PipecatEngine().get_execution(handle)
    assert call.terminal and call.billable_ready and call.status == "completed"
    assert call.duration_s == 42 and [t.speaker for t in call.transcript] == ["agent", "caller"]
    assert call.from_e164 == place.e164 and call.to_e164 == CALLER
    assert call.tts_characters == 80 and call.llm_usage and call.llm_usage.input_tokens == 900
    assert call.quality is not None and call.quality.interruptions == 1
    # The archived copy reads back as the same call once the row is gone.
    assert call.raw_document is not None
    archived = PipecatEngine().snapshot_from_delivery(json.loads(call.raw_document))
    assert archived.model_dump(exclude={"raw_document"}) == call.model_dump(
        exclude={"raw_document"}
    )


async def test_a_call_keeps_the_voice_it_opened_on_when_the_agent_is_moved_to_another(
    place: Place, loop: httpx.AsyncClient
) -> None:
    """What it is charged as (`billing/engine_minutes`): the agent can be given a backup voice
    while the call is talking, or before its report is in."""
    handle = await dial(place)
    await open_placed(loop, handle)
    await PipecatEngine().update_agent(
        place.ref,
        config(place.tenant, place.agent, engine_voice_id=None, engine_byok_voice_id="some-voice"),
    )
    assert (await report(loop, handle)).status_code < 300
    billed = (await PipecatEngine().get_execution(handle)).billing
    assert billed is not None
    assert (billed.keys, billed.voice_plan) == ("llm", "studio")


async def test_a_call_run_on_other_instructions_and_a_lost_recording_are_alarmed(
    place: Place, loop: httpx.AsyncClient
) -> None:
    handle = await dial(place)
    await open_placed(loop, handle)
    with alert_scope() as raised:
        await report(
            loop, handle, prompt_sha256="0" * 64, recorded=False, failed_provider="speaking"
        )
    assert sorted(raised) == [
        "voice_prompt_mismatch",
        "voice_provider_failed",
        "voice_recording_lost",
    ]
    assert (await records.read_call(handle)).settled_at is not None
    assert (await PipecatEngine().get_execution(handle)).problem == "voice_failed"


async def test_a_provider_failure_names_why_in_its_alarm(
    place: Place, loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A key gone wrong and an account run dry are two episodes with two fixes; a class a
    newer Pipecat adds is `unknown`, so the episode stays a value of ours."""
    raised: list[dict[str, Any]] = []
    monkeypatch.setattr(
        service, "alert", lambda stage, code, **kw: raised.append({"code": code, **kw})
    )
    for category, named in (("quota", "quota"), ("brand_new_class", "unknown")):
        handle = await dial(place)
        await open_placed(loop, handle)
        await report(loop, handle, failed_provider="thinking", failure_category=category)
        failed = [r for r in raised if r["code"] == "voice_provider_failed"][-1]
        assert failed["episode"] == f"voice_provider:thinking:{named}"
        assert f"({named})" in failed["detail"]
    assert "add credit" in raised[0]["detail"]


async def test_a_mailbox_that_answered_is_voicemail_however_the_call_ended(
    place: Place, loop: httpx.AsyncClient
) -> None:
    handle = await dial(place)
    await open_placed(loop, handle)
    await report(loop, handle, end_reason="provider_failed", answered_by="machine")
    assert (await records.read_call(handle)).status == "voicemail"
    person = await dial(place)
    await open_placed(loop, person)
    await report(loop, person, answered_by="person")
    assert (await records.read_call(person)).status == "completed"


async def test_a_mailbox_that_hung_up_first_is_voicemail_too(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier
) -> None:
    """The loop cannot tell a mailbox that hung up from a line that broke, so the call settles on
    the phone company's word; and a loop lost on a mailbox leaves only what it had said so far."""
    handle = await dial(place)
    call = (await records.read_call(handle)).carrier_call_id or ""
    body = {**_signed(placed_claim(handle, carrier_call_id=call), call), "announces": True}
    assert (await loop.post(f"{SESSIONS_PATH}/open", json=body)).status_code == 200
    await report(loop, handle, cut_off=True, answered_by="machine")
    assert await ingests(handle) == 0
    await callback(handle, {"CallUUID": call, **_ENDED})
    assert (await records.read_call(handle)).status == "voicemail"

    lost = await dial(place)
    await open_placed(loop, lost)
    await _so_far(loop, lost, answered_by="machine")
    await set_call(
        lost,
        "carrier_over_at = now() - make_interval(mins => 16), "
        "created_at = now() - make_interval(mins => 25)",
    )
    await voice_calls.sweep_voice_calls({})
    row = await records.read_call(lost)
    assert (row.status, row.cause) == ("voicemail", "report_lost")


async def test_counts_the_providers_disagree_with_are_alarmed_past_the_tolerance(
    place: Place, loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`a_report` counts 900 input tokens and 80 voice characters."""
    raised: list[dict[str, Any]] = []
    monkeypatch.setattr(
        service, "alert", lambda stage, code, **kw: raised.append({"code": code, **kw})
    )
    monkeypatch.setattr(get_settings(), "provider_count_tolerance_pct", 10)
    handle = await dial(place)
    await open_placed(loop, handle)
    # Input tokens 5% apart, voice characters 20% apart; output tokens not counted by them.
    theirs = CallSpend(input_tokens=947, spoken_characters=100, heard_seconds=20)
    await report(loop, handle, service_spend=theirs)
    gaps = [r for r in raised if r["code"] == "voice_count_variance"]
    assert [r["episode"] for r in gaps] == ["voice_count:spoken_characters"]
    assert "80 characters sent to the voice" in gaps[0]["detail"]
    assert "20.0% apart" in gaps[0]["detail"]
    agreed = await dial(place)
    await open_placed(loop, agreed)
    await report(loop, agreed, service_spend=CallSpend(input_tokens=900, spoken_characters=80))
    assert len([r for r in raised if r["code"] == "voice_count_variance"]) == 1


async def test_what_the_loop_asked_directly_is_left_out_of_the_check_and_still_costed(
    place: Place, loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Of `a_report`'s 900 input tokens and 80 characters, a mailbox check and two turn checks
    took 540 tokens and a last line over HTTP 20 characters, none of which Pipecat saw."""
    raised: list[dict[str, Any]] = []
    monkeypatch.setattr(
        service, "alert", lambda stage, code, **kw: raised.append({"code": code, **kw})
    )
    monkeypatch.setattr(get_settings(), "provider_count_tolerance_pct", 10)
    side = CallSpend(input_tokens=540, output_tokens=24, spoken_characters=20)
    theirs = CallSpend(input_tokens=360, output_tokens=16, spoken_characters=60, heard_seconds=20)
    handle = await dial(place)
    await open_placed(loop, handle)
    assert (await report(loop, handle, service_spend=theirs, side_spend=side)).status_code == 200
    assert [r for r in raised if r["code"] == "voice_count_variance"] == []
    call = await PipecatEngine().get_execution(handle)
    assert call.llm_usage is not None and call.llm_usage.input_tokens == 900
    assert call.llm_usage.output_tokens == 40 and call.tts_characters == 80

    # A real gap still rings: ours through the services is half of theirs.
    short = await dial(place)
    await open_placed(loop, short)
    halved = theirs.model_copy(update={"input_tokens": 720})
    await report(loop, short, service_spend=halved, side_spend=side)
    gaps = [r for r in raised if r["code"] == "voice_count_variance"]
    assert [r["episode"] for r in gaps] == ["voice_count:input_tokens"]
    assert "counted 360 model input tokens through the providers' services" in gaps[0]["detail"]


async def test_a_report_from_a_loop_without_the_side_count_is_still_taken(
    place: Place, loop: httpx.AsyncClient
) -> None:
    handle = await dial(place)
    await open_placed(loop, handle)
    body = a_report(await records.read_call(handle)).model_dump(mode="json")
    body.pop("side_spend")
    assert (await loop.post(f"{SESSIONS_PATH}/{handle}/end", json=body)).status_code == 200
    call = await PipecatEngine().get_execution(handle)
    assert call.terminal and call.llm_usage and call.llm_usage.input_tokens == 900


async def test_a_report_about_another_call_changes_nothing(
    place: Place, loop: httpx.AsyncClient
) -> None:
    handle, other = await dial(place), await dial(place)
    await open_placed(loop, handle)
    body = a_report(await records.read_call(other)).model_dump(mode="json")
    answer = await loop.post(f"{SESSIONS_PATH}/{handle}/end", json=body)
    assert answer.status_code == 409
    unknown = records.call_ref(place.tenant, uuid7())
    body["engine_call_id"] = unknown
    assert (await loop.post(f"{SESSIONS_PATH}/{unknown}/end", json=body)).status_code >= 400
    assert (await records.read_call(handle)).reported_at is None


# --- what the phone company says ------------------------------------------------------------


async def test_a_call_nobody_answered_settles_from_the_phone_company_once(place: Place) -> None:
    handle = await dial(place)
    said = {
        "CallUUID": (await records.read_call(handle)).carrier_call_id,
        "CallStatus": "no-answer",
        "Direction": "outbound",
        "HangupCauseName": "No Answer",
    }
    assert await callback(handle, said) == "closed"
    assert await callback(handle, said) == "already_settled"
    row = await records.read_call(handle)
    assert row.status == "no_answer" and row.settled_at is not None
    assert await ingests(handle) == 1


async def test_a_call_picked_up_that_never_reached_our_loop_is_an_outage(place: Place) -> None:
    handle = await dial(place)
    with alert_scope() as raised:
        await callback(
            handle,
            {
                "CallUUID": (await records.read_call(handle)).carrier_call_id,
                "CallStatus": "completed",
                "Duration": "6",
                "AnswerTime": "2026-12-02 10:00:00",
            },
        )
    assert raised == ["voice_loop_did_not_answer"]
    row = await records.read_call(handle)
    assert (row.status, row.cause) == ("failed", "loop_unreachable")
    # The client was served nothing; the phone company billed us the line all the same.
    said = await PipecatEngine().get_execution(handle)
    assert said.duration_s is None and said.billing is not None
    assert (said.billing.carrier_only, said.billing.billed_seconds) == (True, 6)


async def test_a_caller_our_loop_never_saw_is_still_on_the_clients_list(place: Place) -> None:
    said = {
        "CallUUID": f"in-{uuid.uuid4()}",
        "CallStatus": "completed",
        "Direction": "inbound",
        "From": CALLER[1:],
        "To": place.e164[1:],
        "Duration": "4",
        "AnswerTime": "2026-12-02 10:00:00",
    }
    with alert_scope() as raised:
        assert await callback(None, said) == "closed"
        assert await callback(None, said) == "already_settled"
    assert raised == ["voice_loop_did_not_answer"]
    found = await records.find_call(str(said["CallUUID"]))
    assert found is not None
    async with tenant_session(place.tenant) as session:
        who = await session.execute(
            text("SELECT from_e164 FROM calls WHERE id = :id"), {"id": found[1]}
        )
        assert who.scalar_one() == CALLER
    assert await ingests(records.call_ref(*found)) == 1


@pytest.mark.parametrize(
    ("statement", "cause"),
    [
        ("UPDATE agents SET status = 'paused' WHERE id = :a", "agent_off"),
        ("UPDATE agents SET direction = 'outbound' WHERE id = :a", "no_agent"),
        (
            "UPDATE agents SET inbound_silence_reason = :silence, "
            "inbound_silenced_at = now() WHERE id = :a",
            "agent_unsafe",
        ),
    ],
)
async def test_a_caller_we_refused_is_recorded_as_refused_and_wakes_nobody(
    place: Place, loop: httpx.AsyncClient, statement: str, cause: str
) -> None:
    values = {"silence": INBOUND_SILENCE_TRUTHFUL_ANSWER} if ":silence" in statement else {}
    await _tenant_sql(place, statement, **values)
    refused = await rings(loop, place.e164)
    with alert_scope() as raised:
        assert await callback(None, _rang(place, refused["_carrier_call_id"])) == "closed"
    assert raised == []
    found = await records.find_call(refused["_carrier_call_id"])
    assert found is not None
    row = await records.read_call(records.call_ref(*found))
    assert (row.status, row.cause) == ("failed", cause)


async def test_a_caller_refused_after_the_call_was_recorded_is_the_refusal_too(
    place: Place, loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as keyless:
        keyless.setattr(get_settings(), "gemini_api_key", "")
        refused = await rings(loop, place.e164)
    assert refused["reason"] == "not_set_up"
    with alert_scope() as raised:
        await callback(None, _rang(place, refused["_carrier_call_id"]))
    assert raised == []
    found = await records.find_call(refused["_carrier_call_id"])
    assert found is not None
    assert (await records.read_call(records.call_ref(*found))).cause == "not_set_up"


async def test_nothing_is_recorded_of_a_caller_to_an_account_being_erased(place: Place) -> None:
    await _tenant_sql(
        place,
        "INSERT INTO tenant_erasure_requests (id, tenant_id, reason, requested_at, created_at) "
        "VALUES (gen_random_uuid(), :t, 'engagement ended', now(), now())",
    )
    call = f"in-{uuid.uuid4()}"
    assert await callback(None, _rang(place, call)) == "unknown"
    assert await records.find_call(call) is None


def _rang(place: Place, call: str) -> dict[str, Any]:
    return {
        "CallUUID": call,
        "CallStatus": "completed",
        "Direction": "inbound",
        "From": CALLER[1:],
        "To": place.e164[1:],
        "Duration": "4",
        "AnswerTime": "2026-12-02 10:00:00",
    }


async def test_a_call_to_a_number_nobody_holds_is_nobodys(place: Place) -> None:
    said = {
        "CallUUID": f"in-{uuid.uuid4()}",
        "CallStatus": "completed",
        "Direction": "inbound",
        "From": CALLER,
        "To": "+918099999999",
    }
    assert await callback(None, said) == "unknown"


async def test_an_answered_call_whose_report_never_came_keeps_its_minutes_and_its_recording(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier, s3: FakeS3
) -> None:
    handle = await dial(place)
    await open_placed(loop, handle)
    s3.objects[recording_key(*records.parse_call_ref(handle))] = b"RIFF"
    call = (await records.read_call(handle)).carrier_call_id or ""
    over = {"CallUUID": call, "CallStatus": "completed", "Duration": "75"}
    assert await callback(handle, over) == "awaiting_report"
    await voice_calls.sweep_voice_calls({})
    assert (await records.read_call(handle)).settled_at is None
    carrier.said[call] = CarrierEvent(
        carrier="plivo",
        carrier_call_id=call,
        status="completed",
        terminal=True,
        duration_s=75,
        ended_at=datetime.now(UTC),
    )
    await set_call(
        handle,
        "carrier_over_at = now() - make_interval(mins => 16), "
        "created_at = now() - make_interval(mins => 25)",
    )
    with alert_scope() as raised:
        await voice_calls.sweep_voice_calls({})
    assert "voice_report_lost" in raised
    row = await records.read_call(handle)
    assert (row.status, row.cause, row.duration_s) == ("completed", "report_lost", 75)
    # The loop put the audio away before it died, and nothing had said so.
    assert row.recorded and (await PipecatEngine().get_execution(handle)).recording_url
    assert await ingests(handle) == 1
    # A report that comes after all still brings the words.
    await report(loop, handle, recorded=False)
    late = await PipecatEngine().get_execution(handle)
    assert late.transcript and late.recording_url and late.duration_s == 75
    assert await ingests(handle) == 2


async def test_a_call_whose_ending_was_never_heard_still_waits_for_its_report(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier
) -> None:
    handle = await dial(place)
    await open_placed(loop, handle)
    row = await records.read_call(handle)
    call = row.carrier_call_id or ""
    carrier.said[call] = CarrierEvent(
        carrier="plivo",
        carrier_call_id=call,
        status="completed",
        terminal=True,
        duration_s=row.time_limit_s,
        ended_at=datetime.now(UTC),
    )
    # It ran to its limit, and the phone company's callback saying so was lost.
    await set_call(
        handle,
        "opened_at = now() - make_interval(secs => time_limit_s + 360), "
        "created_at = now() - make_interval(secs => time_limit_s + 400)",
    )
    with alert_scope() as raised:
        await voice_calls.sweep_voice_calls({})
    assert "voice_report_lost" not in raised
    held = await records.read_call(handle)
    assert held.settled_at is None and held.carrier_over_at is not None
    await report(loop, handle)
    settled = await records.read_call(handle)
    assert settled.settled_at is not None and settled.cause != "report_lost"
    assert await ingests(handle) == 1


async def test_a_dial_nothing_was_heard_of_is_asked_about_then_given_up(
    place: Place, carrier: FakeCarrier
) -> None:
    handle = await dial(place)
    await set_call(handle, "created_at = now() - make_interval(mins => 6)")
    await voice_calls.sweep_voice_calls({})
    assert (await records.read_call(handle)).settled_at is None
    await set_call(handle, "created_at = now() - make_interval(mins => 20)")
    await voice_calls.sweep_voice_calls({})
    row = await records.read_call(handle)
    assert (row.status, row.cause) == ("failed", "never_heard_of")


async def test_one_unreachable_phone_company_does_not_stop_the_sweep(
    place: Place, carrier: FakeCarrier, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken, fine = await dial(place), await dial(place)
    for handle in (broken, fine):
        await set_call(handle, "created_at = now() - make_interval(mins => 20)")
    failing = (await records.read_call(broken)).carrier_call_id

    async def call(carrier_call_id: str) -> None:
        if carrier_call_id == failing:
            raise httpx.ConnectError("down")

    monkeypatch.setattr(carrier, "call", call)
    with alert_scope() as raised:
        await voice_calls.sweep_voice_calls({})
    assert raised == ["voice_calls_not_settled"]
    assert (await records.read_call(broken)).settled_at is None
    assert (await records.read_call(fine)).settled_at is not None


# --- putting a caller through ---------------------------------------------------------------


async def _somebody_on_duty(place: Place) -> None:
    async with tenant_session(place.tenant) as session:
        await session.execute(
            text(INSERT_HANDOFF_MEMBER_SQL),
            {
                "id": uuid7(),
                "tid": place.tenant,
                "aid": place.agent,
                "label": "Ravi",
                "phone": STAFF,
                "pos": 0,
            },
        )
        day = {"opens": "00:00", "closes": "23:59"}
        hours = dict.fromkeys(("mon", "tue", "wed", "thu", "fri", "sat", "sun"), day)
        await session.execute(
            text(SET_BUSINESS_HOURS_SQL), {"tid": place.tenant, "hours": json.dumps(hours)}
        )
        await session.execute(
            text(
                "UPDATE agents SET handoff_enabled = true, handoff_trigger = 'asks for a person' "
                "WHERE id = :id"
            ),
            {"id": place.agent},
        )


@pytest.mark.parametrize("last", ["caller", "person", "report"])
async def test_a_caller_is_put_through_and_the_call_settles_when_the_person_hangs_up(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier, last: str
) -> None:
    """Whichever of the three accounts arrives last settles it, once, at the caller's whole leg."""
    await _somebody_on_duty(place)
    opened = await rings(loop, place.e164)
    handle, call = opened["engine_call_id"], opened["_carrier_call_id"]
    assert opened["hand_over"]["trigger"]
    first = await loop.post(f"{SESSIONS_PATH}/{handle}/hand-over")
    again = await loop.post(f"{SESSIONS_PATH}/{handle}/hand-over")
    assert (first.status_code, again.status_code) == (200, 200)
    assert carrier.handed_over == [{"id": call, "ref": handle, "to": STAFF, "from": place.e164}]
    if last != "report":
        await report(loop, handle, end_reason="handed_over")
        assert (await records.read_call(handle)).settled_at is None
    person = {"DialALegUUID": call, "DialAction": "hangup", "DialBLegDuration": "90"}
    over = {"CallUUID": call, "CallStatus": "completed", "Duration": "140", "AnswerTime": "x"}
    await callback(handle, {"DialALegUUID": call, "DialAction": "answer"}, kind="person")
    if last == "caller":
        await callback(handle, person, kind="person")
        assert await callback(handle, over) == "closed_after_hand_over"
    else:
        waiting = "awaiting_report" if last == "report" else "awaiting_person"
        assert await callback(handle, over) == waiting
        assert await ingests(handle) == 0
        await callback(handle, person, kind="person")
    if last == "report":
        assert await ingests(handle) == 0
        await report(loop, handle, end_reason="handed_over")
    snapshot = await PipecatEngine().get_execution(handle)
    assert snapshot.duration_s == 140 and snapshot.billable_ready
    assert snapshot.handoff is not None
    leg = snapshot.handoff
    assert (leg.outcome, leg.duration_s, leg.engine_left_after_s) == ("connected", 90, 42)
    assert await ingests(handle) == 1


async def test_a_transfer_whose_report_never_came_still_lasts_as_long_as_the_caller_did(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier
) -> None:
    await _somebody_on_duty(place)
    opened = await rings(loop, place.e164)
    handle, call = opened["engine_call_id"], opened["_carrier_call_id"]
    await loop.post(f"{SESSIONS_PATH}/{handle}/hand-over")
    over = {"CallUUID": call, "CallStatus": "completed", "Duration": "140", "AnswerTime": "x"}
    await callback(handle, over)
    await set_call(
        handle,
        "carrier_over_at = now() - make_interval(mins => 16), "
        "created_at = now() - make_interval(mins => 25)",
    )
    await voice_calls.sweep_voice_calls({})
    row = await records.read_call(handle)
    assert (row.cause, row.duration_s) == ("report_lost", 140)
    # The report arriving after all brings the words and moves no length.
    await report(loop, handle, end_reason="handed_over")
    snapshot = await PipecatEngine().get_execution(handle)
    assert snapshot.duration_s == 140 and snapshot.transcript


async def test_an_agent_that_can_hand_over_is_given_room_to(
    place: Place, carrier: FakeCarrier, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The phone company's limit covers the person's conversation, not only the agent's."""
    monkeypatch.setattr(get_settings(), "hand_over_max_minutes", 60)
    await dial(place, max_call_seconds=120)
    await _somebody_on_duty(place)
    await dial(place, max_call_seconds=120)
    assert [d["time_limit_s"] for d in carrier.dials] == [180, 180 + 3600]


async def test_a_call_whose_loop_hung_is_hung_up_and_a_transferred_one_is_not(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier
) -> None:
    await _somebody_on_duty(place)
    hung, talking = await rings(loop, place.e164), await rings(loop, place.e164)
    await loop.post(f"{SESSIONS_PATH}/{talking['engine_call_id']}/hand-over")
    for opened in (hung, talking):
        call = opened["_carrier_call_id"]
        carrier.said[call] = CarrierEvent(
            carrier="plivo", carrier_call_id=call, status="in_progress", terminal=False
        )
        await set_call(
            opened["engine_call_id"],
            "opened_at = now() - make_interval(hours => 3), "
            "handed_over_at = handed_over_at - make_interval(hours => 2)",
        )
    await voice_calls.sweep_voice_calls({})
    assert carrier.hung_up == [hung["_carrier_call_id"]]


async def test_a_hand_over_nobody_can_take_says_so(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier
) -> None:
    opened = await rings(loop, place.e164)
    assert opened["hand_over"] is None
    answer = await loop.post(f"{SESSIONS_PATH}/{opened['engine_call_id']}/hand-over")
    assert (answer.status_code, answer.json()["say"]) == (409, HANDOFF_DEGRADED_SAY)

    await _somebody_on_duty(place)
    second = await rings(loop, place.e164)
    carrier.refuse = EngineRejectedError(status=400)
    refused = await loop.post(f"{SESSIONS_PATH}/{second['engine_call_id']}/hand-over")
    assert refused.status_code == 409
    row = await records.read_call(second["engine_call_id"])
    assert row.handed_over_at is None
    async with tenant_session(place.tenant) as session:
        assert (
            await session.execute(text("SELECT count(*) FROM handoff_attempts"))
        ).scalar_one() == 0


@pytest.mark.parametrize("moved", [True, False])
async def test_a_transfer_the_phone_company_did_not_answer_for_is_asked_about(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier, moved: bool
) -> None:
    await _somebody_on_duty(place)
    opened = await rings(loop, place.e164)
    carrier.refuse = EngineRejectedError(status=502)
    carrier.off_stream = moved
    answer = await loop.post(f"{SESSIONS_PATH}/{opened['engine_call_id']}/hand-over")
    row = await records.read_call(opened["engine_call_id"])
    assert (answer.status_code == 200) is moved is (row.handed_over_at is not None)


async def test_a_hand_over_asked_again_while_the_first_is_with_the_phone_company_waits_for_it(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The loop asks again when its first asking times out. A first that the phone company then
    refuses must not leave the second told "connecting": the caller would sit in silence until
    the loop gives up on the transfer and hangs up on them."""
    await _somebody_on_duty(place)
    opened = await rings(loop, place.e164)
    handle = opened["engine_call_id"]
    asked = asyncio.Event()
    answer = asyncio.Event()

    async def slow_then_refused(*args: Any, **kwargs: Any) -> None:
        asked.set()
        await answer.wait()
        raise EngineRejectedError(status=503)

    monkeypatch.setattr(carrier, "hand_over", slow_then_refused)
    first = asyncio.create_task(loop.post(f"{SESSIONS_PATH}/{handle}/hand-over"))
    await asyncio.wait_for(asked.wait(), 10)
    second = asyncio.create_task(loop.post(f"{SESSIONS_PATH}/{handle}/hand-over"))
    await asyncio.sleep(0.3)
    answer.set()
    answers = await asyncio.gather(first, second)
    assert [a.status_code for a in answers] == [409, 409]
    assert (await records.read_call(handle)).handed_over_at is None


async def test_a_caller_who_hangs_up_on_a_hand_over_that_is_then_refused_is_settled_at_once(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The phone company refuses to move a caller who has gone. The report and its own word that
    the call is over came first, and both waited for a person who was never rung."""
    await _somebody_on_duty(place)
    opened = await rings(loop, place.e164)
    handle, call = opened["engine_call_id"], opened["_carrier_call_id"]

    async def gone(*args: Any, **kwargs: Any) -> None:
        await report(loop, handle)
        over = {"CallUUID": call, "CallStatus": "completed", "Duration": "42", "AnswerTime": "x"}
        assert await callback(handle, over) == "awaiting_person"
        raise EngineRejectedError(status=404)

    monkeypatch.setattr(carrier, "hand_over", gone)
    assert (await loop.post(f"{SESSIONS_PATH}/{handle}/hand-over")).status_code == 409
    row = await records.read_call(handle)
    assert row.settled_at is not None and row.handed_over_at is None
    assert await ingests(handle) == 1


async def test_a_slow_answer_about_the_numbers_account_does_not_use_up_the_callers_wait(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def never(*args: Any, **kwargs: Any) -> Any:
        await asyncio.sleep(60)

    monkeypatch.setattr(service, "line_of_number", never)
    monkeypatch.setattr(service, "LINE_LOOK_S", 0.1)
    await _somebody_on_duty(place)
    opened = await rings(loop, place.e164)
    asked = loop.post(f"{SESSIONS_PATH}/{opened['engine_call_id']}/hand-over")
    assert (await asyncio.wait_for(asked, 5)).status_code == 200
    assert len(carrier.handed_over) == 1


async def test_nothing_about_the_call_waits_on_the_phone_company_answering_a_hand_over(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The caller is moved as soon as the phone company acts, so the loop's report and the
    carrier's callbacks can come before its answer to our request. They are not held up by it,
    and they see the hand-over."""
    await _somebody_on_duty(place)
    opened = await rings(loop, place.e164)
    handle, call = opened["engine_call_id"], opened["_carrier_call_id"]
    asked = asyncio.Event()
    answer = asyncio.Event()

    async def moved_then_slow(*args: Any, **kwargs: Any) -> None:
        asked.set()
        await answer.wait()

    monkeypatch.setattr(carrier, "hand_over", moved_then_slow)
    first = asyncio.create_task(loop.post(f"{SESSIONS_PATH}/{handle}/hand-over"))
    await asyncio.wait_for(asked.wait(), 10)
    reported = await asyncio.wait_for(report(loop, handle, end_reason="handed_over"), 5)
    assert reported.status_code == 200
    over = {"CallUUID": call, "CallStatus": "completed", "Duration": "140", "AnswerTime": "x"}
    assert await asyncio.wait_for(callback(handle, over), 5) == "awaiting_person"
    answer.set()
    assert (await first).status_code == 200
    assert (await records.read_call(handle)).settled_at is None


async def test_a_hand_over_marker_that_never_clears_or_cannot_be_kept_holds_nobody_long(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A process that died while asking leaves its marker to expire, and a repeat answers from
    the row then. Without Redis the hand-over still goes ahead and a repeat answers from the
    row at once."""
    await _somebody_on_duty(place)
    opened = await rings(loop, place.e164)
    handle = opened["engine_call_id"]
    assert (await loop.post(f"{SESSIONS_PATH}/{handle}/hand-over")).status_code == 200
    row = await records.read_call(handle)
    monkeypatch.setattr(service, "_ASKING_S", 0.3)
    await get_redis().set(service._asking_key(row.id), "1", px=60_000)
    assert (await loop.post(f"{SESSIONS_PATH}/{handle}/hand-over")).status_code == 200
    await get_redis().delete(service._asking_key(row.id))

    async def down(*args: Any, **kwargs: Any) -> None:
        raise RedisError("down")

    class _Down:
        set = delete = exists = staticmethod(down)

    monkeypatch.setattr(service, "get_redis", _Down)
    second = await rings(loop, place.e164)
    again = f"{SESSIONS_PATH}/{second['engine_call_id']}/hand-over"
    assert [(await loop.post(again)).status_code for _ in range(2)] == [200, 200]


async def test_a_broken_agents_callers_ring_the_clients_own_phone_at_once(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier
) -> None:
    """The line-protection phone: asked of the phone company as the call opens, with nobody on
    the roster and no word from the model, and not followed by a call-back."""
    assert can_forward_line(PipecatEngine())
    await PipecatEngine().forward_line(
        place.ref,
        phone_e164=STAFF,
        line="Please hold.",
        opening_line="One moment.",
        system_prompt="Hand the caller over.",
    )
    opened = await rings(loop, place.e164)
    await asyncio.gather(*service._FORWARDING)
    handle, call = opened["engine_call_id"], opened["_carrier_call_id"]
    assert carrier.handed_over == [{"id": call, "ref": handle, "to": STAFF, "from": place.e164}]
    # The agent's own try, if the phone company has not moved the caller yet, rings nobody twice.
    assert opened["first_words"] == "One moment." and opened["hand_over"]["say_before"]
    assert (await loop.post(f"{SESSIONS_PATH}/{handle}/hand-over")).json()["status"] == "connecting"
    assert len(carrier.handed_over) == 1
    async with tenant_session(place.tenant) as session:
        tried = (await session.execute(text("SELECT count(*) FROM handoff_attempts"))).scalar_one()
    assert tried == 0
    await report(loop, handle, end_reason="handed_over")
    person = {"DialALegUUID": call, "DialAction": "hangup", "DialBLegDuration": "30"}
    await callback(handle, person, kind="person")
    over = {"CallUUID": call, "CallStatus": "completed", "Duration": "40", "AnswerTime": "x"}
    assert await callback(handle, over) == "closed_after_hand_over"
    # Publishing gives the line back.
    await PipecatEngine().update_agent(place.ref, config(place.tenant, place.agent))
    assert (await records.read_agent(place.ref)).forward is None


async def _nobody_picks_up(
    loop: httpx.AsyncClient, opened: dict[str, Any], *, first_report: bool = True
) -> dict[str, Any]:
    """The caller is put through, the person's phone is busy, and the caller's audio is back."""
    handle, call = opened["engine_call_id"], opened["_carrier_call_id"]
    moved = await loop.post(f"{SESSIONS_PATH}/{handle}/hand-over")
    assert moved.json()["status"] == "connecting"
    if first_report:
        await report(loop, handle, end_reason="handed_over")
    claim = came_back_claim(handle, carrier_call_id=call)
    answer = await loop.post(f"{SESSIONS_PATH}/open", json=_signed(claim, call))
    if answer.status_code == 200:
        busy = {"DialALegUUID": call, "DialStatus": "busy"}
        assert await callback(handle, busy, kind="person") == "person:earlier"
    return {**answer.json(), "_carrier_call_id": call, "_status": answer.status_code}


async def test_a_caller_nobody_picked_up_for_is_back_with_the_agent_on_the_same_call(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier
) -> None:
    await _somebody_on_duty(place)
    opened = await rings(loop, place.e164)
    handle = opened["engine_call_id"]
    back = await _nobody_picks_up(loop, opened)
    so_far = back["came_back"]
    assert (back["engine_call_id"], back["part"], back["first_words"]) == (handle, 1, "")
    assert [turn["text"] for turn in so_far["turns"]] == ["Namaskaram.", "Appointment kavali."]
    assert so_far["note"] == HANDOFF_CAME_BACK_SAY and so_far["recording_so_far"]
    # Once is all the console allows, so nobody is offered again and nobody is rung.
    assert back["hand_over"] is None
    again = await loop.post(f"{SESSIONS_PATH}/{handle}/hand-over")
    assert again.status_code == 409 and len(carrier.handed_over) == 1
    # An answer lost on the way is asked for again, and is the same one.
    claim = came_back_claim(handle, carrier_call_id=back["_carrier_call_id"])
    same = await loop.post(f"{SESSIONS_PATH}/open", json=_signed(claim, back["_carrier_call_id"]))
    assert (same.json()["part"], same.json()["came_back"]["turns"]) == (1, so_far["turns"])

    row = await records.read_call(handle)
    began = row.facts().began_ms
    ended = row.answered_at + timedelta(milliseconds=began, seconds=20)
    await report(
        loop,
        handle,
        part=1,
        answered_at=ended - timedelta(seconds=20),
        ended_at=ended,
        turns=[ReportedTurn(speaker="caller", text="Call me at five.", start_ms=3000)],
    )
    over = {"CallUUID": back["_carrier_call_id"], "CallStatus": "completed", "Duration": "140"}
    assert await callback(handle, over) == "already_settled"
    assert await ingests(handle) == 1
    snapshot = await PipecatEngine().get_execution(handle)
    assert [turn.text for turn in snapshot.transcript] == [
        "Namaskaram.",
        "Appointment kavali.",
        "Call me at five.",
    ]
    assert snapshot.transcript[-1].start_ms == began + 3000
    assert snapshot.duration_s == round((ended - row.answered_at).total_seconds())
    assert snapshot.llm_usage is not None and snapshot.llm_usage.input_tokens == 1800
    leg = snapshot.handoff
    assert leg is not None and (leg.outcome, leg.duration_s) == ("unreached", 0)
    assert leg.talked_after and leg.engine_left_after_s == 42 + 20


async def test_the_agent_is_told_what_was_said_though_the_first_report_is_late(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _somebody_on_duty(place)
    opened = await rings(loop, place.e164)
    handle = opened["engine_call_id"]
    monkeypatch.setattr(service, "PART_REPORT_WAIT_S", 600.0)
    with alert_scope() as raised:
        early = await _nobody_picks_up(loop, opened, first_report=False)
    assert (early["_status"], early["status"], raised) == (503, "not_yet", [])
    # Past the wait the caller is answered without it, and it is added when it comes.
    monkeypatch.setattr(service, "PART_REPORT_WAIT_S", -2.0)
    back = await _nobody_picks_up(loop, opened, first_report=False)
    assert back["part"] == 1 and back["came_back"]["turns"] == []
    last = [ReportedTurn(speaker="caller", text="Thank you.", start_ms=1000)]
    await report(loop, handle, part=1, turns=last)
    await report(loop, handle, part=0, end_reason="handed_over")
    await report(loop, handle, part=0, end_reason="handed_over")
    snapshot = await PipecatEngine().get_execution(handle)
    assert {turn.text for turn in snapshot.transcript} == {
        "Namaskaram.",
        "Appointment kavali.",
        "Thank you.",
    }
    # Settled once, read again once for the words that came late.
    assert await ingests(handle) == 2


async def test_the_words_before_a_transfer_are_kept_when_the_rest_is_lost(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier
) -> None:
    await _somebody_on_duty(place)
    opened = await rings(loop, place.e164)
    handle = opened["engine_call_id"]
    await _nobody_picks_up(loop, opened)
    over = {
        "CallUUID": opened["_carrier_call_id"],
        "CallStatus": "completed",
        "Duration": "140",
        "AnswerTime": "x",
    }
    assert await callback(handle, over) == "awaiting_report"
    await set_call(
        handle,
        "carrier_over_at = now() - make_interval(mins => 16), "
        "created_at = now() - make_interval(mins => 25)",
    )
    await voice_calls.sweep_voice_calls({})
    snapshot = await PipecatEngine().get_execution(handle)
    assert snapshot.duration_s == 140 and len(snapshot.transcript) == 2


async def test_the_agents_limit_is_counted_once_across_a_transfer(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier
) -> None:
    await _somebody_on_duty(place)
    for gone in (100, 100_000):
        opened = await rings(loop, place.e164)
        handle, call = opened["engine_call_id"], opened["_carrier_call_id"]
        await loop.post(f"{SESSIONS_PATH}/{handle}/hand-over")
        await report(loop, handle, end_reason="handed_over")
        await set_call(handle, "answered_at = now() - make_interval(secs => :s)", s=gone)
        claim = came_back_claim(handle, carrier_call_id=call)
        back = (await loop.post(f"{SESSIONS_PATH}/open", json=_signed(claim, call))).json()
        left = back["manners"]["max_call_seconds"]
        wanted = max(opened["manners"]["max_call_seconds"] - gone, service.CAME_BACK_AT_LEAST_S)
        assert wanted - 2 <= left <= wanted


async def test_a_second_try_is_the_clients_to_allow_and_is_its_own_transfer(
    place: Place, loop: httpx.AsyncClient, carrier: FakeCarrier, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "hand_over_tries", 2)
    await _somebody_on_duty(place)
    opened = await rings(loop, place.e164)
    handle, call = opened["engine_call_id"], opened["_carrier_call_id"]
    back = await _nobody_picks_up(loop, opened)
    assert back["hand_over"] is not None
    assert (await loop.post(f"{SESSIONS_PATH}/{handle}/hand-over")).status_code == 200
    late = {"DialALegUUID": call, "DialStatus": "busy", "transfer": "1"}
    assert await callback(handle, late, kind="person") == "person:earlier"
    await report(loop, handle, part=1, end_reason="handed_over")
    second = {"DialALegUUID": call, "transfer": "2"}
    await callback(handle, {**second, "DialAction": "answer"}, kind="person")
    talked = {**second, "DialAction": "hangup", "DialBLegDuration": "90"}
    await callback(handle, talked, kind="person")
    over = {"CallUUID": call, "CallStatus": "completed", "Duration": "240", "AnswerTime": "x"}
    assert await callback(handle, over) == "closed_after_hand_over"
    leg = (await PipecatEngine().get_execution(handle)).handoff
    assert leg is not None and (leg.outcome, leg.duration_s) == ("connected", 90)
    assert (await records.read_call(handle)).facts().parts[0].seconds == 42


async def test_a_caller_exotel_put_through_is_moved_when_our_loop_leaves(
    place: Place, loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its flow asks us who to ring once the stream has closed, and one address answers both of
    its Voicebot steps, so the caller who comes back is known by when."""
    for name, value in (
        ("carrier", "exotel"),
        ("exotel_flow_id", "4242"),
        ("exotel_flow_transfers", True),
        ("hand_over_tries", 3),
    ):
        monkeypatch.setattr(get_settings(), name, value)
    await _somebody_on_duty(place)
    call = uuid.uuid4().hex

    async def open_it() -> httpx.Response:
        claim = inbound_claim(call, from_number=CALLER, to_number=place.e164)
        return await loop.post(
            f"{SESSIONS_PATH}/open", json={**_signed(claim, call), "carrier": "exotel"}
        )

    opened = (await open_it()).json()
    handle = opened["engine_call_id"]
    moved = await loop.post(f"{SESSIONS_PATH}/{handle}/hand-over")
    assert (moved.status_code, moved.json()["close"]) == (200, True)
    await report(loop, handle, end_reason="handed_over")
    rang = {"CallSid": call, "DialCallStatus": "busy", "DialCallDuration": "9"}
    assert await callback(handle, rang, kind="person") == "person:busy"
    assert (await records.read_call(handle)).hand_over_s is None, "ringing is not talking"
    back = (await open_it()).json()
    assert (back["engine_call_id"], back["part"]) == (handle, 1)
    # The flow has one Connect step, whatever the console allows elsewhere.
    assert back["hand_over"] is None


async def test_exotel_offers_a_hand_over_only_once_its_flow_is_drawn_for_it(
    place: Place, loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "carrier", "exotel")
    engine = PipecatEngine()
    assert not engine.capabilities.in_call_handoff
    # Nor says a broken agent's callers will ring the client's phone.
    assert not can_forward_line(engine)
    with pytest.raises(ProblemError):
        await engine.create_agent(_filled(place.tenant, place.agent))
    monkeypatch.setattr(get_settings(), "exotel_flow_id", "4242")
    monkeypatch.setattr(get_settings(), "exotel_flow_transfers", True)
    assert engine.capabilities.in_call_handoff


# --- what the agent can do in a call --------------------------------------------------------


_SAVE = ActionDefinition(
    name="save_lead",
    description="Save what the caller asked for.",
    url="https://api.example.test/v1/worker/engine-actions/pipecat/x/save_lead",
    parameters=(ActionParam("summary", "What they want", True),),
    speak_before="One second.",
)


async def test_a_tool_reaches_the_call_only_once_it_is_on_and_carries_the_agents_secret(
    place: Place, loop: httpx.AsyncClient
) -> None:
    client = PipecatActions()
    made = await client.create(place.ref, _SAVE, secret=SECRET)
    assert not made.enabled and (await rings(loop, place.e164))["tools"] == []
    await client.update(place.ref, made.action_id, enabled=True)
    # A publish keeps what the agent can do.
    await PipecatEngine().update_agent(place.ref, config(place.tenant, place.agent))
    opened = await rings(loop, place.e164)
    (tool,) = opened["tools"]
    assert tool["url"] == _SAVE.url and tool["required"] == ["summary"]
    assert SECRET in tool["headers"].values()
    assert opened["engine_call_id"] in tool["headers"].values()
    live = await client.call(place.ref, opened["engine_call_id"])
    assert live is not None and live.phone == CALLER and live.agent_ref == place.ref
    assert await client.has_live_call(place.ref)
    await client.delete(place.ref, made.action_id)
    assert await client.list_actions(place.ref) == []


async def test_a_caller_who_shows_no_number_is_told_what_cannot_be_done_for_them(
    place: Place, loop: httpx.AsyncClient
) -> None:
    """The call is known, only not whose: an opt-out reaches a person, and the caller is asked for
    a number to call back. Answered "this call could not be found", neither happened."""
    opened = await rings(loop, place.e164, caller="anonymous")
    headers = {SECRET_HEADER: SECRET, CALL_ID_HEADER: opened["engine_call_id"]}

    async def asks(tool: str, **said: str) -> dict[str, Any]:
        address = f"/v1/worker/engine-actions/pipecat/{tool}"
        answer = await loop.post(address, params={"agent": place.ref}, json=said, headers=headers)
        return dict(answer.json())

    with alert_scope() as raised:
        assert (await asks("opt-out", reason="stop"))["status"] == "not_recorded"
    assert raised == ["in_call_optout_unattributable"]
    off = await asks("callback-cancel")
    assert (off["status"], "number" in off["say"]) == ("not_cancelled", True)
    assert (await asks("client/book_visit", day="Friday"))["status"] == "unavailable"
    await report(loop, opened["engine_call_id"])
    for tool in ("opt-out", "client/book_visit"):
        assert (await asks(tool, reason="stop"))["status"] == "caller_not_matched", "it is over"


async def test_tools_written_at_once_are_all_kept(place: Place) -> None:
    """A publish and the hourly repair converge one agent's tools together; neither may write
    over what the other just added."""
    client = PipecatActions()
    names = [f"save_lead_{n}" for n in range(4)]
    await asyncio.gather(
        *(client.create(place.ref, replace(_SAVE, name=name), secret=SECRET) for name in names)
    )
    held = {action.name for action in await client.list_actions(place.ref)}
    assert held == set(names)
    switched = await client.update(place.ref, names[-1], enabled=True)
    assert switched.enabled
    assert [a.enabled for a in await client.list_actions(place.ref)].count(True) == 1


async def test_a_tool_of_an_agent_or_name_we_do_not_hold_is_absent(place: Place) -> None:
    client = PipecatActions()
    with pytest.raises(EngineRejectedError) as unknown:
        await client.update(place.ref, "never_made", enabled=True)
    assert unknown.value.object_absent
    with pytest.raises(EngineRejectedError):
        await client.delete("pipecat:not-a-ref", "save_lead")
    await records.forget_agent(place.ref)
    with pytest.raises(EngineRejectedError):
        await client.create(place.ref, _SAVE, secret=SECRET)


async def test_an_agent_that_looks_things_up_can_be_put_on_the_loop(
    place: Place, loop: httpx.AsyncClient
) -> None:
    """`search_knowledge` is taken on the engine that has a knowledge tool of its own. Here it is
    ours, and every agent of a business with knowledge carries it."""
    client = PipecatActions()
    asked = replace(_SAVE, name=KNOWLEDGE_ACTION_NAME)
    made = await client.create(place.ref, asked, secret=SECRET)
    await client.update(place.ref, made.action_id, definition=asked, enabled=True)
    (tool,) = (await rings(loop, place.e164))["tools"]
    assert tool["name"] == KNOWLEDGE_ACTION_NAME


async def _teach(tenant: UUID, name: str, body: str) -> None:
    async with tenant_session(tenant) as session:
        made = await kb_service.submit_source(
            session, tenant_id=tenant, name=name, body=body, auto_approve=True
        )
    async with tenant_session(tenant) as session:
        await kb_service.publish_source(session, tenant_id=tenant, source_id=UUID(str(made["id"])))


async def test_one_business_never_hears_anothers_knowledge(
    place: Place, loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hard rule 1 on the production engine: the lookup a call on our loop makes answers from
    the business whose agent the per-agent secret names, never a neighbour's."""

    async def _no_republish(*_args: object, **_kwargs: object) -> int:
        # Republishing the agents themselves is the publish path's own test; these fixture
        # agents have no written script to be republished with.
        return 0

    monkeypatch.setattr(kb_service, "_refresh_agents", _no_republish)
    neighbour = await make_place()
    await _teach(neighbour.tenant, "Prices", "The zebrawood table costs 91000 rupees.")
    await _teach(place.tenant, "Prices", "The teak bench costs 42000 rupees.")
    opened = await rings(loop, place.e164)

    async def ask(question: str) -> dict[str, Any]:
        answer = await loop.post(
            "/v1/worker/engine-actions/pipecat/knowledge",
            params={"agent": place.ref},
            json={"question": question},
            headers={SECRET_HEADER: SECRET, CALL_ID_HEADER: opened["engine_call_id"]},
        )
        assert answer.status_code == 200, answer.text
        return dict(answer.json())

    own = await ask("teak bench cost")
    assert own["status"] == "found" and "42000 rupees" in own["facts"]
    theirs = await ask("zebrawood table cost")
    assert "zebrawood" not in str(theirs).lower() and "91000" not in str(theirs)


async def test_a_business_action_named_like_the_loops_own_is_not_sent_twice(
    place: Place, loop: httpx.AsyncClient
) -> None:
    client = PipecatActions()
    made = await client.create(place.ref, replace(_SAVE, name=END_CALL), secret=SECRET)
    await client.update(place.ref, made.action_id, enabled=True)
    (tool,) = (await rings(loop, place.e164))["tools"]
    assert tool["name"] not in LINE_TOOLS and tool["url"] == _SAVE.url


async def test_the_hearing_is_given_no_names_and_a_quiet_caller_is_asked_something(
    place: Place, loop: httpx.AsyncClient
) -> None:
    cfg = config(place.tenant, place.agent, business="Own Loop Stores", nudge_after_seconds=9)
    await PipecatEngine().update_agent(place.ref, cfg)
    opened = await rings(loop, place.e164)
    # A name given to it came back for words nobody could make out (D-948).
    assert opened["hearing"]["keyterms"] == []
    assert ["Own Loop Stores", "Own Loop Stores"] in opened["said_names"]
    assert opened["manners"]["nudge_phrase"] == nudge_line(cfg) != ""


def test_the_loop_waits_longer_than_we_take_to_give_an_honest_answer() -> None:
    """Given up sooner, it tells the caller a booking failed that was made, or takes a transfer
    for agreed that then fails and leaves them in silence."""
    from apps.api.actions.in_call import IN_CALL_BUDGET_S
    from apps.api.engine.vendor_http import REQUEST_TIMEOUT_S
    from apps.api.worker.engine_actions import LIVE_CALL_BUDGET_S

    loop = Path(__file__).resolve().parents[1] / "apps" / "voice-worker" / "voice_worker"
    waits = {
        name: float(seconds)
        for part in ("api_client.py", "manners.py", "tools.py")
        for name, seconds in re.findall(
            r"^(\w+_S): Final = ([\d.]+)$", (loop / part).read_text(encoding="utf-8"), re.M
        )
    }
    assert waits["TOOL_TIMEOUT_S"] > IN_CALL_BUDGET_S + LIVE_CALL_BUDGET_S
    assert waits["REPLY_WRITTEN_S"] + waits["TOOL_TIMEOUT_S"] < waits["_TOOL_LIMIT_S"]
    assert waits["HAND_OVER_TIMEOUT_S"] > REQUEST_TIMEOUT_S + service.MOVED_LOOK_S
    # A second asking is still waiting when the slowest first one is settled.
    longest = service.LINE_LOOK_S + REQUEST_TIMEOUT_S + service.MOVED_LOOK_S
    assert longest < service._ASKING_S < waits["HAND_OVER_TIMEOUT_S"] * 2
    # It asks twice, and a stream that closes meanwhile waits for both.
    assert waits["HAND_OVER_TIMEOUT_S"] * 2 < waits["PUT_THROUGH_ANSWER_S"] < waits["HAND_OVER_S"]


async def test_trying_a_tool_sends_one_real_request_with_the_agents_secret(place: Place) -> None:
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"ok": True})

    client = PipecatActions(httpx.AsyncClient(transport=httpx.MockTransport(answer)))
    made = await client.create(place.ref, _SAVE, secret=SECRET)
    result = await client.test(place.ref, made.action_id, {"summary": "two sofas"})
    assert result.ok and str(sent[0].url) == _SAVE.url
    assert SECRET in sent[0].headers.values()


# --- clearing and erasing -------------------------------------------------------------------


async def test_the_sealed_half_goes_after_three_days_and_the_row_after_thirty(
    place: Place, loop: httpx.AsyncClient
) -> None:
    kept, cleared, gone = await dial(place), await dial(place), await dial(place)
    for handle in (kept, cleared, gone):
        await open_placed(loop, handle)
        await report(loop, handle)
    await set_call(cleared, "settled_at = now() - make_interval(days => 4)")
    await set_call(gone, "settled_at = now() - make_interval(days => 31)")
    await voice_calls.prune_voice_calls({})
    assert (await records.read_call(kept)).report() is not None
    row = await records.read_call(cleared)
    assert row.report() is None and row.facts().person == "" and row.duration_s == 42
    with pytest.raises(EngineRejectedError) as absent:
        await records.read_call(gone)
    assert absent.value.object_absent


async def test_erasing_a_person_empties_their_calls_and_nobody_elses(
    place: Place, loop: httpx.AsyncClient
) -> None:
    theirs, others = await dial(place), await dial(place)
    _, call = records.parse_call_ref(theirs)
    await set_call(theirs, "status = 'no_answer', settled_at = now()")
    async with tenant_session(place.tenant) as session:
        await retention._erase_voice_calls(session, call_ids=[call])
    assert (await records.read_call(theirs)).dial_sealed is None
    assert (await records.read_call(others)).facts().person == CALLER


async def _open_erasures(place: Place) -> list[UUID]:
    async with tenant_session(place.tenant) as session:
        found = await session.execute(
            text("SELECT id FROM deletion_requests WHERE completed_at IS NULL")
        )
        return list(found.scalars())


async def _erased(place: Place, request: UUID | None = None) -> None:
    if request is None:
        async with tenant_session(place.tenant) as session:
            request = (await request_erasure(session, tenant_id=place.tenant, phone_e164=CALLER)).id
    await retention.execute_deletion_request(
        {}, {"tenant_id": str(place.tenant), "request_id": str(request)}
    )
    assert await _open_erasures(place) == []


async def test_a_person_erased_while_on_the_line_is_erased_again_once_the_call_is_filed(
    place: Place, loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Their number is nowhere but in the call's sealed facts by then, and without it the words
    that arrive after the certificate are nobody's to erase."""
    monkeypatch.setattr(pipeline, "get_engine", PipecatEngine)
    opened = await rings(loop, place.e164)
    handle = opened["engine_call_id"]
    _, call = records.parse_call_ref(handle)
    await _erased(place)
    live = (await records.read_call(handle)).facts()
    assert live.ours == place.e164, "the call can still be put through and hung up"

    await report(loop, handle, recorded=False)
    await _file(handle)
    (again,) = await _open_erasures(place)
    await _erased(place, again)
    row = await records.read_call(handle)
    assert row.dial_sealed is None and row.report_sealed is None
    async with tenant_session(place.tenant) as session:
        words = (
            await session.execute(
                text("SELECT DISTINCT text FROM transcript_turns WHERE call_id = :c"), {"c": call}
            )
        ).scalars()
        assert set(words) == {retention.REDACTED_MARK}


async def test_the_words_of_a_call_settled_without_its_report_and_then_erased_are_not_kept(
    place: Place, loop: httpx.AsyncClient
) -> None:
    opened = await rings(loop, place.e164)
    handle = opened["engine_call_id"]
    await set_call(
        handle,
        "carrier_over_at = now() - make_interval(mins => 16), "
        "created_at = now() - make_interval(mins => 25)",
    )
    await voice_calls.sweep_voice_calls({})
    await _erased(place)
    assert (await report(loop, handle)).status_code == 200
    late = (await records.read_call(handle)).report()
    assert late is not None and late.turns == []


# --- small things that would be expensive to get wrong --------------------------------------


async def test_listing_finds_the_calls_since_an_instant(place: Place) -> None:
    started = datetime.now(UTC) - timedelta(seconds=5)
    handle = await dial(place)
    listing = await PipecatEngine().list_executions(since=started)
    assert listing.complete and handle in {s.engine_call_id for s in listing.snapshots}


async def test_a_call_row_is_bound_to_its_own_sealed_facts(place: Place) -> None:
    mine = await records.read_call(await dial(place))
    other = await records.read_call(await dial(place))
    with pytest.raises(ProblemError):
        replace(mine, dial_sealed=other.dial_sealed).facts()


async def _lost_report_with_audio(
    place: Place, loop: httpx.AsyncClient, s3: FakeS3, monkeypatch: pytest.MonkeyPatch
) -> tuple[UUID, str]:
    """A call the loop recorded and never reported, through the pipeline that points at it."""
    handle = await dial(place)
    await open_placed(loop, handle)
    tenant, call = records.parse_call_ref(handle)
    key = recording_key(tenant, call)
    s3.objects[key] = b"RIFF"
    async with tenant_session(tenant) as session:
        await service.record_inbound_call(
            session,
            tenant_id=tenant,
            agent_id=place.agent,
            line_id=None,
            ref=place.ref,
            call_id=call,
            person=CALLER,
            ours=place.e164,
            carrier_call_id="x",
        )
    await set_call(
        handle,
        "carrier_over_at = now() - make_interval(mins => 16), "
        "created_at = now() - make_interval(mins => 25)",
    )
    await voice_calls.sweep_voice_calls({})

    monkeypatch.setattr(pipeline, "get_engine", PipecatEngine)
    snapshot = await PipecatEngine().get_execution(handle)
    # Our own store is never asked for over the network, whose guard refuses a private address.
    s3.objects.pop(key)
    with pytest.raises(StorageUnavailableError):
        await pipeline._copy_recordings(tenant, call, snapshot)
    s3.objects[key] = b"RIFF"
    assert (
        await pipeline._copy_recordings(tenant, call, snapshot)
        == "call:copied+transfer:none_offered"
    )
    return call, key


async def _file(handle: str, *, last_try: bool = False) -> None:
    """The call through ingest and the post-call pipeline, as the queue would run them.
    `last_try`: the run that stops waiting for words and files what there is."""
    queued: list[dict[str, Any]] = []

    async def kept(job: str, payload: dict[str, Any], **kwargs: Any) -> str:
        queued.append(payload)
        return "queued"

    real = pipeline.enqueue
    pipeline.enqueue = kept  # type: ignore[assignment]
    try:
        await pipeline.ingest_engine_event(
            {}, {"engine": "pipecat", "execution_id": handle, "source": "voice_call"}
        )
    finally:
        pipeline.enqueue = real  # type: ignore[assignment]
    assert queued, "a settled call is handed to the pipeline"
    ctx = {"job_try": WORKER_MAX_TRIES} if last_try else {}
    await pipeline.run_post_call_pipeline(ctx, queued[-1])


async def test_a_mailboxs_greeting_is_never_read_as_the_persons_answer(
    place: Place, loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pipeline, "get_engine", PipecatEngine)

    async def read(*args: Any, **kwargs: Any) -> Any:
        assert args[1] == "", "a greeting was sent to be read"
        return await extract_call(*args, **kwargs)

    extract_call = pipeline.extract_call
    monkeypatch.setattr(pipeline, "extract_call", read)
    handle = await dial(place)
    await open_placed(loop, handle)
    greeting = "This is Ramesh. I cannot take your call, please call back tomorrow at five."
    await report(
        loop,
        handle,
        end_reason="voicemail",
        answered_by="machine",
        recorded=False,
        turns=[ReportedTurn(speaker="caller", text=greeting, start_ms=0)],
    )
    await _file(handle)
    async with tenant_session(place.tenant) as session:
        row = (
            await session.execute(
                text(
                    "SELECT c.status, c.outcome_tag, c.callback_requested, c.summary_state, "
                    "l.status, l.name, l.data, (SELECT count(*) FROM transcript_turns t "
                    "WHERE t.call_id = c.id) FROM calls c JOIN leads l ON l.id = c.lead_id "
                    "WHERE c.engine_call_id = :e"
                ),
                {"e": handle},
            )
        ).one()
    assert tuple(row) == ("voicemail", "missed", False, "empty", "new", None, {}, 1)


async def test_a_report_after_the_sweep_closed_the_call_files_it_once(
    place: Place,
    loop: httpx.AsyncClient,
    s3: FakeS3,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The sweep files a call whose report is late at the carrier's length; the report then
    brings the words. The second filing must not charge again, add a lead or a recording, or
    keep the empty reading."""
    monkeypatch.setattr(pipeline, "get_engine", PipecatEngine)
    opened = await rings(loop, place.e164)
    handle, carrier_call = opened["engine_call_id"], opened["_carrier_call_id"]
    tenant, call = records.parse_call_ref(handle)
    s3.objects[recording_key(tenant, call)] = b"RIFF"
    over = {"CallUUID": carrier_call, "CallStatus": "completed", "Duration": "140"}
    assert await callback(handle, over) == "awaiting_report"
    await set_call(
        handle,
        "carrier_over_at = now() - make_interval(mins => 16), "
        "created_at = now() - make_interval(mins => 25)",
    )
    await voice_calls.sweep_voice_calls({})
    assert (await records.read_call(handle)).cause == "report_lost"
    await _file(handle, last_try=True)

    async def counts() -> tuple[int, int, int, Any]:
        async with tenant_session(tenant) as session:
            usage = (
                await session.execute(
                    text("SELECT count(*) FROM usage_events WHERE call_id = :c"), {"c": call}
                )
            ).scalar_one()
            leads = (
                await session.execute(
                    text("SELECT count(*) FROM leads WHERE tenant_id = :t"), {"t": tenant}
                )
            ).scalar_one()
            turns = (
                await session.execute(
                    text("SELECT count(*) FROM transcript_turns WHERE call_id = :c"), {"c": call}
                )
            ).scalar_one()
            recording = (
                await session.execute(
                    text("SELECT recording_url, duration_s FROM calls WHERE id = :c"),
                    {"c": call},
                )
            ).one()
        return int(usage), int(leads), int(turns), tuple(recording)

    usage, leads, turns, (recording, seconds) = await counts()
    assert usage >= 1 and leads == 1 and turns == 0 and recording and seconds == 140

    assert (await report(loop, handle)).status_code == 200
    await _file(handle)
    assert await counts() == (usage, 1, 2, (recording, 140))


async def test_audio_of_a_call_nobody_reported_is_played_kept_and_deleted_on_time(
    place: Place,
    loop: httpx.AsyncClient,
    s3: FakeS3,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    call, key = await _lost_report_with_audio(place, loop, s3, monkeypatch)
    await _tenant_sql(
        place,
        "UPDATE calls SET ended_at = now() - make_interval(days => 400), status = 'completed' "
        "WHERE id = :c AND recording_url = :k",
        c=call,
        k=key,
    )
    await _tenant_sql(
        place,
        "INSERT INTO retention_policies (id, tenant_id, data_category, ttl_days, action) "
        "VALUES (gen_random_uuid(), :t, 'recording', 90, 'delete') ON CONFLICT DO NOTHING",
    )
    await retention.sweep_tenant(place.tenant)
    assert key not in s3.objects


@pytest.mark.parametrize("pointed", [True, False])
async def test_erasing_a_person_reaches_the_audio_of_a_call_nobody_reported(
    place: Place,
    loop: httpx.AsyncClient,
    s3: FakeS3,
    monkeypatch: pytest.MonkeyPatch,
    pointed: bool,
) -> None:
    """Also when no pointer was ever written to it."""
    call, key = await _lost_report_with_audio(place, loop, s3, monkeypatch)
    await _tenant_sql(
        place,
        "UPDATE calls SET ended_at = now() - make_interval(days => 400), "
        "recording_url = CASE WHEN :pointed THEN recording_url END WHERE id = :c",
        c=call,
        pointed=pointed,
    )
    request = uuid7()
    await _tenant_sql(
        place,
        "INSERT INTO deletion_requests (id, tenant_id, phone_e164, subject_ref, scope, "
        "requested_at, created_at) VALUES (:r, :t, :p, :s, 'all', now(), now())",
        r=request,
        p=CALLER,
        s=uuid.uuid4().hex,
    )
    await retention.execute_deletion_request(
        {}, {"tenant_id": str(place.tenant), "request_id": str(request)}
    )
    assert key not in s3.objects


async def _settled_before_its_audio(
    place: Place, loop: httpx.AsyncClient, s3: FakeS3, monkeypatch: pytest.MonkeyPatch
) -> tuple[UUID, str]:
    """A call closed without its report or any audio, on the client's records with no pointer."""
    call, key = await _lost_report_with_audio(place, loop, s3, monkeypatch)
    s3.objects.pop(key)
    await _tenant_sql(place, "UPDATE calls SET recording_url = NULL WHERE id = :c", c=call)
    await _tenant_sql(place, "UPDATE voice_calls SET recorded = false WHERE id = :c", c=call)
    return call, key


async def _told(place: Place, call: UUID) -> list[str]:
    async with tenant_session(place.tenant) as session:
        found = await session.execute(
            text("SELECT event_type FROM integration_events WHERE call_id = :c"), {"c": call}
        )
        return list(found.scalars())


async def test_late_audio_another_run_has_linked_is_not_announced_twice(
    place: Place, loop: httpx.AsyncClient, s3: FakeS3, monkeypatch: pytest.MonkeyPatch
) -> None:
    call, key = await _settled_before_its_audio(place, loop, s3, monkeypatch)
    await _tenant_sql(place, "DELETE FROM integration_events WHERE call_id = :c", c=call)

    async def _linked_meanwhile(found: str) -> bool:
        await _tenant_sql(
            place, "UPDATE calls SET recording_url = :k WHERE id = :c", k=found, c=call
        )
        return True

    monkeypatch.setattr(voice_calls, "object_exists", _linked_meanwhile)
    async with tenant_session(place.tenant) as session:
        await voice_calls._link_late_audio(session, tenant_id=place.tenant, ids=[call])
    assert await _pointer(place, call) == key
    assert await _told(place, call) == []


async def _pointer(place: Place, call: UUID) -> str | None:
    async with tenant_session(place.tenant) as session:
        found = await session.execute(
            text("SELECT recording_url FROM calls WHERE id = :c"), {"c": call}
        )
        return found.scalar_one()


async def test_audio_that_arrives_after_its_call_was_settled_is_put_on_the_call(
    place: Place, loop: httpx.AsyncClient, s3: FakeS3, monkeypatch: pytest.MonkeyPatch
) -> None:
    call, key = await _settled_before_its_audio(place, loop, s3, monkeypatch)
    long_ago = "UPDATE voice_calls SET settled_at = now() - make_interval(days => 4) WHERE id = :c"
    await _tenant_sql(place, long_ago, c=call)
    await _tenant_sql(place, "DELETE FROM integration_events WHERE call_id = :c", c=call)
    s3.objects[key] = b"late"
    s3.fail = True
    with pytest.raises(StorageUnavailableError):
        await voice_calls.prune_voice_calls({})
    s3.fail = False
    await voice_calls.prune_voice_calls({})
    assert await _pointer(place, call) == key
    assert await _told(place, call) == ["call.recording_ready"]
    assert (await records.read_call(records.call_ref(place.tenant, call))).dial_sealed is None


async def test_audio_still_to_come_of_a_person_erased_meanwhile_is_deleted_not_linked(
    place: Place, loop: httpx.AsyncClient, s3: FakeS3, monkeypatch: pytest.MonkeyPatch
) -> None:
    call, key = await _settled_before_its_audio(place, loop, s3, monkeypatch)
    await _erased(place)
    s3.objects[key] = b"late"
    async with tenant_session(place.tenant) as session:
        held = await session.execute(
            text("SELECT object_key FROM recording_erasure_holds WHERE call_id = :c"), {"c": call}
        )
        assert held.scalars().all() == [key]
        await voice_calls._link_late_audio(session, tenant_id=place.tenant, ids=[call])
    assert await _pointer(place, call) is None


async def test_the_recording_watch_asks_again_for_our_own_audio_only_when_there_is_some(
    place: Place, loop: httpx.AsyncClient, s3: FakeS3, monkeypatch: pytest.MonkeyPatch
) -> None:
    call, _key = await _lost_report_with_audio(place, loop, s3, monkeypatch)
    await _tenant_sql(
        place,
        "UPDATE calls SET ended_at = now() - make_interval(hours => 3), status = 'completed', "
        "recording_url = NULL WHERE id = :c",
        c=call,
    )
    async with tenant_session(place.tenant) as session:
        owed = await recording_watch.missing_copies(session, now=datetime.now(UTC))
        assert [copy.call_id for copy in owed] == [call]
        assert (await recording_watch.recopy_target(session, call)).refusal is None
    await _tenant_sql(place, "UPDATE voice_calls SET recorded = false WHERE id = :c", c=call)
    async with tenant_session(place.tenant) as session:
        assert await recording_watch.missing_copies(session, now=datetime.now(UTC)) == []
        assert (await recording_watch.recopy_target(session, call)).refusal == "own_runtime"


async def test_a_caller_who_asks_not_to_be_called_is_not_dialled_by_our_loop_nor_at_night(
    place: Place,
    loop: httpx.AsyncClient,
    carrier: FakeCarrier,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The whole chain: our tool on a live call of ours, the do-not-call list, the dial gate, and
    the phone company never asked."""
    monkeypatch.setattr(get_settings(), "engine", "pipecat")
    reset_engine_cache()
    await accept_agreements(place.tenant)
    noon = datetime(2026, 12, 3, 12, 0)
    clock = {"now": noon}
    monkeypatch.setattr("apps.api.compliance.service.ist_now", lambda: clock["now"])
    await _tenant_sql(
        place,
        "UPDATE phone_numbers SET provider = 'pipecat', direction = 'both' WHERE id = :n",
    )
    person, other = CALLER, "+919876500012"
    leads = {phone: uuid7() for phone in (person, other)}
    for phone, lead in leads.items():
        await _tenant_sql(
            place,
            "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, name, status, source, "
            "created_at, updated_at) VALUES (:l, :t, :a, :p, 'A person', 'new', 'manual', "
            "now(), now())",
            l=lead,
            p=phone,
        )
    caller = Principal(realm="client", user_id=uuid7(), tenant_id=place.tenant, role="owner")

    async def press(phone: str) -> tuple[str, str | None]:
        async with tenant_session(place.tenant) as session:
            out = await place_lead_call(
                session,
                principal=caller,
                lead_id=leads[phone],
                agent_id=place.agent,
                context_note=None,
                idempotency_key=uuid.uuid4().hex,
            )
        return out.status, out.blocked_rule

    opened = await rings(loop, place.e164, caller=person)
    recorded = await loop.post(
        "/v1/worker/engine-actions/pipecat/opt-out",
        params={"agent": place.ref},
        json={"reason": "do not call me again"},
        headers={SECRET_HEADER: SECRET, CALL_ID_HEADER: opened["engine_call_id"]},
    )
    assert recorded.json().get("status") == "recorded", recorded.text
    assert await press(person) == ("blocked", "dnc")
    clock["now"] = noon.replace(hour=22)
    assert await press(other) == ("blocked", "calling_hours")
    assert carrier.dials == []
    clock["now"] = noon
    assert await press(other) == ("queued", None)
    assert [d["to"] for d in carrier.dials] == [other]
