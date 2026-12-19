"""How a healer incident ends, waits and reaches a person (D-1135), against a real database.

What the founder saw on 19 Dec 2026: thirteen mistakes handed to him and one held line probed
every fifteen minutes, all of them from calls of an engine that no longer exists. These tests
hold the healer to closing what can no longer happen (and never as repaired), to saying what it
waits for, to one open item per agent and mistake, and to one email for what stays open.

SHARED DATABASE DISCIPLINE: every organisation is minted here and every assertion is scoped to
its own ids. A handle with no engine name belongs to a retired engine only where a real engine
is selected, so those tests select Bolna; no vendor is asked anything.
"""

from __future__ import annotations

import importlib.util
import uuid
from collections import Counter
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from apps.api.agents import call_mistakes
from apps.api.agents import service as agents_service
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.healer import incidents, ledger, notices, protection
from apps.api.healer.incidents import Incident
from apps.workers import healer, mistake_fix, speech_heal
from arq import Retry
from sqlalchemy import create_engine, text
from tests.healer_call_mistake_fix_2026_11_12_test import (
    FIXED,
    KIND,
    _agent,
    _campaign,
    _fix,
    _line,
    _repair_queued,
    _script,
    _step,
)
from tests.healer_flow_test import _published, _reason

pytestmark = [pytest.mark.rls]


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "healer_enabled", True)
    monkeypatch.setattr(settings, "healer_paused_playbooks", "")
    monkeypatch.setattr(settings, "healer_shadow_playbooks", "")
    monkeypatch.setattr(settings, "healer_overdue_hours", 24)
    # The breaker counts the whole shared database's actions.
    monkeypatch.setattr(settings, "healer_action_breaker_count", 10000)
    monkeypatch.setattr(settings, "healer_waiting_recheck_minutes", 360)


@pytest.fixture(autouse=True)
async def _leave_nothing_due() -> AsyncIterator[None]:
    """A tick claims the oldest due incidents first, so ones left due here would fill the
    batch of a later test that drives a real tick."""
    started = datetime.now(UTC)
    yield
    async with untenanted_session() as session:
        await session.execute(
            text(
                "UPDATE heal_incidents SET next_attempt_at = now() + interval '30 days' "
                "WHERE created_at >= :s AND resolved_at IS NULL"
            ),
            {"s": started},
        )


@pytest.fixture
def on_bolna(monkeypatch: pytest.MonkeyPatch) -> None:
    """A real engine selected, so an unnamed handle is a retired engine's."""
    monkeypatch.setattr(get_settings(), "engine", "bolna")


async def _open(
    tenant_id: UUID | None,
    agent_id: UUID | None,
    *,
    playbook: str = "line_protection",
    code: str = "agent_line_broken",
    state: str = "mitigated",
    outcome: str | None = None,
    ago: timedelta = timedelta(0),
) -> Incident:
    async with untenanted_session() as session:
        incident_id, _ = await incidents.open_incident(
            session,
            key=incidents.dedupe_key(playbook, agent_id or uuid.uuid4()),
            playbook=playbook,
            trigger_code=code,
            scope="agent",
            tenant_id=tenant_id,
            agent_id=agent_id,
        )
        await session.execute(
            text(
                "UPDATE heal_incidents SET state = :s, last_outcome = :o, opened_at = now() - "
                "CAST(:ago AS interval), updated_at = now() - CAST(:ago AS interval) WHERE id = :i"
            ),
            {"s": state, "o": outcome, "ago": ago, "i": incident_id},
        )
    return await _read(incident_id)


async def _read(incident_id: UUID) -> Incident:
    async with untenanted_session() as session:
        found = await incidents.read_incident(session, incident_id)
    assert found is not None
    return found


async def _rows(incident_id: UUID) -> list[tuple[str, str, str | None]]:
    async with untenanted_session() as session:
        rows = await ledger.list_actions(session, incident_id=incident_id, limit=50)
    return [(r.step, r.outcome, r.detail) for r in reversed(rows)]


