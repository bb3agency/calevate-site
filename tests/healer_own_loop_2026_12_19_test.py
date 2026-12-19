"""The healer on our own call loop with Plivo: every repair driven end to end through the real
publish, the real calls the loop opens and the real ledger, with only the phone company, the voice
companies and the loop's own server played by fakes.

SHARED DATABASE DISCIPLINE: every organisation is minted here and assertions are scoped to its ids.
Outages and our own call service's problems are platform-wide by key, so each test closes them.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Iterator
from dataclasses import replace
from datetime import timedelta
from typing import Any
from uuid import UUID

import httpx
import pytest
from apps.api.agents import prompts, speech_heal
from apps.api.agents import service as agents_service
from apps.api.agents.engine_settings import check_agent_settings
from apps.api.agents.publishing import engine_drift_for
from apps.api.agents.service import publish_agent
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import admin_session, tenant_session, untenanted_session
from apps.api.engine import reset_engine_cache
from apps.api.engine import voice_records as records
from apps.api.engine.catalogue import PreviewAudio
from apps.api.engine.pipecat import PipecatEngine
from apps.api.engine.vendor_http import EngineRejectedError
from apps.api.healer import health, incidents, ledger, playbooks, protection
from apps.api.healer import voice as voices
from apps.api.healer.incidents import Incident
from apps.api.worker import voice_service as service
from apps.workers import healer, voice_fallback, voice_loop_watch
from apps.workers.engine_signals import record_call_problem
from sqlalchemy import text
from tests.hosted_voice_fakes import CatalogueRows
from tests.own_call_loop_test import (
    STAFF,
    Place,
    carrier,
    loop,
    place,
    report,
    rings,
)
from tests.own_key_engine_money_test import _attest, clean_prices
from tests.own_loop_fakes import FakeCarrier, loop_says
from whyb_shared.engine import TRUTHFUL_ANSWER_MARKER

__all__ = ["carrier", "clean_prices", "loop", "place"]


@pytest.fixture(autouse=True)
def _our_loop_selected(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    cfg = get_settings()
    monkeypatch.setattr(cfg, "engine", "pipecat")
    monkeypatch.setattr(cfg, "engine_actions_base_url", "https://api.example.test")
    monkeypatch.setattr(cfg, "healer_enabled", True)
    monkeypatch.setattr(cfg, "healer_paused_playbooks", "")
    monkeypatch.setattr(cfg, "healer_shadow_playbooks", "")
    monkeypatch.setattr(cfg, "healer_action_breaker_count", 10_000)
    reset_engine_cache()
    yield
    reset_engine_cache()


async def _publish(place: Place) -> None:
    async with tenant_session(place.tenant) as session:
        await publish_agent(session, tenant_id=place.tenant, agent_id=place.agent)


@pytest.fixture
async def shelf() -> AsyncIterator[CatalogueRows]:
    """The client's voice list."""
    rows = CatalogueRows()
    yield rows
    await rows.cleanup()


@pytest.fixture
async def live(
    place: Place, shelf: CatalogueRows, clean_prices: None, monkeypatch: pytest.MonkeyPatch
) -> Place:
    """The place's agent as a client has it: its own voice and script, published on our loop."""
    monkeypatch.setattr(agents_service, "refuse_unofferable_own_model", lambda _model: None)
    await _attest("pipecat", "studio", "3.90")
    await _attest("pipecat", "byok_llm_voice", "3.90")
    await _attest("pipecat", "carrier", "0.38")
    async with tenant_session(place.tenant) as session:
        await session.execute(
            text("UPDATE agents SET engine_voice_id = :v, direction = 'inbound' WHERE id = :a"),
            {"v": await shelf.add("engine", accent="te-IN"), "a": place.agent},
        )
        await prompts.write_prompt_version(
            session,
            tenant_id=place.tenant,
            agent_id=place.agent,
            body="[IDENTITY]\nYou are the receptionist for Own Loop Stores.\n",
            notes=None,
            created_by=None,
        )
    await _publish(place)
    async with tenant_session(place.tenant) as session:
        row = (
            await session.execute(
                text(
                    "SELECT engine_agent_ref, live_verify_state, status FROM agents WHERE id = :a"
                ),
                {"a": place.agent},
            )
        ).one()
    assert (row[1], row[2]) == ("applied", "live")
    return replace(place, ref=str(row[0]))


