"""What a call costs us, and is sold as, on the engines that run on our own keys (D-1097)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from apps.api.agents.engine_limits import refuse_unpriced_engine
from apps.api.agents.own_model import own_model_on
from apps.api.agents.roster import AGENT_ROSTER_SQL, agent_out
from apps.api.billing import own_stack_costs, rates
from apps.api.billing.cost_attestations import SARVAM_VOICE_SUBJECT, AttestedCost, attest_cost
from apps.api.billing.credit_packs import card_margins
from apps.api.billing.engine_minutes import (
    PULSE_SECONDS,
    attest_engine_minute_price,
    client_rungs,
    client_voice_tier,
)
from apps.api.billing.rates import cost_floor_inr_per_min, own_model_floor_inr_per_min
from apps.api.billing.service import (
    current_billing_month,
    margin_for_tenant,
    unpriced_usage_rows,
)
from apps.api.billing.tts_speaking_rate import sample_tenant
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine.bolna import BolnaEngine
from apps.api.engine.own_stack import ran_on
from apps.api.ops.engine_minute_routes import _row
from apps.workers import pipeline
from calevate_shared.config import Settings
from calevate_shared.engine import ExecutionSnapshot, HandoffLeg, PhoneLeg
from calevate_shared.events import CallBackupUsage, CallBilling, CallLlmUsage
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from tests.call_fixtures import operator as _operator
from tests.call_fixtures import usage_rows as _usage
from tests.cost_floor_test import _inputs
from tests.llm_model_surcharge_test import OVERAGE_RATE, UPGRADED_MODEL, _plan, _summary
from tests.model_pricing_test import _purge_table
from tests.smoke_pipeline_test import _seed_tenant

_NOTE = "own-key-engine-money-test fixture"
OWN_KEY = ("bolna", "pipecat")
MODEL = "gemini-3.1-flash-lite"


@pytest.fixture
async def clean_prices() -> AsyncIterator[None]:
    yield
    owner_url = Settings().alembic_database_url
    assert owner_url, "ALEMBIC_DATABASE_URL required: the price table is append-only"
    engine = create_async_engine(owner_url)
    try:
        async with engine.begin() as conn:
            await _purge_table(conn, "platform_engine_minute_prices", "source_note", [_NOTE])
    finally:
        await engine.dispose()


async def _attest(engine: str, rate_key: str, inr: str) -> None:
    actor = await _operator()
    async with untenanted_session() as session:
        await attest_engine_minute_price(
            session,
            engine=engine,
            rate_key=rate_key,
            inr_per_min=Decimal(inr),
            effective_from=datetime.now(UTC) - timedelta(hours=1),
            source_note=_NOTE,
            actor_id=actor,
        )


async def _call_on(engine: str, rate_key: str) -> tuple[UUID, UUID, str]:
    ref = f"{engine}:{uuid.uuid4()}"
    tenant_id, agent_id = await _seed_tenant(ref)
    call_id = uuid7()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO engine_agent_routes (engine, engine_agent_ref, tenant_id, agent_id, "
                "active, engine_rate_key, engine_own_model, created_at, updated_at) VALUES "
                "(:e, :ref, :t, :a, true, :k, :m, now(), now())"
            ),
            {"e": engine, "ref": ref, "t": tenant_id, "a": agent_id, "k": rate_key, "m": MODEL},
        )
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, status, "
                "created_at, updated_at) VALUES (:i, :t, :a, :e, 'outbound', 'completed', "
                "now(), now())"
            ),
            {"i": call_id, "t": tenant_id, "a": agent_id, "e": f"{engine}:{call_id}"},
        )
    return tenant_id, call_id, ref


def _snapshot(engine: str, ref: str, call_id: UUID, seconds: int) -> ExecutionSnapshot:
    ended = datetime.now(UTC)
    return ExecutionSnapshot(
        engine_call_id=f"{engine}:{call_id}",
        engine_agent_ref=ref,
        direction="outbound",
        status="completed",
        raw_status="completed",
        terminal=True,
        billable_ready=True,
        started_at=ended - timedelta(seconds=seconds),
        ended_at=ended,
        duration_s=seconds,
        llm_usage=CallLlmUsage(input_tokens=9000, output_tokens=300, cached_input_tokens=0),
        tts_characters=600,
        engine=engine,
    )


# --- what is sold, and at which key ---------------------------------------------------------


def test_an_engine_that_is_not_on_our_keys_has_no_phone_company_of_ours() -> None:
    with pytest.raises(ValueError, match="own keys"):
        own_stack_costs.carrier_parts("fake")


@pytest.mark.parametrize("engine", OWN_KEY)
def test_both_rungs_are_sold_and_the_platform_minute_is_not(engine: str) -> None:
    assert client_rungs(engine) == {"studio": "clear", "byok_llm_voice": "studio"}
    assert client_voice_tier(engine, "platform") is None


def test_the_new_engines_always_answer_on_our_model() -> None:
    assert own_model_on(BolnaEngine(api_key="x"))


# --- metering -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("engine", "rate_key", "minutes", "cost"),
    [
        # 65 seconds: two whole minutes at Bolna, three 30-second steps on our own loop.
        ("bolna", "studio", "2", "7.80"),
        ("pipecat", "studio", "1.5", "5.85"),
        ("pipecat", "byok_llm_voice", "1.5", "5.85"),
    ],
)
async def test_a_call_is_metered_at_the_attested_minute_and_our_models_tokens(
    clean_prices: None, engine: str, rate_key: str, minutes: str, cost: str
) -> None:
    await _attest(engine, rate_key, "3.90")
    tenant_id, call_id, ref = await _call_on(engine, rate_key)

    assert await pipeline._meter(tenant_id, call_id, _snapshot(engine, ref, call_id, 65)) > 0

    rows = await _usage(tenant_id, call_id)
    qty, unit, meta = rows["platform_min"]
    assert Decimal(meta["billed_minutes"]) == Decimal(minutes)
    assert unit is not None
    assert (qty * unit).quantize(Decimal("0.01")) == Decimal(cost)
    assert meta["voice_tier"] == ("clear" if rate_key == "studio" else "studio")
    assert rows["llm_ktok_in"][0] == Decimal(9)
    assert rows["llm_ktok_out"][0] == Decimal("0.3")


@pytest.mark.parametrize("engine", OWN_KEY)
async def test_a_call_is_charged_for_the_voice_that_spoke_it_and_not_the_one_moved_to_since(
    engine: str, clean_prices: None
) -> None:
    """A failed Clear voice is backed up by Studio, which costs a client more a minute. Calls
    already talking when the healer moves the agent were Clear calls."""
    for key in ("studio", "byok_llm_voice"):
        await _attest(engine, key, "3.90")
    tenant_id, call_id, ref = await _call_on(engine, "byok_llm_voice")
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE engine_agent_routes SET rate_key_changed_at = now() "
                "WHERE engine_agent_ref = :ref"
            ),
            {"ref": ref},
        )
        await session.execute(
            text("UPDATE calls SET started_at = now() - interval '5 minutes' WHERE id = :c"),
            {"c": call_id},
        )
    snapshot = _snapshot(engine, ref, call_id, 65).model_copy(update={"billing": ran_on("sarvam")})
    assert await pipeline._meter(tenant_id, call_id, snapshot) > 0
    rows = await _usage(tenant_id, call_id)
    meta = rows["platform_min"][2]
    assert (meta["engine_rate_key"], meta["voice_tier"]) == ("studio", "clear")
    assert "tts_kchars" not in rows


async def test_a_transferred_call_costs_the_agents_minutes_and_then_two_lines(
    clean_prices: None,
) -> None:
    """42 s with the agent, a caller on the line for 140 s and a person for 90 s. The client is
    billed the caller's 140 s; we pay one agent minute, then the line: the caller's leg is two
    and a half minutes of which the agent's minute holds one, and the person's is one and a
    half."""
    await _attest("pipecat", "studio", "3.90")
    await _attest("pipecat", "carrier", "0.38")
    tenant_id, call_id, ref = await _call_on("pipecat", "studio")
    snapshot = _snapshot("pipecat", ref, call_id, 140).model_copy(
        update={
            "handoff": HandoffLeg(
                outcome="connected", raw_status="completed", duration_s=90, engine_left_after_s=42
            )
        }
    )
    assert await pipeline._meter(tenant_id, call_id, snapshot) > 0
    rows = await _usage(tenant_id, call_id)
    assert rows["telephony_s"][0] == Decimal(140)
    qty, unit, meta = rows["platform_min"]
    assert Decimal(meta["billed_minutes"]) == 1 and Decimal(meta["line_minutes"]) == 3
    assert unit is not None
    assert (qty * unit).quantize(Decimal("0.01")) == Decimal("5.04")
    # The agent spoke for 42 seconds of the 140, so the call says nothing of how fast it talks.
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE calls SET duration_s = 140 WHERE id = :c"), {"c": call_id}
        )
        assert await sample_tenant(session, tenant_id=tenant_id) == []
    # A late report runs the pipeline again and costs nothing again.
    assert await pipeline._meter(tenant_id, call_id, snapshot) == 0


async def test_a_transferred_call_with_no_line_price_is_unpriced_and_names_it(
    clean_prices: None,
) -> None:
    await _attest("pipecat", "studio", "3.90")
    tenant_id, call_id, ref = await _call_on("pipecat", "studio")
    leg = HandoffLeg(outcome="unknown", raw_status="", engine_left_after_s=42)
    snapshot = _snapshot("pipecat", ref, call_id, 140).model_copy(update={"handoff": leg})
    await pipeline._meter(tenant_id, call_id, snapshot)
    _qty, unit, meta = (await _usage(tenant_id, call_id))["platform_min"]
    assert unit is None and meta["engine_rate_key"] == "carrier"
    # Nobody said how long the person talked, so it is counted at the longest it can have been.
    assert Decimal(meta["line_minutes"]) == Decimal("3.5")


def _no_tokens(snapshot: ExecutionSnapshot) -> ExecutionSnapshot:
    """The model's price is its own attestation, and none is recorded here."""
    return snapshot.model_copy(update={"llm_usage": None})