async def _looked_at(incident_id: UUID, ago: timedelta) -> None:
    async with untenanted_session() as session:
        await session.execute(
            text(
                "UPDATE heal_incidents SET updated_at = now() - CAST(:ago AS interval) "
                "WHERE id = :i"
            ),
            {"ago": ago, "i": incident_id},
        )


async def _unchanged_for(tenant_id: UUID, ago: timedelta) -> None:
    """Nothing of this client's agents, lines or campaigns changed inside `ago`."""
    async with tenant_session(tenant_id) as session:
        for table in ("agents", "inbound_lines", "campaigns"):
            await session.execute(
                text(f"UPDATE {table} SET updated_at = now() - CAST(:ago AS interval)"),
                {"ago": ago},
            )


async def _call(
    tenant_id: UUID,
    agent_id: UUID,
    ref: str,
    *,
    line_id: UUID | None = None,
    kind: str | None = None,
    ago: timedelta = timedelta(minutes=5),
) -> None:
    """A real call on the engine `ref` names, showing `kind` when one is given."""
    call_id = uuid7()
    started = datetime.now(UTC) - ago
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, status, "
                "duration_s, started_at, inbound_line_id, created_at, updated_at) VALUES (:id, "
                ":t, :a, :e, 'inbound', 'failed', 3, :s, :line, :s, :s)"
            ),
            {
                "id": call_id,
                "t": tenant_id,
                "a": agent_id,
                "e": f"{ref}{call_id.hex}",
                "s": started,
                "line": line_id,
            },
        )
    if kind is not None:
        await call_mistakes.record_call_mistakes(
            tenant_id=tenant_id,
            agent_id=agent_id,
            call_id=call_id,
            call_started_at=started,
            found={kind: 0},
        )


async def _hold(tenant_id: UUID, agent_id: UUID, incident: Incident, *, ref: str | None) -> UUID:
    """The line as the healer left it: silenced, its campaign paused, the owner told."""
    campaign_id = uuid7()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE agents SET engine_agent_ref = :r, inbound_silenced_at = now(), "
                "inbound_silence_reason = 'healer' WHERE id = :a"
            ),
            {"a": agent_id, "r": ref},
        )
        await session.execute(
            text(
                "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification, status, "
                "concurrency, launched_at, paused_by_heal_id, created_at, updated_at) VALUES "
                "(:id, :t, :a, 'Renewals', 'service', 'paused', 1, now(), :i, now(), now())"
            ),
            {"id": campaign_id, "t": tenant_id, "a": agent_id, "i": incident.id},
        )
        await protection.client_incident(
            session,
            tenant_id=tenant_id,
            incident_id=incident.id,
            agent_id=agent_id,
            kind="line_protected",
        )
    return campaign_id


async def _campaign_state(tenant_id: UUID, campaign_id: UUID) -> tuple[str, UUID | None]:
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text("SELECT status, paused_by_heal_id FROM campaigns WHERE id = :c"),
                {"c": campaign_id},
            )
        ).one()
    return str(row[0]), row[1]


async def _client_states(tenant_id: UUID, incident_id: UUID) -> list[str]:
    async with tenant_session(tenant_id) as session:
        rows = await session.execute(
            text("SELECT state FROM heal_client_incidents WHERE incident_id = :i"),
            {"i": incident_id},
        )
        return [str(s) for s in rows.scalars()]


# --- a held line ----------------------------------------------------------------------------


async def test_a_line_held_over_a_retired_engines_calls_is_released_and_closed(
    on_bolna: None,
) -> None:
    """FAILS IF: such a line is probed for ever, closes as repaired, stays silenced for the
    agent's first publish on the new engine, or its campaign starts calling by itself."""
    tenant_id, agent_id = await _agent("lifehold")
    await _call(tenant_id, agent_id, "old_")
    incident = await _open(tenant_id, agent_id, outcome="held:paused")
    campaign_id = await _hold(tenant_id, agent_id, incident, ref="old_agent")
    assert await healer._close_what_cannot_happen(incident)
    after = await _read(incident.id)
    assert (after.state, after.closed_reason, after.last_outcome) == (
        "resolved",
        "retired_engine",
        "closed:retired_engine",
    )
    assert await _reason(tenant_id, agent_id) is None
    assert await _campaign_state(tenant_id, campaign_id) == ("paused", None)
    assert await _client_states(tenant_id, incident.id) == ["resolved"]
    assert await _rows(incident.id) == [
        (
            "decide",
            "ok",
            "closed, nothing repaired: every call behind it ran on a voice engine no longer in use",
        )
    ]


