"""D-776: Pip works the auto-healer — its reads, its actions, and the healer fixes that came
with it (no reopening a just-closed problem, escalated repairs re-checked on their own
cadence).

SHARED DATABASE DISCIPLINE: every tenant, incident and alarm is minted here and every
assertion is scoped to its own ids.
"""

from __future__ import annotations

import json
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from apps.api.copilot import admin_actions, service, tools
from apps.api.copilot.actions import WriteRefusedError
from apps.api.core.context import Principal
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import untenanted_session
from apps.api.healer import decisions, incidents, ledger, wording
from apps.api.healer.incidents import Incident
from apps.api.healer.playbooks import PLAYBOOK_BY_KEY, VOICE_DOMAIN_FAILING, VOICE_DOMAIN_OUTAGE
from apps.api.main import app
from apps.workers import healer as healer_jobs
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.admin_security_test import _make_admin
from tests.smoke_pipeline_test import _seed_tenant

NOW = datetime(2026, 10, 14, 12, 0, tzinfo=UTC)


# --- helpers ------------------------------------------------------------------------------


def _admin(token: str, role: str = "superadmin") -> Principal:
    return Principal(
        realm="admin", user_id=UUID(token.rsplit(":", 1)[1]), tenant_id=None, role=role
    )


async def _open(
    playbook: str = VOICE_DOMAIN_OUTAGE,
    code: str = VOICE_DOMAIN_FAILING,
    *,
    state: str = "open",
    tenant_id: UUID | None = None,
) -> Incident:
    async with untenanted_session() as session:
        incident_id, opened = await incidents.open_incident(
            session,
            key=incidents.dedupe_key(playbook, code, uuid.uuid4()),
            playbook=playbook,
            trigger_code=code,
            scope="tenant" if tenant_id else "platform",
            tenant_id=tenant_id,
        )
        assert opened
        if state != "open":
            await session.execute(
                text(
                    "UPDATE heal_incidents SET state = CAST(:s AS text), escalated_at = CASE WHEN "
                    "CAST(:s AS text) = 'escalated' THEN now() END, "
                    "next_attempt_at = now() + interval '1 day' "
                    "WHERE id = :id"
                ),
                {"s": state, "id": incident_id},
            )
        found = await incidents.read_incident(session, incident_id)
    assert found is not None
    return found


async def _read(incident_id: UUID) -> Incident:
    async with untenanted_session() as session:
        found = await incidents.read_incident(session, incident_id)
    assert found is not None
    return found


async def _steps(incident_id: UUID) -> list[ledger.ActionRow]:
    async with untenanted_session() as session:
        return await ledger.list_actions(session, incident_id=incident_id, limit=50)


def test_progress_words_for_a_problem_closed_after_hand_over() -> None:
    assert (
        wording.progress(
            playbook="outbox_replay",
            automatic=True,
            state="resolved",
            attempts=3,
            last_outcome="verified",
            escalated=True,
        )
        == "Cleared on its own after it was handed to you"
    )


def test_a_short_ref_is_the_random_tail() -> None:
    incident_id = uuid7()
    assert incidents.short_ref(incident_id) == incident_id.hex[-8:]


# --- the healer's own fixes --------------------------------------------------------------


async def _alarm(code: str, tenant_id: UUID, *, seen_ago: timedelta) -> UUID:
    alert_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO platform_alerts (id, fingerprint, code, stage, severity, service, "
                "detail, ids, first_seen_at, last_seen_at, occurrences) VALUES (:id, :fp, "
                ":code, 'WORKER_TERMINAL', 'attention', 'workers', 'test', CAST(:ids AS jsonb), "
                "now() - :ago, now() - :ago, 1)"
            ),
            {
                "id": alert_id,
                "fp": f"WORKER_TERMINAL:{code}:{alert_id}",
                "code": code,
                "ids": json.dumps({"tenant_id": str(tenant_id)}),
                "ago": seen_ago,
            },
        )
    return alert_id


async def _clear(alert_id: UUID) -> None:
    async with untenanted_session() as session:
        await session.execute(
            text("UPDATE platform_alerts SET cleared_at = now() WHERE id = :id"), {"id": alert_id}
        )


async def test_a_problem_closed_after_its_alarm_last_fired_is_not_reopened() -> None:
    """FAILS IF the episode's quiet hour reopens a problem the healer just closed."""
    tenant_id, _agent = await _seed_tenant(f"pip_{uuid.uuid4().hex[:10]}")
    code = "outbox_dead_letter"
    # A platform-wide playbook: its incident names no client.
    key = incidents.dedupe_key("outbox_replay", code, None)
    alert_id = await _alarm(code, tenant_id, seen_ago=timedelta(minutes=30))
    try:
        async with untenanted_session() as session:
            incident_id, _ = await incidents.open_incident(
                session,
                key=key,
                playbook="outbox_replay",
                trigger_code=code,
                scope="platform",
                tenant_id=None,
            )
            await incidents.close_by_person(session, incident_id)
        await healer_jobs._open_from_alarms(Counter())
        async with untenanted_session() as session:
            assert await incidents.open_for(session, key) is None
            await session.execute(
                text("UPDATE platform_alerts SET last_seen_at = now() WHERE id = :id"),
                {"id": alert_id},
            )
        # The alarm fired again after the close: that is a new problem.
        await healer_jobs._open_from_alarms(Counter())
        async with untenanted_session() as session:
            assert await incidents.open_for(session, key) is not None
    finally:
        await _clear(alert_id)