async def _unpriced_rows(tenant_id: UUID) -> int:
    async with tenant_session(tenant_id) as session:
        return await unpriced_usage_rows(
            session, tenant_id=tenant_id, month=current_billing_month()
        )


async def test_an_unattested_minute_is_unpriced_and_never_free(clean_prices: None) -> None:
    tenant_id, call_id, ref = await _call_on("bolna", "studio")
    await pipeline._meter(tenant_id, call_id, _no_tokens(_snapshot("bolna", ref, call_id, 65)))
    _qty, unit, meta = (await _usage(tenant_id, call_id))["platform_min"]
    assert unit is None
    assert meta["inr_per_min"] is None
    # One missing rate is one row, not three: the line and the hearing are in the same minute.
    assert await _unpriced_rows(tenant_id) == 1


@pytest.mark.parametrize("engine", OWN_KEY)
async def test_a_priced_call_leaves_nothing_unpriced_on_the_money_boards(
    clean_prices: None, engine: str
) -> None:
    """The line and the hearing are inside the attested minute, so their rows carry no cost of
    their own. Counted as unpriced, every call told an operator to record a rate they had."""
    await _attest(engine, "studio", "3.90")
    tenant_id, call_id, ref = await _call_on(engine, "studio")
    snapshot = _no_tokens(_snapshot(engine, ref, call_id, 65))
    assert await pipeline._meter(tenant_id, call_id, snapshot) > 0
    rows = await _usage(tenant_id, call_id)
    assert rows["telephony_s"][1] is None and rows["stt_min"][1] is None
    assert await _unpriced_rows(tenant_id) == 0