async def test_a_line_with_calls_on_the_engine_in_use_is_not_closed(on_bolna: None) -> None:
    tenant_id, agent_id = await _agent("lifemixed")
    await _call(tenant_id, agent_id, "old_")
    await _call(tenant_id, agent_id, "bolna:")
    incident = await _open(tenant_id, agent_id, outcome="held:paused")
    assert not await healer._close_what_cannot_happen(incident)
    assert (await _read(incident.id)).state == "mitigated"


async def test_a_held_line_with_no_live_copy_waits_and_is_not_probed(on_bolna: None) -> None:
    tenant_id, agent_id = await _agent("lifewait")
    incident = await _open(tenant_id, agent_id, outcome="held:paused")
    await _hold(tenant_id, agent_id, incident, ref="old_agent")
    for _look in range(3):
        await healer._line_protection(await _read(incident.id))
    after = await _read(incident.id)
    # The outcome stays: line protection resumes from it once the agent is live.
    assert (after.state, after.waiting_for, after.last_outcome) == (
        "mitigated",
        "agent_not_live",
        "held:paused",
    )
    assert after.next_attempt_at is not None
    assert after.next_attempt_at - datetime.now(UTC) > timedelta(hours=5)
    assert await _rows(incident.id) == [
        ("act", "skipped", "waiting for the agent to go live on the voice engine in use")
    ]


async def test_a_line_on_an_engine_with_no_keys_waits_for_them(
    on_bolna: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "bolna_api_key", None)
    tenant_id, agent_id = await _agent("lifekeys")
    incident = await _open(tenant_id, agent_id, outcome="held:paused")
    await _hold(tenant_id, agent_id, incident, ref="bolna:agent")
    await healer._line_protection(incident)
    assert (await _read(incident.id)).waiting_for == "engine_keys"


async def test_the_first_publish_wakes_a_waiting_line_which_is_verified_and_given_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id, _ = await _published("lifewake")
    incident = await _open(tenant_id, agent_id)
    async with tenant_session(tenant_id) as session:
        await protection.protect_agent(
            session, tenant_id=tenant_id, incident_id=incident.id, agent_id=agent_id
        )
    async with untenanted_session() as session:
        await ledger.record(
            session,
            playbook="line_protection",
            step="protect",
            outcome="ok",
            incident_id=incident.id,
        )
        await incidents.wait_for(
            session, incident.id, waiting_for="agent_not_live", outcome="held:paused"
        )
    await _looked_at(incident.id, timedelta(hours=1))
    async with tenant_session(tenant_id) as session:
        await agents_service.publish_agent(session, tenant_id=tenant_id, agent_id=agent_id)
    assert await _reason(tenant_id, agent_id) == agents_service.INBOUND_SILENCE_HEALER
    await healer._wake_changed(Counter())
    woken = await _read(incident.id)
    assert woken.next_attempt_at is not None and woken.next_attempt_at <= datetime.now(UTC)
    monkeypatch.setattr(healer, "MIN_HOLD", timedelta(0))
    await healer._line_protection(woken)
    after = await _read(incident.id)
    assert (after.last_outcome, after.waiting_for) == ("probation", None)
    assert await _reason(tenant_id, agent_id) is None


async def test_a_waiting_line_whose_agent_did_not_change_is_left_alone(on_bolna: None) -> None:
    tenant_id, agent_id = await _agent("lifesleep")
    incident = await _open(tenant_id, agent_id, outcome="held:paused")
    await healer._line_protection(incident)
    await _looked_at(incident.id, timedelta(hours=1))
    await _unchanged_for(tenant_id, timedelta(hours=2))
    parked = await _read(incident.id)
    assert parked.waiting_for == "agent_not_live"
    await healer._wake_changed(Counter())
    assert (await _read(incident.id)).next_attempt_at == parked.next_attempt_at