async def test_an_escalated_repair_is_rechecked_on_its_cooldown_and_quietly() -> None:
    """FAILS IF a handed-over repair waits six hours to notice it cleared (the ~7-hour
    "fixed after 3 tries" problem), or ledgers every failed re-check."""
    incident = await _open("outbox_replay", "outbox_dead_letter", state="escalated")
    cooldown = timedelta(seconds=PLAYBOOK_BY_KEY["outbox_replay"].cooldown_s)

    async def act(_i: Incident) -> str:
        raise AssertionError("an escalated incident is never repaired again")

    async def still_failing(_i: Incident) -> bool:
        return False

    async def cleared(_i: Incident) -> bool:
        return True

    await healer_jobs._generic(act, still_failing)(incident)
    held = await _read(incident.id)
    assert held.state == "escalated" and held.next_attempt_at is not None
    wait = held.next_attempt_at - datetime.now(UTC)
    assert cooldown - timedelta(minutes=5) < wait <= cooldown
    assert await _steps(incident.id) == []
    await healer_jobs._generic(act, cleared)(held)
    done = await _read(incident.id)
    assert (done.state, done.last_outcome) == ("resolved", "verified")
    assert [(s.step, s.outcome) for s in await _steps(incident.id)] == [("verify", "ok")]


# --- the screen's two buttons, through `decisions` -----------------------------------------


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://api")


async def test_check_again_is_refused_where_the_healer_never_acts() -> None:
    incident = await _open()
    assert decisions.retry_refusal(incident) is not None
    headers = {"Authorization": f"Bearer {await _make_admin()}"}
    async with _client() as client:
        response = await client.post(
            f"/v1/ops/healer/incidents/{incident.id}/retry", headers=headers
        )
    assert response.status_code == 409, response.text
    assert response.json()["type"].endswith("/heal_incident_not_retryable")


def test_a_paused_repair_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    incident = Incident(
        id=uuid7(),
        dedupe_key="k",
        playbook="outbox_replay",
        trigger_code="outbox_dead_letter",
        scope="platform",
        tenant_id=None,
        agent_id=None,
        state="escalated",
        attempts=2,
        next_attempt_at=None,
        component=None,
        public=False,
        public_title=None,
        last_outcome="escalated",
        opened_at=NOW,
        mitigated_at=None,
        escalated_at=NOW,
        resolved_at=None,
    )
    assert decisions.retry_refusal(incident) is None
    monkeypatch.setattr(get_settings(), "healer_paused_playbooks", "outbox_replay")
    assert "switched off" in (decisions.retry_refusal(incident) or "")


# --- Pip's reads -------------------------------------------------------------------------


async def _pip_read(name: str, role: str = "superadmin", **args: Any) -> str:
    return await tools.run_read_tool(
        name,
        json.dumps(args),
        context=tools.ToolContext(tenant_id=None, role=role),
        registry=service._read_tool_registry("admin"),
    )


async def test_pip_lists_the_healers_problems_with_refs() -> None:
    incident = await _open(state="escalated")
    listed = await _pip_read("healer_incidents", include_closed=None)
    assert f"[ref {incidents.short_ref(incident.id)}]" in listed
    assert PLAYBOOK_BY_KEY[VOICE_DOMAIN_OUTAGE].title in listed
    assert listed.startswith("Auto-healer: ")
    assert (await _pip_read("healer_incidents", role="operator", include_closed=None)).startswith(
        "Refused"
    )


async def test_pip_reads_one_problem_and_says_what_it_may_propose() -> None:
    incident = await _open(state="escalated")
    detail = await _pip_read("healer_incident", incident=incidents.short_ref(incident.id))
    assert "What it means:" in detail
    assert "not healer_retry" in detail and "healer_resolve" in detail
    missing = await _pip_read("healer_incident", incident="ffffffff")
    assert missing.startswith("No healer problem")


# --- Pip's actions -----------------------------------------------------------------------


async def _plan(name: str, token: str, args: dict[str, Any], role: str = "superadmin") -> Any:
    return await admin_actions.plan_admin_action(
        name, json.dumps(args), principal=_admin(token, role), viewing_tenant_id=None
    )


