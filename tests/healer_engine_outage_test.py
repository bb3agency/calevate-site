"""Engine outages are kept per engine (D-1097): agents stay on the engine that made them, so
while a second engine still carries agents, one of the two can fail alone.

Pinned against a real database: an outage of an engine that is not selected is found and
holds only the agents on it; agents on a healthy engine are never held; the check that gives
the lines back reads the incident's own engine; with one engine nothing changed; and an
incident opened before outages carried their engine still resolves.

SHARED DATABASE DISCIPLINE: every organisation here is minted by this module and every
assertion is scoped to its own ids. Outage incidents are platform-wide by key, so each test
closes any open one before and after itself.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import acting_engine_name
from apps.api.engine.health import PlatformStatus
from apps.api.healer import incidents, protection
from apps.api.healer.incidents import Incident
from apps.workers import healer
from sqlalchemy import text
from tests.healer_flow_test import _org


async def _close_open_outages() -> None:
    async with untenanted_session() as session:
        await session.execute(
            text(
                "UPDATE heal_incidents SET state = 'resolved', resolved_at = now(), "
                "updated_at = now() WHERE playbook = 'engine_outage' AND resolved_at IS NULL"
            )
        )


@pytest.fixture(autouse=True)
async def _no_open_outage() -> AsyncIterator[None]:
    await _close_open_outages()
    yield
    await _close_open_outages()


async def _answering(prefix: str, ref: str) -> tuple[UUID, UUID]:
    """A client whose receptionist answers live through the engine agent `ref`."""
    tenant_id, agent_id, _ = await _org(prefix)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE agents SET status = 'live', direction = 'inbound', "
                "engine_agent_ref = :ref WHERE id = :a"
            ),
            {"ref": ref, "a": agent_id},
        )
    return tenant_id, agent_id


class _Holds:
    """Stands in for the vendor writes of a hold and a restore; records who was held, on
    which engine, and writes the client row a real hold writes."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tenants: list[UUID]) -> None:
        self.held: list[tuple[UUID, str]] = []
        self.restored: list[UUID] = []

        async def protect(
            session: Any, *, tenant_id: UUID, incident_id: UUID, agent_id: UUID, kind: Any, **_: Any
        ) -> None:
            await protection.client_incident(
                session,
                tenant_id=tenant_id,
                incident_id=incident_id,
                agent_id=agent_id,
                kind=kind,
            )
            self.held.append((agent_id, acting_engine_name()))

        async def restore(
            session: Any, *, tenant_id: UUID, incident_id: UUID, agent_id: UUID
        ) -> None:
            await session.execute(
                text(
                    "UPDATE heal_client_incidents SET state = 'resolved', resolved_at = now() "
                    "WHERE incident_id = :i AND agent_id = :a"
                ),
                {"i": incident_id, "a": agent_id},
            )
            self.restored.append(agent_id)

        async def platform_tenants() -> list[UUID]:
            return tenants

        monkeypatch.setattr(protection, "protect_agent", protect)
        monkeypatch.setattr(protection, "restore_agent", restore)
        monkeypatch.setattr(healer, "_platform_tenants", platform_tenants)


def _failures(monkeypatch: pytest.MonkeyPatch, by_engine: dict[str, int]) -> list[str]:
    asked: list[str] = []

    async def failures(_minutes: int, engine: str) -> int:
        asked.append(engine)
        return by_engine.get(engine, 0)

    monkeypatch.setattr(healer, "_engine_failures", failures)
    return asked


def _no_status(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    asked: list[str] = []

    async def status(engine: str) -> PlatformStatus | None:
        asked.append(engine)
        return None

    monkeypatch.setattr(healer, "platform_status", status)
    return asked


async def _open_outages() -> dict[str, Incident]:
    async with untenanted_session() as session:
        return await incidents.open_outages(session)


async def _advance_to_held(incident: Incident) -> Incident:
    async with untenanted_session() as session:
        assert await incidents.advance(
            session, incident, state="mitigated", next_in_s=0, outcome="held", attempted=True
        )
        after = await incidents.read_incident(session, incident.id)
    assert after is not None
    return after


async def _resolved(incident_id: UUID) -> bool:
    async with untenanted_session() as session:
        after = await incidents.read_incident(session, incident_id)
    return after is not None and after.state == "resolved"


async def test_the_failure_count_is_read_for_the_engine_asked_about() -> None:
    engine = "bolna"
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO platform_engine_health (engine, bucket_start, server_errors, "
                "unreachable) VALUES (:e, date_trunc('minute', now()), 3, 2) ON CONFLICT "
                "(engine, bucket_start) DO UPDATE SET server_errors = "
                "platform_engine_health.server_errors + 3, unreachable = "
                "platform_engine_health.unreachable + 2"
            ),
            {"e": engine},
        )
    assert await healer._engine_failures(healer.OUTAGE_WINDOW_MIN, engine) >= 5
    assert engine in await healer._watched_engines(())
    assert (await healer._watched_engines(()))[0] == healer.get_settings().engine


async def test_an_outage_of_an_engine_not_selected_holds_only_the_agents_on_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    on_bolna, bolna_agent = await _answering("eo-b", f"bolna:{uuid.uuid4().hex}")
    on_selected, selected_agent = await _answering("eo-s", f"agent_{uuid.uuid4().hex[:12]}")
    holds = _Holds(monkeypatch, [on_bolna, on_selected])
    _failures(monkeypatch, {"bolna": healer.OUTAGE_ENGINE_FAILURES})
    statuses = _no_status(monkeypatch)
    monkeypatch.setattr(healer, "alert", lambda *a, **k: None)

    # Bolna is watched because it is failing; nothing here routes an agent to it.
    await healer._detect_outage({"bolna": set()}, Counter())
    opened = await _open_outages()
    assert set(opened) == {"bolna"}, "the selected engine is healthy; only bolna's is open"
    assert opened["bolna"].dedupe_key == incidents.outage_key("bolna")
    assert "bolna" in statuses

    assert await protection.outage_covers(on_bolna, bolna_agent)
    assert not await protection.outage_covers(on_selected, selected_agent)

    await healer._engine_outage(opened["bolna"])
    assert holds.held == [(bolna_agent, "bolna")], "held on its own engine, and nobody else"

    # A second scoring finds it open and opens nothing more.
    await healer._detect_outage({"bolna": set()}, Counter())
    assert set(await _open_outages()) == {"bolna"}