async def test_a_copy_that_cannot_be_read_keeps_the_line_held_and_is_ledgered_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id, _ = await _published("lifeunread")
    incident = await _open(tenant_id, agent_id, outcome="held:paused", ago=timedelta(hours=3))

    async def refused(**_kwargs: Any) -> Any:
        raise ProblemError.conflict("engine_busy", "The voice platform is busy.")

    monkeypatch.setattr(healer, "engine_drift_for", refused)
    monkeypatch.setattr(healer, "MIN_HOLD", timedelta(0))
    for _look in range(3):
        await healer._line_protection(await _read(incident.id))
    after = await _read(incident.id)
    assert (after.state, after.waiting_for) == ("mitigated", None)
    assert await _rows(incident.id) == [
        (
            "verify",
            "failed",
            "a copy could not be read (engine_busy: The voice platform is busy.); "
            "the engine answered without errors",
        )
    ]


# --- gone agents and clients ------------------------------------------------------------------


async def test_an_archived_agents_line_is_released_and_closed_without_a_publish() -> None:
    tenant_id, agent_id, _ = await _published("lifearch")
    incident = await _open(tenant_id, agent_id, outcome="held:paused")
    async with tenant_session(tenant_id) as session:
        await protection.protect_agent(
            session, tenant_id=tenant_id, incident_id=incident.id, agent_id=agent_id
        )
        await session.execute(
            text("UPDATE agents SET status = 'archived', archived_at = now() WHERE id = :a"),
            {"a": agent_id},
        )
    assert await healer._close_what_cannot_happen(incident)
    assert (await _read(incident.id)).closed_reason == "agent_gone"
    assert await _reason(tenant_id, agent_id) is None


@pytest.mark.parametrize("playbook", ["agent_repair", "voice_fallback", "call_mistake_fix"])
async def test_a_closed_clients_problems_close(playbook: str) -> None:
    tenant_id, agent_id = await _agent("lifechurn")
    if playbook == "call_mistake_fix":
        await _call(tenant_id, agent_id, "x_", kind=KIND)
        fix = await _fix(tenant_id, agent_id)
        assert fix.incident_id is not None
        incident = await _read(fix.incident_id)
    else:
        incident = await _open(tenant_id, agent_id, playbook=playbook)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE organizations SET status = 'churned' WHERE id = :t"), {"t": tenant_id}
        )
    assert await healer._close_what_cannot_happen(incident)
    after = await _read(incident.id)
    assert (after.state, after.closed_reason) == ("resolved", "client_closed")
    if playbook == "call_mistake_fix":
        assert (await _fix(tenant_id, agent_id)).state == "needs_person"


async def test_an_incident_whose_client_row_is_gone_closes() -> None:
    """`heal_incidents.tenant_id` goes NULL with the client's row; a step that needs one would
    fail on every tick."""
    incident = await _open(None, None)
    assert await healer._close_what_cannot_happen(incident)
    assert (await _read(incident.id)).closed_reason == "client_closed"


async def test_an_outage_of_a_retired_engine_closes(monkeypatch: pytest.MonkeyPatch) -> None:
    async with untenanted_session() as session:
        incident_id, _ = await incidents.open_incident(
            session,
            key=incidents.outage_key("platform"),
            playbook=incidents.OUTAGE_PLAYBOOK,
            trigger_code="engine_platform_outage",
            scope="platform",
        )

    async def retired(*_args: Any) -> str:
        return "an-engine-we-removed"

    monkeypatch.setattr(incidents, "outage_engine", retired)
    await healer._engine_outage(await _read(incident_id))
    assert (await _read(incident_id)).closed_reason == "retired_engine"