# --- callers nobody of the client's answered ------------------------------------------------


async def _debits(tenant_id: UUID) -> Decimal:
    async with tenant_session(tenant_id) as session:
        spent = await session.scalar(
            text("SELECT COALESCE(SUM(delta), 0) FROM credit_ledger WHERE reason = 'usage'")
        )
    return Decimal(str(spent))


@pytest.mark.parametrize("how", ["the engine says so", "the agent was stopped before the call"])
async def test_a_caller_told_that_the_call_cannot_be_taken_costs_the_client_nothing(
    clean_prices: None, how: str
) -> None:
    """An account out of credit has its callers turned away. Charged for each, it would go
    deeper into debt with every caller it turns away, without end."""
    await _attest("bolna", "studio", "3.90")
    tenant_id, call_id, ref = await _call_on("bolna", "studio")
    snapshot = _snapshot("bolna", ref, call_id, 12)
    if how == "the engine says so":
        snapshot = snapshot.model_copy(update={"turned_away": True})
    else:
        async with tenant_session(tenant_id) as session:
            await session.execute(text("UPDATE calls SET direction = 'inbound'"))
            await session.execute(
                text(
                    "UPDATE agents SET inbound_silenced_at = now() - interval '1 hour', "
                    "inbound_silence_reason = 'credits'"
                )
            )
    assert await pipeline._meter(tenant_id, call_id, snapshot) > 0
    assert await _debits(tenant_id) == 0
    rows = await _usage(tenant_id, call_id)
    qty, unit, meta = rows["platform_min"]
    assert unit is not None and (qty * unit).quantize(Decimal("0.01")) == Decimal("3.90")
    assert meta["turned_away"] is True
    async with tenant_session(tenant_id) as session:
        used = (
            await session.execute(text("SELECT minutes_used, billed_inr FROM spend_state"))
        ).one()
    assert tuple(used) == (0, 0)