# --- what a tick sees ------------------------------------------------------------------------


async def _read(incident_id: UUID) -> Incident:
    async with untenanted_session() as session:
        found = await incidents.read_incident(session, incident_id)
    assert found is not None
    return found


async def _opened(playbook: str, place: Place, *, trigger: str) -> Incident:
    async with untenanted_session() as session:
        incident_id, _ = await incidents.open_incident(
            session,
            key=incidents.dedupe_key(playbook, place.agent),
            playbook=playbook,
            trigger_code=trigger,
            scope="agent",
            tenant_id=place.tenant,
            agent_id=place.agent,
        )
    return await _read(incident_id)


async def _calls(place: Place, n: int, *, status: str = "failed", seconds: int = 0) -> None:
    async with tenant_session(place.tenant) as session:
        for _ in range(n):
            await session.execute(
                text(
                    "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, "
                    "status, duration_s, created_at, updated_at) VALUES (:i, :t, :a, :e, "
                    "'inbound', :s, :d, now(), now())"
                ),
                {
                    "i": uuid7(),
                    "t": place.tenant,
                    "a": place.agent,
                    "e": f"pipecat:{place.tenant}:{uuid.uuid4()}",
                    "s": status,
                    "d": seconds,
                },
            )


async def _campaign(place: Place) -> UUID:
    campaign_id = uuid7()
    async with tenant_session(place.tenant) as session:
        await session.execute(
            text(
                "INSERT INTO campaigns (id, tenant_id, agent_id, name, status, classification, "
                "created_at, updated_at) VALUES (:c, :t, :a, 'Diwali', 'running', "
                "'transactional', now(), now())"
            ),
            {"c": campaign_id, "t": place.tenant, "a": place.agent},
        )
    return campaign_id


async def _campaign_status(place: Place, campaign_id: UUID) -> str:
    async with tenant_session(place.tenant) as session:
        return str(
            (
                await session.execute(
                    text("SELECT status FROM campaigns WHERE id = :c"), {"c": campaign_id}
                )
            ).scalar_one()
        )


async def _steps(incident: Incident) -> list[tuple[str, str]]:
    async with untenanted_session() as session:
        rows = await ledger.list_actions(session, incident_id=incident.id, limit=50)
    return [(r.step, r.outcome) for r in reversed(rows)]


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> dict[str, timedelta]:
    """How far ahead the healer's clock is of the rows it reads."""
    ahead = {"by": timedelta(0)}
    real = healer._now
    monkeypatch.setattr(healer, "_now", lambda: real() + ahead["by"])
    return ahead