def test_the_owner_is_never_told_a_closed_problem_was_fixed() -> None:
    for kind in ("line_protected", "agent_unwell", "voice_switched", "script_fix_proposed"):
        notice = notices.line_notice(
            kind=kind,
            protection="paused",
            agent_name="Asha",
            campaigns_paused=1,
            fallback_phone=None,
            state="resolved",
            missed_calls=0,
            requeued=0,
            worst_signal="closed:retired_engine",
        )
        assert notice == notices.closed_notice(name="“Asha”", campaigns_paused=1)
        words = " ".join(notice.lines()) + notice.headline
        assert "fixed" not in words and "engine" not in words and "answering" not in words


# --- call mistakes ----------------------------------------------------------------------------


async def _handed_over(
    prefix: str, ended: str, *, ref: str = "x_"
) -> tuple[UUID, UUID, UUID, UUID]:
    """A mistake on a line's call, handed to a person as `ended` says."""
    tenant_id, agent_id = await _agent(prefix)
    line_id = await _line(tenant_id, agent_id)
    await _call(tenant_id, agent_id, ref, line_id=line_id, kind=KIND)
    fix = await _fix(tenant_id, agent_id)
    assert fix.incident_id is not None
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE agent_mistake_fixes SET state = 'needs_person', settled_at = now(), "
                "ended_because = :e, attempts = 2 WHERE id = :i"
            ),
            {"i": fix.id, "e": ended},
        )
    async with untenanted_session() as session:
        await session.execute(
            text(
                "UPDATE heal_incidents SET state = 'escalated', escalated_at = now(), "
                "next_attempt_at = now() + interval '3 hours' WHERE id = :i"
            ),
            {"i": fix.incident_id},
        )
    await _looked_at(fix.incident_id, timedelta(hours=1))
    return tenant_id, agent_id, line_id, fix.incident_id


async def test_a_mistake_only_a_retired_engines_calls_showed_closes(on_bolna: None) -> None:
    """FAILS IF: one of the founder's thirteen stays handed to him."""
    tenant_id, agent_id, line_id, incident_id = await _handed_over(
        "liferetired", "no_script_cause", ref="bolna:"
    )
    # A call of a removed engine opens nothing, so this one was made while its engine was in use.
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE calls SET engine_call_id = replace(engine_call_id, 'bolna:', 'old_') "
                "WHERE agent_id = :a"
            ),
            {"a": agent_id},
        )
    await _step(tenant_id, agent_id)
    after = await _read(incident_id)
    assert (after.state, after.closed_reason) == ("resolved", "retired_engine")
    assert not await _repair_queued(tenant_id, "line", line_id)


async def test_a_repeat_joins_the_open_mistake_and_is_counted_once() -> None:
    tenant_id, agent_id = await _agent("liferepeat")
    await _call(tenant_id, agent_id, "x_", kind=KIND, ago=timedelta(minutes=30))
    await _call(tenant_id, agent_id, "x_", kind=KIND, ago=timedelta(minutes=20))
    fix = await _fix(tenant_id, agent_id)
    assert fix.incident_id is not None
    found = await _read(fix.incident_id)
    assert found.seen_count == 2
    assert found.last_seen_at is not None
    # The same call recorded again is a job run twice, not a repeat.
    async with untenanted_session() as session:
        assert not await incidents.seen_again(session, found.id, at=found.last_seen_at)
    assert (await _read(found.id)).seen_count == 2


async def test_a_call_on_no_line_is_repaired_on_the_agents_line_with_the_same_cause() -> None:
    tenant_id, agent_id = await _agent("lifetrace")
    line_id = await _line(tenant_id, agent_id)
    clean = await _campaign(tenant_id, agent_id, _script(FIXED))
    await _call(tenant_id, agent_id, "x_", kind=KIND)
    fix = await _step(tenant_id, agent_id)
    assert (fix.state, fix.inbound_line_id) == ("fixing", line_id)
    assert await _repair_queued(tenant_id, "line", line_id)
    assert not await _repair_queued(tenant_id, "campaign", clean)