@pytest.mark.parametrize(("engine_says", "charged"), [(None, False), (False, True)])
async def test_a_caller_told_of_maintenance_costs_the_client_nothing(
    clean_prices: None, engine_says: bool | None, charged: bool
) -> None:
    """Our record of the window places the call only where the engine does not say who answered."""
    await _attest("bolna", "studio", "3.90")
    tenant_id, call_id, ref = await _call_on("bolna", "studio")
    async with tenant_session(tenant_id) as session:
        await session.execute(text("UPDATE calls SET direction = 'inbound'"))
    # In a year of its own: the table is the whole platform's.
    began = datetime(2020, 1, 1, tzinfo=UTC) + timedelta(seconds=uuid.uuid4().int % 31_000_000)
    window = uuid7()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO platform_maintenance_windows (id, reason, starts_at, ends_at, state, "
                "draining_since, ended_at) "
                "VALUES (:id, 'test', :from, :to, 'completed', :from, :to)"
            ),
            {
                "id": window,
                "from": began - timedelta(seconds=1),
                "to": began + timedelta(seconds=1),
            },
        )
    snapshot = _snapshot("bolna", ref, call_id, 12).model_copy(
        update={
            "started_at": began,
            "ended_at": began + timedelta(seconds=12),
            "turned_away": engine_says,
        }
    )
    try:
        assert await pipeline._meter(tenant_id, call_id, snapshot) > 0
        assert (await _debits(tenant_id) < 0) is charged
    finally:
        async with untenanted_session() as session:
            await session.execute(
                text("DELETE FROM platform_maintenance_windows WHERE id = :id"), {"id": window}
            )


async def test_a_call_from_before_the_agent_was_stopped_is_charged(clean_prices: None) -> None:
    await _attest("bolna", "studio", "3.90")
    tenant_id, call_id, ref = await _call_on("bolna", "studio")
    async with tenant_session(tenant_id) as session:
        await session.execute(text("UPDATE calls SET direction = 'inbound'"))
        await session.execute(
            text(
                "UPDATE agents SET inbound_silenced_at = now(), inbound_silence_reason = 'credits'"
            )
        )
    assert await pipeline._meter(tenant_id, call_id, _snapshot("bolna", ref, call_id, 65)) > 0
    assert await _debits(tenant_id) < 0


async def test_a_call_no_agent_of_ours_took_costs_the_phone_line_alone(clean_prices: None) -> None:
    await _attest("pipecat", "carrier", "0.38")
    tenant_id, call_id, ref = await _call_on("pipecat", "studio")
    snapshot = _snapshot("pipecat", ref, call_id, 0).model_copy(
        update={
            "duration_s": None,
            "llm_usage": None,
            "billing": CallBilling(keys="llm", carrier_only=True, billed_seconds=35),
        }
    )
    assert await pipeline._meter(tenant_id, call_id, snapshot) > 0
    assert await _debits(tenant_id) == 0
    async with tenant_session(tenant_id) as session:
        margin = await margin_for_tenant(session, tenant_id=tenant_id)
    # 35 seconds is two 30-second steps: one minute.
    assert margin["cost_inr"] == Decimal("0.38")


BACKUPS = [
    CallBackupUsage(
        component="model",
        provider="sarvam",
        model="sarvam-105b-conversations",
        input_tokens=4000,
        output_tokens=200,
    ),
    CallBackupUsage(
        component="hearing",
        provider="gemini",
        model="gemini-3.5-transcribe-live",
        audio_seconds=Decimal(60),
    ),
    CallBackupUsage(component="voice", provider="cartesia", model="sonic-3.6", characters=0),
]


async def test_what_a_backup_served_is_our_cost_at_its_attested_price_and_not_the_clients(
    clean_prices: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _attest("bolna", "studio", "3.90")
    alarms: list[str] = []
    monkeypatch.setattr(pipeline, "alert", lambda _stage, code, **_: alarms.append(code))
    rates.install_inr_llm_price_attestations(
        lambda: {
            rates.SARVAM_PRICED_LLM: rates.InrLlmPriceAttestation(
                model=rates.SARVAM_PRICED_LLM,
                in_inr_per_mtok=Decimal("30"),
                cached_in_inr_per_mtok=None,
                out_inr_per_mtok=Decimal("80"),
                attested_by="test",
                source=_NOTE,
            )
        }
    )
    billed: list[object] = []
    try:
        for backups in ([], BACKUPS):
            tenant_id, call_id, ref = await _call_on("bolna", "studio")
            snapshot = _snapshot("bolna", ref, call_id, 65)
            snapshot = snapshot.model_copy(update={"backup_usage": backups})
            assert await pipeline._meter(tenant_id, call_id, snapshot) > 0
            # A second settlement writes nothing more.
            assert await pipeline._meter(tenant_id, call_id, snapshot) == 0
            async with tenant_session(tenant_id) as session:
                spent = await session.execute(
                    text("SELECT minutes_used, billed_inr FROM spend_state")
                )
                billed.append(tuple(spent.one()))
    finally:
        rates.install_inr_llm_price_attestations(None)
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT meta->>'unit', qty, unit_cost_paid FROM usage_events "
                    "WHERE call_id = :c AND unit_type = 'other' "
                    "AND meta->>'kind' = 'backup_provider' ORDER BY 1"
                ),
                {"c": call_id},
            )
        ).all()
    assert [tuple(row) for row in rows] == [
        ("audio_min", Decimal(1), None),
        ("ktok_in", Decimal(4), Decimal("0.03")),
        ("ktok_out", Decimal("0.2"), Decimal("0.08")),
    ]
    assert "own_model_tokens_unpriced" in alarms
    assert billed[0] == billed[1]