async def test_the_lines_come_back_when_the_incidents_own_engine_is_quiet(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    on_bolna, bolna_agent = await _answering("eo-q", f"bolna:{uuid.uuid4().hex}")
    holds = _Holds(monkeypatch, [on_bolna])
    statuses = _no_status(monkeypatch)
    async with untenanted_session() as session:
        incident_id, _ = await incidents.open_incident(
            session,
            key=incidents.outage_key("bolna"),
            playbook=incidents.OUTAGE_PLAYBOOK,
            trigger_code="engine_platform_outage",
            scope="platform",
        )
        opened = await incidents.read_incident(session, incident_id)
    assert opened is not None
    await healer._engine_outage(opened)
    assert holds.held == [(bolna_agent, "bolna")]

    # The selected engine failing says nothing about bolna's lines: they come back.
    asked = _failures(monkeypatch, {healer.get_settings().engine: 50})
    async with untenanted_session() as session:
        held = await incidents.read_incident(session, incident_id)
    assert held is not None and held.last_outcome == "held"
    await healer._engine_outage(held)
    assert set(asked) == {"bolna"} and set(statuses) == {"bolna"}
    assert holds.restored == [bolna_agent]
    assert await _resolved(incident_id)


async def test_lines_stay_held_while_the_incidents_own_engine_still_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    on_bolna, _agent = await _answering("eo-f", f"bolna:{uuid.uuid4().hex}")
    holds = _Holds(monkeypatch, [on_bolna])
    _no_status(monkeypatch)
    _failures(monkeypatch, {"bolna": 1})
    async with untenanted_session() as session:
        incident_id, _ = await incidents.open_incident(
            session,
            key=incidents.outage_key("bolna"),
            playbook=incidents.OUTAGE_PLAYBOOK,
            trigger_code="engine_platform_outage",
            scope="platform",
        )
        opened = await incidents.read_incident(session, incident_id)
    assert opened is not None
    await healer._engine_outage(await _advance_to_held(opened))
    assert holds.restored == []
    assert not await _resolved(incident_id)


async def test_with_one_engine_every_line_is_held_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    selected = healer.get_settings().engine
    first, first_agent = await _answering("eo-1", f"agent_{uuid.uuid4().hex[:12]}")
    second, second_agent = await _answering("eo-2", f"agent_{uuid.uuid4().hex[:12]}")
    third = uuid.uuid4()
    holds = _Holds(monkeypatch, [first, second])
    _failures(monkeypatch, {})
    _no_status(monkeypatch)
    monkeypatch.setattr(healer, "alert", lambda *a, **k: None)

    await healer._detect_outage({selected: {first, second, third}}, Counter())
    opened = await _open_outages()
    assert set(opened) == {selected}
    await healer._engine_outage(opened[selected])
    assert sorted(holds.held) == sorted([(first_agent, selected), (second_agent, selected)])


async def test_an_incident_opened_before_engines_were_named_still_resolves(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_id = uuid.uuid4()
    switched = datetime(2001, 1, 2, tzinfo=UTC)
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO engine_switch_runs (id, from_engine, to_engine, status, "
                "finished_at, created_at, updated_at) VALUES (:id, 'thinnest', 'bolna', "
                "'done', :at, :at, :at)"
            ),
            {"id": run_id, "at": switched},
        )
        incident_id, _ = await incidents.open_incident(
            session,
            key=incidents.dedupe_key(incidents.OUTAGE_PLAYBOOK, "platform"),
            playbook=incidents.OUTAGE_PLAYBOOK,
            trigger_code="engine_platform_outage",
            scope="platform",
        )
        await session.execute(
            text("UPDATE heal_incidents SET opened_at = :at WHERE id = :id"),
            {"at": datetime(2001, 1, 1, tzinfo=UTC), "id": incident_id},
        )
        legacy = await incidents.read_incident(session, incident_id)
        assert legacy is not None
        # Opened before the switch: the engine selected then was the one switched away from.
        assert await incidents.outage_engine(session, legacy) == "thinnest"
        # Opened after it: the engine it switched to.
        later = await incidents.selected_engine_at(session, datetime(2001, 1, 3, tzinfo=UTC))
        assert later == "bolna"
    try:
        holds = _Holds(monkeypatch, [])
        _failures(monkeypatch, {"thinnest": healer.OUTAGE_ENGINE_FAILURES})
        _no_status(monkeypatch)
        monkeypatch.setattr(healer, "alert", lambda *a, **k: None)
        # Still the thinnest outage: a scoring that finds thinnest failing opens no second one.
        await healer._detect_outage({"thinnest": set()}, Counter())
        assert {e: i.id for e, i in (await _open_outages()).items()} == {"thinnest": incident_id}

        _failures(monkeypatch, {"bolna": 50})
        await healer._engine_outage(await _advance_to_held(legacy))
        assert holds.restored == []
        assert await _resolved(incident_id)
    finally:
        async with untenanted_session() as session:
            await session.execute(
                text("DELETE FROM engine_switch_runs WHERE id = :id"), {"id": run_id}
            )