async def test_a_mistake_whose_line_was_archived_closes() -> None:
    tenant_id, agent_id = await _agent("lifeshelved")
    line_id = await _line(tenant_id, agent_id)
    await _call(tenant_id, agent_id, "x_", line_id=line_id, kind=KIND)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE inbound_lines SET archived_at = now() WHERE id = :l"), {"l": line_id}
        )
    fix = await _step(tenant_id, agent_id)
    assert fix.incident_id is not None
    assert (await _read(fix.incident_id)).closed_reason == "cause_gone"


async def test_one_handed_over_is_looked_at_when_its_script_changes_and_then_closes() -> None:
    tenant_id, agent_id, line_id, incident_id = await _handed_over("lifeedit", "attempts_spent")
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE inbound_lines SET script = CAST(:s AS jsonb), updated_at = now() "
                "WHERE id = :l"
            ),
            {"s": _script(FIXED).model_dump_json(), "l": line_id},
        )
    await healer._wake_changed(Counter())
    woken = await _read(incident_id)
    assert woken.next_attempt_at is not None and woken.next_attempt_at <= datetime.now(UTC)
    await _step(tenant_id, agent_id)
    after = await _read(incident_id)
    assert (after.state, after.closed_reason) == ("resolved", "cause_gone")


async def test_one_handed_over_whose_script_can_be_repaired_is() -> None:
    tenant_id, agent_id, line_id, incident_id = await _handed_over("liferetry", "waited_too_long")
    fix = await _step(tenant_id, agent_id)
    assert (fix.state, fix.attempts) == ("fixing", 1)
    assert await _repair_queued(tenant_id, "line", line_id)
    assert (await _read(incident_id)).state == "mitigated"


async def test_a_mistake_whose_repairs_were_spent_is_not_billed_for_another() -> None:
    tenant_id, agent_id, line_id, incident_id = await _handed_over("lifespent", "attempts_spent")
    await _step(tenant_id, agent_id)
    assert (await _read(incident_id)).state == "escalated"
    assert not await _repair_queued(tenant_id, "line", line_id)


async def test_two_open_items_for_one_mistake_become_one() -> None:
    tenant_id, agent_id = await _agent("lifetwice")
    line_id = await _line(tenant_id, agent_id)
    await _call(tenant_id, agent_id, "x_", line_id=line_id, kind=KIND)
    newest = await _fix(tenant_id, agent_id)
    assert newest.incident_id is not None
    older = await _open(
        tenant_id,
        agent_id,
        playbook="call_mistake_fix",
        code="call_mistake_seen",
        state="escalated",
        ago=timedelta(days=10),
    )
    async with untenanted_session() as session:
        await session.execute(
            text("UPDATE heal_incidents SET last_seen_at = NULL WHERE id = :i"), {"i": older.id}
        )
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO agent_mistake_fixes (id, tenant_id, agent_id, kind, state, "
                "ended_because, settled_at, incident_id, created_at, updated_at) VALUES (:id, "
                ":t, :a, :k, 'needs_person', 'waited_too_long', now(), :i, "
                "now() - interval '10 days', now())"
            ),
            {"id": uuid7(), "t": tenant_id, "a": agent_id, "k": KIND, "i": older.id},
        )
    await mistake_fix.call_mistake_fix(await _read(newest.incident_id))
    assert (await _read(newest.incident_id)).closed_reason == "duplicate"
    joined = await _read(older.id)
    assert (joined.state, joined.seen_count) == ("escalated", 2)


async def test_a_kind_closed_as_not_in_the_script_opens_again_only_after_a_script_changes() -> None:
    tenant_id, agent_id = await _agent("lifenotscript")
    line_id = await _line(tenant_id, agent_id, _script(FIXED))
    await _call(tenant_id, agent_id, "x_", line_id=line_id, kind=KIND)
    fix = await _step(tenant_id, agent_id)
    assert (fix.state, fix.ended_because) == ("needs_person", "no_script_cause")
    await _unchanged_for(tenant_id, timedelta(hours=1))
    await _call(tenant_id, agent_id, "x_", line_id=line_id, kind=KIND)
    assert (await _fix(tenant_id, agent_id)).state == "needs_person"
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE inbound_lines SET updated_at = now() WHERE id = :l"), {"l": line_id}
        )
    await _call(tenant_id, agent_id, "x_", line_id=line_id, kind=KIND)
    again = await _fix(tenant_id, agent_id)
    # One row per agent and kind: the same one, in progress again.
    assert (again.id, again.state, again.attempts) == (fix.id, "fixing", 0)