async def test_a_backup_voice_is_priced_like_the_plan_it_draws_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Price:
        inr_per_1k_chars = Decimal("4.2")

    async def prices(*_a: object, **_kw: object) -> dict[str, Price]:
        return {"cartesia": Price()}

    alarms: list[str] = []
    monkeypatch.setattr(pipeline, "attested_tts_prices", prices)
    monkeypatch.setattr(pipeline, "alert", lambda _stage, code, **_: alarms.append(code))

    async def metered(provider: str, at: datetime) -> object:
        used = CallBackupUsage(component="voice", provider=provider, model="m", characters=500)
        async with untenanted_session() as session:
            return await pipeline._backup_rows(
                session, used, tenant_id=uuid7(), call_id=uuid7(), at=at
            )

    now = datetime.now(UTC)
    assert await metered("cartesia", now) == [("kchars", Decimal("0.5"), Decimal("4.2"))]
    assert alarms == []
    # Before anybody attested Sarvam's voice: no cost, never a fabricated zero, and an alarm
    # that names the voice.
    before_any = datetime(2020, 1, 1, tzinfo=UTC)
    assert await metered("sarvam", before_any) == [("kchars", Decimal("0.5"), None)]
    assert alarms == ["backup_voice_unpriced"]


@pytest.mark.parametrize("attested", [True, False])
async def test_what_the_stand_in_voice_said_is_its_own_leg_never_at_the_studio_voices_price(
    clean_prices: None, monkeypatch: pytest.MonkeyPatch, attested: bool
) -> None:
    """A Studio voice that failed is stood in for by Sarvam: its characters are not Cartesia's,
    are priced at Sarvam's attested figure and never at Cartesia's, and while nobody has
    attested one they carry no cost (never zero) and an alarm."""
    from apps.api.engine.pipecat import STAND_IN_VOICE_PROVIDER, _stand_in_usage
    from calevate_shared.voice_session import CallReport, CallSpend

    class Price:
        inr_per_1k_chars = Decimal("4.2")

    async def prices(*_a: object, **_kw: object) -> dict[str, Price]:
        return {"cartesia": Price()}

    alarms: list[str] = []
    monkeypatch.setattr(pipeline, "attested_tts_prices", prices)
    monkeypatch.setattr(pipeline, "alert", lambda _stage, code, **_: alarms.append(code))
    await _attest("pipecat", "byok_llm_voice", "3.90")
    if not attested:

        async def nobody_attested(*_a: object, **_kw: object) -> None:
            return None

        monkeypatch.setattr(pipeline, "attested_cost", nobody_attested)
    else:
        async with untenanted_session() as session:
            # Append-only, so each run attests at its own instant and reads the newest.
            await attest_cost(
                session,
                subject=SARVAM_VOICE_SUBJECT,
                value=Decimal("3.25"),
                effective_from=datetime.now(UTC) - timedelta(seconds=1),
                source_note=_NOTE,
                actor_id=await _operator(),
            )
    tenant_id, call_id, ref = await _call_on("pipecat", "byok_llm_voice")
    ended = datetime.now(UTC)
    report = CallReport(
        engine_call_id=f"pipecat:{call_id}",
        carrier_call_id="c",
        end_reason="caller_hung_up",
        answered_at=ended - timedelta(seconds=65),
        ended_at=ended,
        prompt_sha256="x",
        spend=CallSpend(spoken_characters=600, stand_in_characters=500),
    )
    snapshot = _snapshot("pipecat", ref, call_id, 65).model_copy(
        update={"backup_usage": _stand_in_usage(report)}
    )
    assert await pipeline._meter(tenant_id, call_id, snapshot) > 0
    rows = await _usage(tenant_id, call_id)
    assert rows["tts_kchars"][:2] == (Decimal("0.6"), Decimal("4.2"))
    async with tenant_session(tenant_id) as session:
        stood_in = (
            await session.execute(
                text(
                    "SELECT meta->>'unit', meta->>'backup_provider', qty, unit_cost_paid "
                    "FROM usage_events WHERE call_id = :c AND unit_type = 'other' "
                    "AND meta->>'kind' = 'backup_provider'"
                ),
                {"c": call_id},
            )
        ).all()
    price = Decimal("3.25") if attested else None
    assert [tuple(row) for row in stood_in] == [
        ("kchars", STAND_IN_VOICE_PROVIDER, Decimal("0.5"), price)
    ]
    assert ("backup_voice_unpriced" in alarms) is not attested
    assert _stand_in_usage(report.model_copy(update={"spend": CallSpend()})) == []