@pytest.fixture
def paged(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    codes: list[str] = []
    for module in (healer, voice_fallback, voice_loop_watch):
        monkeypatch.setattr(module, "alert", lambda _stage, code, **_: codes.append(code))
    return codes


async def _engine_quiet(*, failures: int = 0) -> None:
    async with untenanted_session() as session:
        await session.execute(text("DELETE FROM platform_engine_health WHERE engine = 'pipecat'"))
        if failures:
            await session.execute(
                text(
                    "INSERT INTO platform_engine_health (engine, bucket_start, server_errors, "
                    "unreachable) VALUES ('pipecat', date_trunc('minute', now()), 0, :n)"
                ),
                {"n": failures},
            )


@pytest.fixture(autouse=True)
async def _platform_rows() -> AsyncIterator[None]:
    async def clean() -> None:
        await _engine_quiet()
        async with untenanted_session() as session:
            await session.execute(
                text(
                    "UPDATE heal_incidents SET state = 'resolved', resolved_at = now() WHERE "
                    "resolved_at IS NULL AND playbook = 'engine_outage'"
                )
            )

    await clean()
    yield
    await clean()


# --- line protection -------------------------------------------------------------------------


async def _break_and_hold(live: Place) -> Incident:
    incident = await _opened("line_protection", live, trigger=playbooks.AGENT_LINE_BROKEN)
    await healer._line_protection(incident)
    incident = await _read(incident.id)
    assert incident.last_outcome == "repaired"
    await _calls(live, health.BROKEN_MIN_CALLS)
    await healer._line_protection(incident)
    return await _read(incident.id)


async def test_a_broken_line_rings_the_clients_phone_through_plivo_and_comes_back(
    live: Place,
    loop: httpx.AsyncClient,
    carrier: FakeCarrier,
    clock: dict[str, timedelta],
    paged: list[str],
) -> None:
    campaign = await _campaign(live)
    async with tenant_session(live.tenant) as session:
        await protection.set_fallback_phone(
            session, tenant_id=live.tenant, user_id=None, phone_e164=STAFF
        )
    incident = await _break_and_hold(live)
    assert incident.last_outcome == "held:forwarded"
    assert await _campaign_status(live, campaign) == "paused"

    # The next caller is moved to the client's phone by Plivo, not by the broken agent.
    opened = await rings(loop, live.e164)
    await asyncio.gather(*service._FORWARDING)
    assert [(h["to"], h["from"]) for h in carrier.handed_over] == [(STAFF, live.e164)]
    assert TRUTHFUL_ANSWER_MARKER in opened["system_prompt"]

    # Not given back while our loop is failing calls, however clean the agent reads.
    clock["by"] = healer.MIN_HOLD + timedelta(minutes=1)
    await _engine_quiet(failures=1)
    await healer._line_protection(incident)
    incident = await _read(incident.id)
    assert incident.last_outcome == "held:forwarded"

    await _engine_quiet()
    await healer._line_protection(incident)
    incident = await _read(incident.id)
    assert incident.last_outcome == "probation"
    held = await records.read_agent(live.ref)
    assert held.override is None and held.forward is None
    assert await _campaign_status(live, campaign) == "running"
    carrier.handed_over.clear()
    await rings(loop, live.e164)
    await asyncio.gather(*service._FORWARDING)
    assert carrier.handed_over == [], "the agent answers its own callers again"

    # It breaks again inside the watch: held, paged, and left to a person.
    await _calls(live, health.BROKEN_MIN_CALLS)
    await healer._line_protection(incident)
    incident = await _read(incident.id)
    assert (incident.state, incident.last_outcome) == ("escalated", "held_for_person")
    assert "healer_line_relapsed" in paged
    assert (await records.read_agent(live.ref)).forward is not None
    assert await _steps(incident) == [
        ("act", "ok"),
        ("protect", "ok"),
        ("verify", "failed"),
        ("verify", "ok"),
        ("restore", "ok"),
        ("protect", "ok"),
    ]

    await healer.restore_by_person(incident, actor_type="admin", actor_id=None)
    assert (await records.read_agent(live.ref)).override is None


async def test_with_no_phone_callers_hear_the_polite_line_and_the_agent_comes_back(
    live: Place,
    loop: httpx.AsyncClient,
    carrier: FakeCarrier,
    clock: dict[str, timedelta],
    paged: list[str],
) -> None:
    said = (await rings(loop, live.e164))["first_words"]
    incident = await _break_and_hold(live)
    assert incident.last_outcome == "held:paused"
    opened = await rings(loop, live.e164)
    assert opened["first_words"] != said
    assert opened["tools"] == [] and opened["hand_over"] is None
    assert TRUTHFUL_ANSWER_MARKER in opened["system_prompt"]
    assert carrier.handed_over == []

    clock["by"] = healer.MIN_HOLD + timedelta(minutes=1)
    await healer._line_protection(incident)
    assert (await rings(loop, live.e164))["first_words"] == said

    # Two quiet hours on, it closes.
    incident = await _read(incident.id)
    clock["by"] = healer.PROBATION + timedelta(minutes=1)
    await healer._line_protection(incident)
    assert (await _read(incident.id)).state == "resolved"


async def test_a_held_lines_own_calls_do_not_read_as_a_broken_agent(live: Place) -> None:
    start = health.window_start(healer._now())
    async with tenant_session(live.tenant) as session:
        await session.execute(
            text(
                "UPDATE agents SET inbound_silence_reason = 'credits', inbound_silenced_at = "
                "now() - interval '1 minute' WHERE id = :a"
            ),
            {"a": live.agent},
        )
    await _calls(live, 6, status="completed", seconds=4)

    async def counted() -> list[int]:
        async with tenant_session(live.tenant) as session:
            found = await health.count_between(
                session, start=start - health.WINDOW, end=start + health.WINDOW * 2
            )
        return [c.calls for c in found]

    assert await counted() == [], "callers heard the credit line, not the agent"
    async with tenant_session(live.tenant) as session:
        await session.execute(
            text(
                "UPDATE agents SET inbound_silence_reason = NULL, inbound_silenced_at = NULL "
                "WHERE id = :a"
            ),
            {"a": live.agent},
        )
    assert await counted() == [6]
    # A hold that has ended still explains the calls that came during it.
    incident = await _opened("line_protection", live, trigger=playbooks.AGENT_LINE_BROKEN)
    async with tenant_session(live.tenant) as session:
        row = await protection.client_incident(
            session,
            tenant_id=live.tenant,
            incident_id=incident.id,
            agent_id=live.agent,
            kind="line_protected",
        )
        await session.execute(
            text(
                "UPDATE heal_client_incidents SET protection = 'paused', state = 'resolved', "
                "protected_at = now() - interval '1 hour', resolved_at = now() WHERE id = :i"
            ),
            {"i": row},
        )
    assert await counted() == []


# --- our loop's own outage -------------------------------------------------------------------


@pytest.fixture
def standing(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """How our loop stands, for the watch that reads it."""
    now: dict[str, Any] = {"standing": "down"}

    async def take(cfg: Any) -> Any:
        return await loop_says(now["standing"])(cfg)

    monkeypatch.setattr(voice_loop_watch, "take_reading", take)
    monkeypatch.setattr(voice_loop_watch, "AGAIN_S", 0)
    return now


async def test_a_loop_that_is_down_opens_the_outage_and_holds_until_it_answers(
    live: Place,
    monkeypatch: pytest.MonkeyPatch,
    standing: dict[str, Any],
    paged: list[str],
) -> None:
    campaign = await _campaign(live)

    async def ours() -> list[UUID]:
        return [live.tenant]

    monkeypatch.setattr(healer, "_platform_tenants", ours)
    for _ in range(healer.OUTAGE_ENGINE_FAILURES - 1):
        assert await voice_loop_watch.read_voice_loop({}) == "down"
    await healer._detect_outage({}, Counter())
    async with untenanted_session() as session:
        assert "pipecat" not in await incidents.open_outages(session)
    await voice_loop_watch.read_voice_loop({})
    await healer._detect_outage({}, Counter())
    async with untenanted_session() as session:
        incident = (await incidents.open_outages(session))["pipecat"]
    assert incident.public and "engine_platform_outage" in paged

    await healer._engine_outage(incident)
    assert (await records.read_agent(live.ref)).override is not None
    assert await _campaign_status(live, campaign) == "paused"

    # Still down: every look at it is a failure, so nothing is given back.
    await _engine_quiet()
    await voice_loop_watch.read_voice_loop({})
    await healer._engine_outage(await _read(incident.id))
    assert (await _read(incident.id)).last_outcome == "held"
    assert (await records.read_agent(live.ref)).override is not None

    standing["standing"] = "takes_calls"
    await _engine_quiet()
    await voice_loop_watch.read_voice_loop({})
    await healer._engine_outage(await _read(incident.id))
    assert (await _read(incident.id)).state == "resolved"
    assert (await records.read_agent(live.ref)).override is None
    assert await _campaign_status(live, campaign) == "running"


async def test_a_loop_with_nobody_on_it_or_no_address_is_no_outage(
    live: Place, monkeypatch: pytest.MonkeyPatch, standing: dict[str, Any]
) -> None:
    async def nobody() -> bool:
        return False

    with monkeypatch.context() as patched:
        patched.setattr(voice_loop_watch, "_carries_agents", nobody)
        await voice_loop_watch.read_voice_loop({})
    monkeypatch.setattr(get_settings(), "voice_worker_stream_url", None)
    await voice_loop_watch.read_voice_loop({})
    assert await healer._engine_failures(healer.OUTAGE_WINDOW_MIN, "pipecat") == 0


async def test_a_call_our_keys_could_not_carry_counts_against_the_loop(
    live: Place, loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "gemini_api_key", "")
    assert (await rings(loop, live.e164))["reason"] == "not_set_up"
    assert await healer._engine_failures(healer.QUIET_MINUTES, "pipecat") == 1
    # A company failing on a finished call counts once, however often the call is read again.
    for kind in ("own_key_failed", "own_key_failed", "slow_reply"):
        await record_call_problem(
            live.tenant, live.agent, engine_call_id="pipecat:x", kind=kind, at=None
        )
    assert await healer._engine_failures(healer.QUIET_MINUTES, "pipecat") == 2


async def test_an_agent_left_on_the_retired_engine_is_on_no_engine(live: Place) -> None:
    async def engines() -> frozenset[str]:
        async with tenant_session(live.tenant) as session:
            return (await protection.agent_engines(session, [live.agent]))[live.agent]

    async def holds(ref: str | None) -> None:
        async with tenant_session(live.tenant) as session:
            await session.execute(
                text("UPDATE agents SET engine_agent_ref = :r WHERE id = :a"),
                {"r": ref, "a": live.agent},
            )

    assert await engines() == {"pipecat"}
    await holds(f"agent_{uuid.uuid4().hex[:12]}")
    assert await engines() == frozenset()
    async with tenant_session(live.tenant) as session:
        assert live.agent not in await protection.live_answering_agents(session, engine="pipecat")
    await holds(None)
    assert await engines() == {"pipecat"}


# --- the agent settings check, and agent repair ----------------------------------------------


async def test_settings_moved_on_the_agents_record_are_put_back(live: Place) -> None:
    async def check() -> Any:
        return await check_agent_settings(
            tenant_id=live.tenant, agent_id=live.agent, engine_agent_ref=live.ref
        )

    clean = await check()
    assert clean is not None and clean.drifted == (), "a publish and the check agree"
    before = (await records.read_agent(live.ref)).config

    def moved(cfg: Any) -> Any:
        return cfg.model_copy(update={"max_call_duration_s": 30, "engine_voice_id": "sarvam-v3-x"})

    await records.change_config(live.ref, moved)
    found = await check()
    assert found is not None and found.repaired
    assert set(found.drifted) == {"voice", "max_call_seconds"}
    assert (await records.read_agent(live.ref)).config == before

    # Through the healer's own step, and never over a line it holds.
    await records.change_config(live.ref, moved)
    assert "settings=repaired" in await healer.repair_agent_plumbing(live.tenant, live.agent)
    async with tenant_session(live.tenant) as session:
        incident = await _opened("line_protection", live, trigger=playbooks.AGENT_LINE_BROKEN)
        await protection.protect_agent(
            session, tenant_id=live.tenant, incident_id=incident.id, agent_id=live.agent
        )
    assert await check() is None


async def test_putting_settings_back_leaves_a_stopped_agent_stopped(live: Place) -> None:
    engine = PipecatEngine()
    cfg = (await records.read_agent(live.ref)).config
    await engine.override_call_script(live.ref, opening_line="Sorry.", system_prompt="Stop.")
    await records.change_config(
        live.ref, lambda held: held.model_copy(update={"turn_silence_ms": 900})
    )
    assert await engine.settings_drift(live.ref, cfg) == ["turn_silence"]
    await engine.repair_settings(live.ref, cfg, ["turn_silence"])
    held = await records.read_agent(live.ref)
    assert held.config.turn_silence_ms == cfg.turn_silence_ms
    assert held.override == ("Sorry.", "Stop.")
    with pytest.raises(ProblemError):
        await records.change_config("pipecat:nobody", lambda held: held)
    with pytest.raises(ProblemError):
        await records.change_config(f"pipecat:{live.tenant}:{uuid.uuid4()}", lambda held: held)


# --- speech habits ---------------------------------------------------------------------------


async def test_a_speech_habit_block_reaches_the_next_calls_instructions(
    live: Place, loop: httpx.AsyncClient
) -> None:
    block = "Never begin two replies with the word Certainly."
    async with tenant_session(live.tenant) as session:
        heal_id = await speech_heal.apply_block(
            session,
            tenant_id=live.tenant,
            agent_id=live.agent,
            kinds=["same_opening"],
            habits=speech_heal.Habits(),
            block=block,
            baseline=speech_heal.Tally(),
            previous_id=None,
        )
    assert heal_id is not None
    await _publish(live)
    assert block in (await rings(loop, live.e164))["system_prompt"]
    async with tenant_session(live.tenant) as session:
        await session.execute(
            text(
                "UPDATE agent_speech_heals SET state = 'rolled_back', settled_at = now(), "
                "ended_because = 'came_back' WHERE id = :i"
            ),
            {"i": heal_id},
        )
    await _publish(live)
    assert block not in (await rings(loop, live.e164))["system_prompt"]
    drift = await engine_drift_for(tenant_id=live.tenant, agent_id=live.agent)
    assert drift.truthful_answer_applied is True


# --- voice fallback --------------------------------------------------------------------------


class _Companies:
    """The two voice companies, as our keys meet them."""

    def __init__(self) -> None:
        self.down: dict[str, Exception] = {}
        self.asked: list[str] = []

    async def speak(self, *, voice_id: str, **_: Any) -> PreviewAudio:
        rung = (
            "clear"
            if voice_id.startswith("sarvam-")
            else "gnani"
            if voice_id.startswith("gnani-")
            else "studio"
        )
        self.asked.append(rung)
        if rung in self.down:
            raise self.down[rung]
        return PreviewAudio(data=b"ID3", content_type="audio/mpeg")


@pytest.fixture
async def two_voices(
    live: Place, shelf: CatalogueRows, monkeypatch: pytest.MonkeyPatch
) -> tuple[Place, str, str, _Companies]:
    """A Clear and a Studio voice on the client's picker, and the agent on the Clear one."""
    from apps.api.engine.voice_provider_status import VoiceProviderStatus

    companies = _Companies()

    async def up(*_: Any, **__: Any) -> VoiceProviderStatus:
        return VoiceProviderStatus(reachable=True, operational=True, indicator="none")

    clear, studio = shelf.ids[0], await shelf.add("byok", accent="te")
    cfg = get_settings()
    monkeypatch.setattr(PipecatEngine, "preview_own_key_voice", companies.speak)
    monkeypatch.setattr(voice_fallback, "own_voice_provider_status", up)
    monkeypatch.setattr(voices, "tts_price_is_billable", lambda _provider: True)
    monkeypatch.setattr(cfg, "healer_voice_breaker_agents", 1000)
    monkeypatch.setattr(cfg, "healer_voice_restore_probes", 2)
    return live, clear, studio, companies


async def _voice_incident(place: Place) -> Incident:
    async with untenanted_session() as session:
        found = await incidents.open_for(session, voice_fallback.dedupe_key(place.agent))
    assert found is not None
    return found


async def _switched_ago(place: Place, by: timedelta) -> None:
    """The switch and everything callers heard before it age together."""
    async with tenant_session(place.tenant) as session:
        await session.execute(
            text(
                "UPDATE call_engine_signals SET occurred_at = now() - CAST(:by AS interval) - "
                "interval '1 minute', created_at = created_at - :by WHERE agent_id = :a"
            ),
            {"by": by, "a": place.agent},
        )
        await session.execute(
            text("UPDATE calls SET started_at = started_at - :by, created_at = created_at - :by"),
            {"by": by},
        )
        await session.execute(
            text(
                "UPDATE agent_voice_switches SET switched_at = switched_at - :by, "
                "restored_at = restored_at - :by WHERE agent_id = :a"
            ),
            {"by": by, "a": place.agent},
        )


async def test_a_failed_clear_voice_is_answered_on_studio_and_given_back_when_it_speaks(
    two_voices: tuple[Place, str, str, _Companies], loop: httpx.AsyncClient, paged: list[str]
) -> None:
    live, _clear, _studio, companies = two_voices
    opened = await rings(loop, live.e164)
    assert opened["speaking"]["provider"] == "sarvam"

    # What the loop says of the call it failed on is what opens the repair.
    handle = opened["engine_call_id"]
    await report(loop, handle, failed_provider="speaking", end_reason="provider_failed")
    snapshot = await PipecatEngine().get_execution(handle)
    assert snapshot.problem == "voice_failed"
    companies.down["clear"] = EngineRejectedError(status=503)
    await record_call_problem(
        live.tenant, live.agent, engine_call_id=handle, kind=snapshot.problem, at=None
    )
    await voice_fallback.voice_fallback(await _voice_incident(live))
    incident = await _voice_incident(live)
    assert incident.last_outcome == "voice_switched"
    assert voice_fallback.PROBE_FAILED in paged and voice_fallback.SWITCHED in paged
    assert (await rings(loop, live.e164))["speaking"]["provider"] == "cartesia"

    # Long enough on the backup, and still failing its probe: it stays.
    await _switched_ago(live, timedelta(hours=3))
    await voice_fallback.voice_fallback(incident)
    assert (await rings(loop, live.e164))["speaking"]["provider"] == "cartesia"
    companies.down.clear()
    for _ in range(2):
        await voice_fallback.voice_fallback(await _voice_incident(live))
    incident = await _voice_incident(live)
    assert incident.last_outcome == "voice_probation"
    assert (await rings(loop, live.e164))["speaking"]["provider"] == "sarvam"

    # It fails again inside the watch: the backup is back, held, and a person is paged.
    await record_call_problem(
        live.tenant, live.agent, engine_call_id="pipecat:again", kind="voice_failed", at=None
    )
    await voice_fallback.voice_fallback(incident)
    incident = await _voice_incident(live)
    assert incident.state == "escalated" and voice_fallback.RELAPSED in paged
    assert (await rings(loop, live.e164))["speaking"]["provider"] == "cartesia"


async def test_a_failed_studio_voice_is_answered_on_clear(
    two_voices: tuple[Place, str, str, _Companies], loop: httpx.AsyncClient, paged: list[str]
) -> None:
    live, _clear, studio, companies = two_voices
    async with tenant_session(live.tenant) as session:
        await session.execute(
            text("UPDATE agents SET engine_voice_id = :v WHERE id = :a"),
            {"v": studio, "a": live.agent},
        )
    await _publish(live)
    assert (await rings(loop, live.e164))["speaking"]["provider"] == "cartesia"
    companies.down["studio"] = EngineRejectedError(status=401)
    await record_call_problem(
        live.tenant, live.agent, engine_call_id="pipecat:s", kind="voice_failed", at=None
    )
    await voice_fallback.voice_fallback(await _voice_incident(live))
    assert (await _voice_incident(live)).last_outcome == "voice_switched"
    assert (await rings(loop, live.e164))["speaking"]["provider"] == "sarvam"


@pytest.mark.parametrize("why", ["refused", "unsaved"])
async def test_a_refused_key_that_also_hears_callers_is_handed_over_not_switched(
    two_voices: tuple[Place, str, str, _Companies],
    monkeypatch: pytest.MonkeyPatch,
    paged: list[str],
    why: str,
) -> None:
    live, clear, _studio, companies = two_voices
    if why == "refused":
        companies.down["clear"] = EngineRejectedError(status=403)
    else:
        monkeypatch.setattr(get_settings(), "sarvam_voice_api_key", "")
    await record_call_problem(
        live.tenant, live.agent, engine_call_id="pipecat:k", kind="voice_failed", at=None
    )
    await voice_fallback.voice_fallback(await _voice_incident(live))
    incident = await _voice_incident(live)
    assert incident.state == "escalated" and voice_fallback.NO_FALLBACK in paged
    async with tenant_session(live.tenant) as session:
        agent = await voices.agent_voice(session, live.agent)
    assert agent is not None and agent.voice_id == clear


@pytest.mark.parametrize("allowed", [True, False])
async def test_a_failed_gnani_voice_is_moved_off_the_company_callers_heard(
    two_voices: tuple[Place, str, str, _Companies],
    shelf: CatalogueRows,
    loop: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    paged: list[str],
    allowed: bool,
) -> None:
    """A refused Gnani key is put right by a Sarvam voice, which costs the client nothing more than
    a Studio one would, because Sarvam still hears. An account that may not use Gnani was hearing
    Sarvam's stand-in, so it is Sarvam that failed and Gnani is sent none of its words."""
    live, clear, studio, companies = two_voices
    gnani = await shelf.add("engine", vendor_id="gnani-v3-lakshmi", accent="te")
    async with admin_session() as session:
        await session.execute(
            text("UPDATE platform_voice_catalog SET provider = 'gnani' WHERE voice_id = :v"),
            {"v": gnani},
        )
    async with tenant_session(live.tenant) as session:
        await session.execute(
            text("UPDATE agents SET engine_voice_id = :v WHERE id = :a"),
            {"v": gnani, "a": live.agent},
        )
        agent = await voices.agent_voice(session, live.agent)
    assert agent is not None
    monkeypatch.setattr(get_settings(), "gnani_api_key", "gn-test")
    companies.down["gnani"] = EngineRejectedError(status=401)
    if allowed:
        monkeypatch.setattr(get_settings(), "gnani_test_tenant_ids", str(live.tenant))
    probe = await voices.probe_voice(gnani, agent)
    assert probe.account_refused is allowed and not voices.hears_callers(gnani)
    await record_call_problem(
        live.tenant, live.agent, engine_call_id="pipecat:g", kind="voice_failed", at=None
    )
    await voice_fallback.voice_fallback(await _voice_incident(live))
    assert (await _voice_incident(live)).last_outcome == "voice_switched"
    async with tenant_session(live.tenant) as session:
        moved = await voices.agent_voice(session, live.agent)
    assert moved is not None and moved.voice_id == (clear if allowed else studio)
    assert ("gnani" in companies.asked) is allowed
    heard = (await rings(loop, live.e164))["speaking"]["provider"]
    assert heard == ("sarvam" if allowed else "cartesia")


async def test_a_voice_of_the_retired_engine_cannot_be_asked(live: Place) -> None:
    async with tenant_session(live.tenant) as session:
        agent = await voices.agent_voice(session, live.agent)
    assert agent is not None
    for voice in ("engine:old-voice", "not-a-voice"):
        probe = await voices.probe_voice(voice, agent)
        assert (probe.ok, probe.why) == (False, "not_a_voice_we_can_ask")