async def test_a_fix_waiting_on_the_ai_allowance_is_looked_at_when_there_is_some(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    allowance = SimpleNamespace(at_ceiling=True, platform_paused=False)

    async def quota(_session: Any, **_kwargs: Any) -> Any:
        return allowance

    monkeypatch.setattr(mistake_fix, "read_ai_quota", quota)
    monkeypatch.setattr(healer, "read_ai_quota", quota)
    tenant_id, agent_id = await _agent("lifequota")
    line_id = await _line(tenant_id, agent_id)
    await _call(tenant_id, agent_id, "x_", line_id=line_id, kind=KIND)
    fix = await _step(tenant_id, agent_id)
    assert fix.incident_id is not None
    await _looked_at(fix.incident_id, timedelta(minutes=6))
    await _unchanged_for(tenant_id, timedelta(hours=1))
    await healer._wake_changed(Counter())
    asleep = await _read(fix.incident_id)
    assert asleep.next_attempt_at is not None and asleep.next_attempt_at > datetime.now(UTC)
    allowance.at_ceiling = False
    await healer._wake_changed(Counter())
    woken = await _read(fix.incident_id)
    assert woken.next_attempt_at is not None and woken.next_attempt_at <= datetime.now(UTC)
    await _step(tenant_id, agent_id)
    assert (await _read(fix.incident_id)).waiting_for is None
    assert await _repair_queued(tenant_id, "line", line_id)


# --- one email ----------------------------------------------------------------------------------


async def test_a_problem_open_too_long_is_emailed_once_with_what_it_waits_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fired: list[dict[str, Any]] = []
    monkeypatch.setattr(
        healer, "alert", lambda _stage, code, **kwargs: fired.append({"code": code, **kwargs})
    )
    tenant_id, agent_id = await _agent("lifeoverdue")
    late = await _open(tenant_id, agent_id, ago=timedelta(hours=30))
    fresh = await _open(tenant_id, agent_id, playbook="agent_repair", ago=timedelta(hours=3))
    async with untenanted_session() as session:
        await incidents.wait_for(session, late.id, waiting_for="agent_not_live")
    for _tick in range(2):
        await healer._tell_overdue([late.id, fresh.id], Counter())
    assert [f["code"] for f in fired] == ["healer_overdue"]
    assert "1 x Line protection: waiting for the agent to go live" in fired[0]["detail"]
    assert (await _rows(late.id))[-1][0] == "notify"


async def test_progress_restarts_the_clock_and_a_paged_one_is_not_emailed_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fired: list[str] = []
    monkeypatch.setattr(healer, "alert", lambda _stage, code, **_kwargs: fired.append(code))
    tenant_id, agent_id = await _agent("lifemoving")
    moving = await _open(tenant_id, agent_id, ago=timedelta(hours=30))
    paged = await _open(
        tenant_id, agent_id, playbook="agent_repair", state="escalated", ago=timedelta(hours=30)
    )
    async with untenanted_session() as session:
        await ledger.record(
            session,
            playbook="line_protection",
            step="protect",
            outcome="ok",
            incident_id=moving.id,
        )
    await healer._tell_overdue([moving.id, paged.id], Counter())
    assert fired == []


async def test_the_tick_closes_and_emails_through_the_same_look(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FAILS IF: an item the tick could close is emailed about first."""
    fired: list[str] = []
    monkeypatch.setattr(healer, "alert", lambda _stage, code, **_kwargs: fired.append(code))
    tenant_id, agent_id = await _agent("lifetick")
    stale = await _open(tenant_id, agent_id, outcome="held:paused", ago=timedelta(days=14))
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE organizations SET status = 'churned' WHERE id = :t"), {"t": tenant_id}
        )

    async def due(_session: Any, *, limit: int) -> list[Incident]:
        return [stale]

    monkeypatch.setattr(incidents, "claim_due", due)
    tally: Counter[str] = Counter()
    await healer._advance_due(tally)
    assert tally["closed"] == 1 and fired == []
    assert (await _read(stale.id)).closed_reason == "client_closed"


# --- the board's own incidents ------------------------------------------------------------------


async def test_a_mistake_still_reaching_callers_is_left_to_its_own_watch() -> None:
    async with untenanted_session() as session:
        incident_id, _ = await incidents.open_incident(
            session,
            key=incidents.dedupe_key("call_mistake_reaching", uuid.uuid4()),
            playbook="call_mistake_reaching",
            trigger_code="call_mistake_reaching",
            scope="platform",
        )
        await session.execute(
            text("UPDATE heal_incidents SET state = 'escalated' WHERE id = :i"),
            {"i": incident_id},
        )
    incident = await _read(incident_id)
    assert not await healer._close_what_cannot_happen(incident)
    await healer._STEPS["call_mistake_reaching"](incident)
    assert (await _read(incident_id)).state == "escalated"
    assert await _rows(incident_id) == []


# --- the ledger ---------------------------------------------------------------------------------


def test_a_refusal_keeps_its_code_and_words_and_nothing_else_does() -> None:
    refused = ProblemError.conflict("carrier_not_configured", "Plivo's keys are not saved.")
    assert ledger.failure(refused) == "carrier_not_configured: Plivo's keys are not saved."
    assert ledger.failure(ValueError("+919876543210")) == "ValueError"
    again = Retry(defer=5)
    again.__cause__ = refused
    assert ledger.failure(again).startswith("carrier_not_configured")


async def test_a_speech_habit_step_that_changed_nothing_is_ledgered_once(
    on_bolna: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant_id, agent_id = await _agent("lifespeech")
    payload = {"tenant_id": str(tenant_id), "agent_id": str(agent_id)}
    for _hour in range(3):
        assert await speech_heal.heal_agent_speech({"job_try": 1}, payload) == "nothing_due"
    monkeypatch.setattr(get_settings(), "speech_heal_min_calls", 1)
    await _call(tenant_id, agent_id, "old_", kind="same_opening")
    assert await speech_heal.heal_agent_speech({"job_try": 1}, payload) == "retired_calls_only"
    async with untenanted_session() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT outcome, detail FROM heal_actions WHERE agent_id = :a "
                    "AND playbook = 'speech_habit_fix' ORDER BY at, id"
                ),
                {"a": agent_id},
            )
        ).all()
    assert [(r[0], str(r[1]).partition(":")[0]) for r in rows] == [
        ("skipped", "nothing_due"),
        ("skipped", "retired_calls_only"),
    ]


# --- schema -------------------------------------------------------------------------------------


def test_the_migration_goes_down_and_up() -> None:
    stem = "c6f2a9d4e7b1_heal_incident_waiting_and_closed_reasons"
    path = Path(__file__).resolve().parent.parent / "alembic" / "versions" / f"{stem}.py"
    spec = importlib.util.spec_from_file_location(f"_revision_{stem}", path)
    assert spec is not None and spec.loader is not None
    revision = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(revision)
    url = (get_settings().alembic_database_url or get_settings().database_url).replace(
        "+asyncpg", "+psycopg"
    )
    columns = text(
        "SELECT count(*) FROM information_schema.columns WHERE table_name = 'heal_incidents' "
        "AND column_name IN ('waiting_for', 'closed_reason', 'seen_count', 'last_seen_at')"
    )
    sync = create_engine(url)
    try:
        with sync.connect() as connection:
            transaction = connection.begin()
            try:
                with Operations.context(MigrationContext.configure(connection)):
                    revision.downgrade()
                    assert connection.execute(columns).scalar() == 0
                    revision.upgrade()
                    assert connection.execute(columns).scalar() == 4
            finally:
                transaction.rollback()
    finally:
        sync.dispose()