# --- what an operator attests ---------------------------------------------------------------


async def test_publishing_opens_on_the_clear_rate_and_takes_no_platform_rate(
    clean_prices: None,
) -> None:
    engine = BolnaEngine(api_key="x")
    async with untenanted_session() as session:
        with pytest.raises(ProblemError) as refused:
            await refuse_unpriced_engine(session, engine)
    assert refused.value.code == "engine_minute_unpriced"
    with pytest.raises(ProblemError) as unknown:
        await _attest("bolna", "platform", "1.00")
    assert unknown.value.code == "engine_minute_price_unknown_rate_key"
    await _attest("bolna", "studio", "3.90")
    async with untenanted_session() as session:
        await refuse_unpriced_engine(session, engine)


@pytest.mark.parametrize("engine", OWN_KEY)
def test_the_price_screen_lists_the_parts_of_each_minute(engine: str) -> None:
    inputs = _inputs()
    clear = _row(engine, "studio", None, inputs)
    studio = _row(engine, "byok_llm_voice", None, inputs)
    line = _row(engine, "carrier", None, inputs)
    assert len(clear.published_parts) == len(studio.published_parts) + 1
    assert clear.published_parts[-1].label == "Sarvam's voice"
    assert line.published_total_inr == "0.3760"
    assert all(part.source.startswith("https://") for part in clear.published_parts)
    assert clear.billed_in_seconds == PULSE_SECONDS[engine]


# --- the floors a rate card is judged at ----------------------------------------------------


def test_the_floors_are_the_published_parts_plus_our_model() -> None:
    inputs = _inputs()
    model = own_model_floor_inr_per_min(MODEL, prompt_tokens=4000)
    bolna, loop = (
        cost_floor_inr_per_min(
            "clear", engine=engine, own_model=MODEL, own_model_prompt_tokens=4000, inputs=inputs
        )
        for engine in OWN_KEY
    )
    # Bolna: $0.02 at 95 + line 0.376 + hearing 0.49 + 540 characters at 2.00 a thousand.
    assert bolna == (Decimal("3.846") + model).quantize(Decimal("0.0001"))
    # On our own server the loop's minute has no hosting part: the server is a monthly bill.
    assert bolna - loop == Decimal("1.9000")
    # On Pipecat Cloud it is the operator's attested minute with a call on it.
    hosted = cost_floor_inr_per_min(
        "clear",
        engine="pipecat",
        own_model=MODEL,
        own_model_prompt_tokens=4000,
        inputs=replace(inputs, loop_hosted=True, loop_session_usd_min=Decimal("0.01")),
    )
    assert bolna - hosted == Decimal("0.9500")


@pytest.mark.parametrize("engine", OWN_KEY)
def test_the_studio_floor_is_above_clears(engine: str) -> None:
    inputs = _inputs()
    clear = cost_floor_inr_per_min("clear", engine=engine, inputs=inputs)
    assert cost_floor_inr_per_min("studio", engine=engine, inputs=inputs) > clear


def test_a_floor_without_its_inputs_is_refused() -> None:
    with pytest.raises(ValueError, match="FloorInputs"):
        cost_floor_inr_per_min("clear", engine="pipecat")


def test_a_voice_model_we_have_no_price_for_is_costed_at_the_dearest() -> None:
    parts = own_stack_costs.minute_parts(
        "pipecat", clear=True, inputs=_inputs(chars="1000"), clear_model="bulbul:v9"
    )
    assert parts[-1].inr_per_min == Decimal("3.00")


def test_the_rate_card_is_scored_on_the_new_engines() -> None:
    verdicts = card_margins(engine="pipecat", inputs=_inputs())
    assert {voice for _pack, voice, _verdict in verdicts} == {"clear", "studio"}


# --- an earlier choice of model -------------------------------------------------------------