async def _confirm(token: str, proposal: Any) -> tuple[Any, list[str]]:
    asked: list[str] = []
    async with untenanted_session() as session:
        done = await admin_actions.confirm_admin(
            session,
            proposal.token,
            principal=_admin(token),
            require_step_up=asked.append,
            ip=None,
        )
    return done, asked


async def _audited(action: str, object_id: str) -> list[tuple[str, UUID | None]]:
    async with untenanted_session() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT actor_type, actor_id FROM audit_log WHERE action = :a "
                    "AND object_id = :o"
                ),
                {"a": action, "o": object_id},
            )
        ).all()
    return [(str(r[0]), r[1]) for r in rows]


def test_the_healer_tools_reach_the_admin_realm_only() -> None:
    admin = json.dumps(service.tool_array("admin"))
    client = json.dumps(service.tool_array("client"))
    for name in ("healer_retry", "healer_resolve", "healer_incidents", "healer_incident"):
        assert f'"{name}"' in admin and f'"{name}"' not in client


async def test_pip_will_not_retry_a_persons_problem_and_an_operator_may_not_ask() -> None:
    token = await _make_admin()
    persons = await _open(state="escalated")
    with pytest.raises(WriteRefusedError) as refused:
        await _plan("healer_retry", token, {"incident": incidents.short_ref(persons.id)})
    assert "never acts" in refused.value.reason
    operator = await _make_admin(role="operator")
    with pytest.raises(WriteRefusedError) as role:
        await _plan(
            "healer_retry",
            operator,
            {"incident": incidents.short_ref(persons.id)},
            role="operator",
        )
    assert "role may not" in role.value.reason


async def test_pip_retries_a_repair_after_a_click() -> None:
    token = await _make_admin()
    incident = await _open("outbox_replay", "outbox_dead_letter", state="escalated")
    proposal = await _plan("healer_retry", token, {"incident": incidents.short_ref(incident.id)})
    assert proposal.confirm_action is None
    assert (await _read(incident.id)).next_attempt_at > datetime.now(UTC)  # type: ignore[operator]
    done, asked = await _confirm(token, proposal)
    assert done.applied and asked == []
    due = (await _read(incident.id)).next_attempt_at
    assert due is not None and due <= datetime.now(UTC)
    assert len(await _audited("healer.incident_retried", str(incident.id))) == 1


async def test_pip_closes_a_problem_with_the_operators_reason_and_step_up() -> None:
    token = await _make_admin()
    incident = await _open(state="escalated")
    with pytest.raises(WriteRefusedError):
        await _plan("healer_resolve", token, {"incident": str(incident.id), "reason": "  "})
    proposal = await _plan(
        "healer_resolve", token, {"incident": str(incident.id), "reason": "Checked with vendor"}
    )
    assert proposal.confirm_action == f"resolve_heal_incident:{incident.id}"
    assert "The healer stops checking it." in proposal.summary
    done, asked = await _confirm(token, proposal)
    assert done.applied and asked == [f"resolve_heal_incident:{incident.id}"]
    closed = await _read(incident.id)
    assert (closed.state, closed.last_outcome) == ("resolved", "restored_by_person")
    decided = [s for s in await _steps(incident.id) if s.step == "decide"]
    assert decided and decided[0].actor_type == "admin"
    assert "Checked with vendor" in (decided[0].detail or "")
    assert await _audited("healer.incident_resolved", str(incident.id)) == [
        ("admin", _admin(token).user_id)
    ]


async def _audited_tenant(action: str, object_id: str) -> list[UUID | None]:
    async with untenanted_session() as session:
        rows = (
            await session.execute(
                text("SELECT tenant_id FROM audit_log WHERE action = :a AND object_id = :o"),
                {"a": action, "o": object_id},
            )
        ).all()
    return [r[0] for r in rows]


async def test_a_clients_problem_closed_or_retried_through_pip_lands_in_its_trail() -> None:
    """FAILS IF Pip's healer_retry or healer_resolve audits a client's incident with no
    tenant, or not at all, where the healer screen's buttons write `healer.incident_*` under
    the incident's own client (`healer/routes.py`)."""
    token = await _make_admin()
    tenant_id, _agent = await _seed_tenant(f"pip_{uuid.uuid4().hex[:10]}")
    repair = await _open(
        "outbox_replay", "outbox_dead_letter", state="escalated", tenant_id=tenant_id
    )
    retried, _asked = await _confirm(
        token,
        await _plan("healer_retry", token, {"incident": incidents.short_ref(repair.id)}),
    )
    assert retried.applied
    assert await _audited_tenant("healer.incident_retried", str(repair.id)) == [tenant_id]
    closed, _asked = await _confirm(
        token,
        await _plan("healer_resolve", token, {"incident": str(repair.id), "reason": "Fixed it"}),
    )
    assert closed.applied
    assert await _audited_tenant("healer.incident_resolved", str(repair.id)) == [tenant_id]