@pytest.mark.parametrize("engine", OWN_KEY)
async def test_a_model_tier_chosen_before_is_not_charged_where_the_model_is_in_the_price(
    clean_prices: None, engine: str
) -> None:
    """The choice reaches no call on these engines and the screens say the model is included,
    so the plan's per-minute surcharge is not owed. The engine asked is the call's own: the
    one selected here is another."""
    assert get_settings().engine != engine
    await _attest(engine, "studio", "3.90")
    tenant_id, call_id, ref = await _call_on(engine, "studio")
    await _plan(tenant_id, included=0, surcharge=Decimal("1.5"))
    async with tenant_session(tenant_id) as session:
        for sql in (
            "UPDATE organizations SET default_llm_model = :m WHERE id = :t",
            "UPDATE agents SET llm_model = :m, engine = :e WHERE tenant_id = :t",
        ):
            binds = {"m": UPGRADED_MODEL, "t": tenant_id, "e": engine}
            await session.execute(
                text(sql), binds if ":e" in sql else {k: binds[k] for k in ("m", "t")}
            )
    assert await pipeline._meter(tenant_id, call_id, _snapshot(engine, ref, call_id, 65)) > 0

    meta = (await _usage(tenant_id, call_id))["telephony_s"][2]
    assert (meta["llm_model"], meta["llm_model_source"]) == (MODEL, "platform")
    month = await _summary(tenant_id)
    assert (month["llm_surcharge_minutes"], month["llm_surcharge_inr"]) == (Decimal(0), Decimal(0))
    async with tenant_session(tenant_id) as session:
        row = (await session.execute(text(f"{AGENT_ROSTER_SQL} LIMIT 1"))).one()
        billed = await session.scalar(text("SELECT billed_inr FROM spend_state"))
    assert agent_out(row).llm_surcharged is False
    # 65 seconds are three 30-second steps at the plan's rate, and nothing else.
    assert Decimal(str(billed)) == Decimal("1.5") * OVERAGE_RATE


# --- a report that comes after the call was metered -----------------------------------------


async def _late_rows(tenant_id: UUID, call_id: UUID) -> list[tuple[Any, ...]]:
    async with tenant_session(tenant_id) as session:
        rows = await session.execute(
            text(
                "SELECT meta->>'unit', qty, unit_cost_paid FROM usage_events WHERE call_id = :c "
                "AND unit_type = 'other' AND meta->>'kind' = 'late_report' ORDER BY 1"
            ),
            {"c": call_id},
        )
        return [tuple(row) for row in rows.all()]


@pytest.mark.parametrize("so_far", [None, (9000, 300, 600, 100)])
async def test_what_a_late_report_adds_is_our_cost_once_and_never_the_clients(
    clean_prices: None, monkeypatch: pytest.MonkeyPatch, so_far: tuple[int, int, int, int] | None
) -> None:
    """The sweep settled the call on what the loop had said so far, or on nothing."""

    class Price:
        inr_per_1k_chars = Decimal("4.2")

    async def prices(*_a: object, **_kw: object) -> dict[str, Price]:
        return {"cartesia": Price()}

    async def stand_in(*_a: object, **_kw: object) -> AttestedCost:
        now = datetime.now(UTC)
        return AttestedCost(SARVAM_VOICE_SUBJECT, Decimal("3.25"), now, now, "ops", _NOTE)

    monkeypatch.setattr(pipeline, "attested_tts_prices", prices)
    monkeypatch.setattr(pipeline, "attested_cost", stand_in)
    monkeypatch.setattr(pipeline, "llm_price_is_billable", lambda _m: True)
    monkeypatch.setattr(
        pipeline, "llm_inr_per_ktok", lambda _m: {"in": Decimal("0.02"), "out": Decimal("0.1")}
    )
    await _attest("pipecat", "byok_llm_voice", "3.90")
    tenant_id, call_id, ref = await _call_on("pipecat", "byok_llm_voice")
    base = _snapshot("pipecat", ref, call_id, 65)

    def told(counts: tuple[int, int, int, int] | None) -> ExecutionSnapshot:
        if counts is None:
            return base.model_copy(update={"llm_usage": None, "tts_characters": None})
        read, wrote, spoke, stood_in = counts
        return base.model_copy(
            update={
                "llm_usage": CallLlmUsage(input_tokens=read, output_tokens=wrote),
                "tts_characters": spoke,
                "backup_usage": [
                    CallBackupUsage(
                        component="voice", provider="sarvam", model="m", characters=stood_in
                    )
                ],
            }
        )

    assert await pipeline._meter(tenant_id, call_id, told(so_far)) > 0
    charged = await _debits(tenant_id)
    whole = told((12000, 500, 1000, 300))
    assert await pipeline._meter(tenant_id, call_id, whole) == 4
    assert await pipeline._meter(tenant_id, call_id, whole) == 0
    had = so_far or (0, 0, 0, 0)
    assert await _late_rows(tenant_id, call_id) == [
        ("kchars", Decimal(300 - had[3]) / 1000, Decimal("3.25")),
        ("llm_ktok_in", Decimal(12000 - had[0]) / 1000, Decimal("0.02")),
        ("llm_ktok_out", Decimal(500 - had[1]) / 1000, Decimal("0.1")),
        ("tts_kchars", Decimal(1000 - had[2]) / 1000, Decimal("4.2")),
    ]
    assert await _debits(tenant_id) == charged
    async with tenant_session(tenant_id) as session:
        margin = await margin_for_tenant(session, tenant_id=tenant_id)
    # 1.5 minutes at 3.90, the tokens, and both voices: the same as one whole report costs.
    assert margin["cost_inr"] == Decimal("11.32")


async def test_a_late_report_of_a_clear_call_adds_no_voice(clean_prices: None) -> None:
    """Clear's voice is inside the minute, however much of it the report counts."""
    await _attest("pipecat", "studio", "3.90")
    tenant_id, call_id, ref = await _call_on("pipecat", "studio")
    first = _no_tokens(_snapshot("pipecat", ref, call_id, 65))
    assert await pipeline._meter(tenant_id, call_id, first) > 0
    more = first.model_copy(update={"tts_characters": 2000})
    assert await pipeline._meter(tenant_id, call_id, more) == 0


# --- the business's own phone, rung in our loop's place -------------------------------------


def _not_taken(ref: str, call_id: UUID, phone: PhoneLeg) -> ExecutionSnapshot:
    return _snapshot("pipecat", ref, call_id, 0).model_copy(
        update={
            "duration_s": None,
            "llm_usage": None,
            "billing": CallBilling(keys="llm", carrier_only=True, billed_seconds=phone.caller_s),
            "phone_leg": phone,
        }
    )


async def _our_cost(tenant_id: UUID) -> Decimal:
    async with tenant_session(tenant_id) as session:
        return Decimal((await margin_for_tenant(session, tenant_id=tenant_id))["cost_inr"])


async def test_a_phone_rung_for_a_caller_we_never_had_costs_both_legs(clean_prices: None) -> None:
    """95 seconds is two minutes in steps of 30 and 71 is one and a half."""
    await _attest("pipecat", "carrier", "0.38")
    tenant_id, call_id, ref = await _call_on("pipecat", "studio")
    snapshot = _not_taken(ref, call_id, PhoneLeg(caller_s=95, person_s=71))
    assert await pipeline._meter(tenant_id, call_id, snapshot) > 0
    assert await pipeline._meter(tenant_id, call_id, snapshot) == 0
    assert await _our_cost(tenant_id) == Decimal("1.33")
    assert await _debits(tenant_id) == 0 and await _unpriced_rows(tenant_id) == 0


async def test_a_phone_leg_nobody_told_us_of_is_not_priced_until_it_is(clean_prices: None) -> None:
    await _attest("pipecat", "carrier", "0.38")
    tenant_id, call_id, ref = await _call_on("pipecat", "studio")
    untold = _not_taken(ref, call_id, PhoneLeg(caller_s=95))
    assert await pipeline._meter(tenant_id, call_id, untold) > 0
    assert await _our_cost(tenant_id) == Decimal("0.76")
    assert await _unpriced_rows(tenant_id) == 1
    told = _not_taken(ref, call_id, PhoneLeg(caller_s=95, person_s=71))
    assert await pipeline._meter(tenant_id, call_id, told) == 1
    assert await pipeline._meter(tenant_id, call_id, told) == 0
    assert await _late_rows(tenant_id, call_id) == [("line_min", Decimal("1.5"), Decimal("0.38"))]
    assert await _our_cost(tenant_id) == Decimal("1.33") and await _debits(tenant_id) == 0


@pytest.mark.parametrize(
    ("caller_s", "before", "line_minutes"),
    [
        # 140 s on the line is 2.5 minutes, of which the agent's minute holds one.
        (140, None, "3"),
        # The caller's leg not told of yet: at least as long as the agent and the phone.
        (None, None, "3"),
        # Put through once before, 20 s: one more step of 30.
        (140, 20, "3.5"),
    ],
)
async def test_a_lost_caller_is_charged_for_the_agent_and_we_pay_both_lines(
    clean_prices: None, caller_s: int | None, before: int | None, line_minutes: str
) -> None:
    await _attest("pipecat", "studio", "3.90")
    await _attest("pipecat", "carrier", "0.38")
    tenant_id, call_id, ref = await _call_on("pipecat", "studio")
    leg = HandoffLeg(outcome="connected", raw_status="", duration_s=before, engine_left_after_s=42)
    snapshot = _no_tokens(_snapshot("pipecat", ref, call_id, 42)).model_copy(
        update={
            "phone_leg": PhoneLeg(caller_s=caller_s, person_s=90),
            "handoff": leg if before is not None else None,
        }
    )
    assert await pipeline._meter(tenant_id, call_id, snapshot) > 0
    rows = await _usage(tenant_id, call_id)
    assert rows["telephony_s"][0] == Decimal(42)
    meta = rows["platform_min"][2]
    assert Decimal(meta["billed_minutes"]) == 1
    assert Decimal(meta["line_minutes"]) == Decimal(line_minutes)
    assert await _unpriced_rows(tenant_id) == 0
