"""The auto-healer against a real database (D-701): isolation, the ledger, incidents, the
health score from real call rows, a line held and given back, and the HTTP surfaces.

SHARED DATABASE DISCIPLINE: every organisation here is minted by this module and every
assertion is scoped to its own ids; nothing counts rows globally.
"""

from __future__ import annotations

import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from apps.api.agents import prompts
from apps.api.agents import service as agents_service
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import get_engine, reset_engine_cache
from apps.api.healer import health, incidents, ledger, protection, status
from apps.api.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from tests.conftest import accept_agreements, create_org_with_receptionist, fund_wallet

TENANT_TABLES = (
    "heal_client_incidents",
    "heal_fallback_phones",
    "agent_health_windows",
    "heal_proposals",
)


async def _org(prefix: str) -> tuple[UUID, UUID, str]:
    created = await create_org_with_receptionist(
        name="Healer Clinic",
        slug=f"heal-{prefix}-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    return UUID(str(created["id"])), UUID(str(created["agent_id"])), str(created["slug"])


async def _incident(*, tenant_id: UUID | None = None, agent_id: UUID | None = None) -> UUID:
    async with untenanted_session() as session:
        incident_id, opened = await incidents.open_incident(
            session,
            key=incidents.dedupe_key("line_protection", uuid.uuid4()),
            playbook="line_protection",
            trigger_code="agent_line_broken",
            scope="agent",
            tenant_id=tenant_id,
            agent_id=agent_id,
        )
    assert opened
    return incident_id


async def _seed(tenant_id: UUID, agent_id: UUID) -> None:
    incident_id = await _incident(tenant_id=tenant_id, agent_id=agent_id)
    async with tenant_session(tenant_id) as session:
        await protection.client_incident(
            session,
            tenant_id=tenant_id,
            incident_id=incident_id,
            agent_id=agent_id,
            kind="line_protected",
        )
        await session.execute(
            text(
                "INSERT INTO heal_fallback_phones (id, tenant_id, phone_e164, created_at, "
                "updated_at) VALUES (:id, :t, '+919000000071', now(), now())"
            ),
            {"id": uuid7(), "t": tenant_id},
        )
        await health.record_window(
            session,
            tenant_id=tenant_id,
            start=health.window_start(datetime.now(UTC)),
            counts=health.WindowCounts(
                agent_id=agent_id,
                calls=3,
                short_calls=0,
                failed_calls=0,
                slow_starts=0,
                escalations=0,
                knowledge_misses=0,
                action_failures=0,
                language_misses=0,
            ),
        )
        await session.execute(
            text(
                "INSERT INTO heal_proposals (id, tenant_id, agent_id, kind, status, created_at, "
                "updated_at) VALUES (:id, :t, :a, 'review_knowledge', 'pending', now(), now())"
            ),
            {"id": uuid7(), "t": tenant_id, "a": agent_id},
        )


# --- isolation ------------------------------------------------------------------------------


@pytest.mark.rls
async def test_each_healer_table_shows_a_tenant_only_its_own_rows() -> None:
    first, first_agent, _ = await _org("rls-a")
    second, second_agent, _ = await _org("rls-b")
    await _seed(first, first_agent)
    await _seed(second, second_agent)
    async with tenant_session(first) as session:
        for table in TENANT_TABLES:
            mine = (await session.execute(text(f"SELECT count(*) FROM {table}"))).scalar()
            theirs = (
                await session.execute(
                    text(f"SELECT count(*) FROM {table} WHERE tenant_id = :t"), {"t": second}
                )
            ).scalar()
            assert mine == 1, table
            assert theirs == 0, table


@pytest.mark.rls
async def test_an_untenanted_session_reads_only_the_notice_worklist() -> None:
    """`heal_client_incidents` carries a read-only policy for the untenanted notice sweep;
    the other three are fail-closed, and nothing is writable without a tenant."""
    tenant_id, agent_id, _ = await _org("rls-untenanted")
    await _seed(tenant_id, agent_id)
    async with untenanted_session() as session:
        for table in ("heal_fallback_phones", "agent_health_windows", "heal_proposals"):
            count = (
                await session.execute(
                    text(f"SELECT count(*) FROM {table} WHERE tenant_id = :t"), {"t": tenant_id}
                )
            ).scalar()
            assert count == 0, table
        visible = (
            await session.execute(
                text("SELECT count(*) FROM heal_client_incidents WHERE tenant_id = :t"),
                {"t": tenant_id},
            )
        ).scalar()
        assert visible == 1
    async with untenanted_session() as session:
        result = await session.execute(
            text("UPDATE heal_client_incidents SET must_act = true WHERE tenant_id = :t"),
            {"t": tenant_id},
        )
    assert getattr(result, "rowcount", 0) == 0, "an untenanted session wrote a client row"


# --- the ledger and incidents ----------------------------------------------------------------


async def test_the_ledger_refuses_an_update() -> None:
    async with untenanted_session() as session:
        action_id = await ledger.record(
            session, playbook="outbox_replay", step="act", outcome="ok", detail="replayed=1"
        )
    with pytest.raises(DBAPIError):
        async with untenanted_session() as session:
            await session.execute(
                text("UPDATE heal_actions SET outcome = 'failed' WHERE id = :id"),
                {"id": action_id},
            )


async def test_the_ledger_redacts_a_phone_in_its_detail() -> None:
    async with untenanted_session() as session:
        action_id = await ledger.record(
            session,
            playbook="outbox_replay",
            step="act",
            outcome="failed",
            detail="to +919876543210",
        )
        detail = (
            await session.execute(
                text("SELECT detail FROM heal_actions WHERE id = :id"), {"id": action_id}
            )
        ).scalar()
    assert "9876543210" not in str(detail)


async def test_one_open_incident_per_key_and_a_new_one_after_it_resolves() -> None:
    key = incidents.dedupe_key("outbox_replay", "outbox_dead_letter", uuid.uuid4())
    async with untenanted_session() as session:
        first, opened = await incidents.open_incident(
            session,
            key=key,
            playbook="outbox_replay",
            trigger_code="outbox_dead_letter",
            scope="platform",
        )
        again, reopened = await incidents.open_incident(
            session,
            key=key,
            playbook="outbox_replay",
            trigger_code="outbox_dead_letter",
            scope="platform",
        )
        assert opened and not reopened and again == first
        incident = await incidents.read_incident(session, first)
        assert incident is not None
        assert await incidents.advance(session, incident, state="resolved", next_in_s=None)
        # The CAS refuses a second advance from the state it no longer has.
        assert not await incidents.advance(session, incident, state="resolved", next_in_s=None)
        fresh, opened_again = await incidents.open_incident(
            session,
            key=key,
            playbook="outbox_replay",
            trigger_code="outbox_dead_letter",
            scope="platform",
        )
    assert opened_again and fresh != first


async def test_a_pause_keeps_where_a_held_line_is_so_it_is_given_back_after() -> None:
    from apps.workers import healer

    tenant_id, agent_id, _slug = await _org("pausehold")
    incident_id = await _incident(tenant_id=tenant_id, agent_id=agent_id)
    async with untenanted_session() as session:
        opened = await incidents.read_incident(session, incident_id)
        assert opened is not None
        assert await incidents.advance(
            session, opened, state="mitigated", next_in_s=0, outcome="held:paused"
        )
    for _tick in range(2):
        async with untenanted_session() as session:
            held = await incidents.read_incident(session, incident_id)
        assert held is not None
        await healer._paused(held, why="stopped by the action breaker")
    async with untenanted_session() as session:
        after = await incidents.read_incident(session, incident_id)
        skips = (
            await session.execute(
                text(
                    "SELECT count(*) FROM heal_actions WHERE incident_id = :i "
                    "AND outcome = 'skipped'"
                ),
                {"i": incident_id},
            )
        ).scalar_one()
    # Line protection resumes from `held:…`; anything else waits for a person for ever.
    assert after is not None and after.last_outcome == "held:paused"
    assert after.state == "mitigated" and skips == 1


# --- the health score from real calls -------------------------------------------------------


async def _call(
    tenant_id: UUID, agent_id: UUID, *, at: datetime, status: str, seconds: int
) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, to_e164, "
                "status, started_at, duration_s, created_at, updated_at) VALUES (:i, :t, :a, "
                ":e, 'inbound', '+919000000072', :s, :at, :d, :at, now())"
            ),
            {
                "i": uuid7(),
                "t": tenant_id,
                "a": agent_id,
                "e": f"heal_{uuid.uuid4().hex[:12]}",
                "s": status,
                "at": at,
                "d": seconds,
            },
        )


async def test_a_line_whose_calls_fail_reads_as_broken() -> None:
    tenant_id, agent_id, _ = await _org("score")
    start = health.window_start(datetime.now(UTC)) - health.WINDOW
    for minute in range(6):
        await _call(
            tenant_id,
            agent_id,
            at=start + timedelta(minutes=minute),
            status="failed" if minute % 2 else "completed",
            seconds=3,
        )
    async with tenant_session(tenant_id) as session:
        counts = await health.count_window(session, start=start)
        mine = [c for c in counts if c.agent_id == agent_id]
        assert len(mine) == 1 and mine[0].calls == 6
        assert mine[0].failed_calls == 3 and mine[0].short_calls == 3
        value, baseline, deviating = await health.record_window(
            session, tenant_id=tenant_id, start=start, counts=mine[0]
        )
        assert value == health.score(mine[0])
        assert baseline is None and deviating is True
        verdict = await health.verdict_for(session, agent_id=agent_id, now=datetime.now(UTC))
    assert verdict.broken is True


async def test_a_trial_call_never_counts() -> None:
    tenant_id, agent_id, _ = await _org("trial")
    start = health.window_start(datetime.now(UTC)) - health.WINDOW
    await _call(tenant_id, agent_id, at=start + timedelta(minutes=1), status="failed", seconds=0)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE calls SET trial_call = true WHERE agent_id = :a"), {"a": agent_id}
        )
        assert [
            c for c in await health.count_window(session, start=start) if c.agent_id == agent_id
        ] == []


# --- a line held and given back --------------------------------------------------------------


async def _published(prefix: str) -> tuple[UUID, UUID, str]:
    reset_engine_cache()
    tenant_id, agent_id, slug = await _org(prefix)
    await accept_agreements(tenant_id)
    await fund_wallet(tenant_id)
    async with tenant_session(tenant_id) as session:
        await prompts.write_prompt_version(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            body="[IDENTITY]\nYou are the receptionist for Healer Clinic.\n",
            notes=None,
            created_by=None,
        )
        await session.execute(
            text("UPDATE agents SET direction = 'inbound' WHERE id = :a"), {"a": agent_id}
        )
        await agents_service.publish_agent(session, tenant_id=tenant_id, agent_id=agent_id)
    return tenant_id, agent_id, slug


async def _reason(tenant_id: UUID, agent_id: UUID) -> str | None:
    async with tenant_session(tenant_id) as session:
        return (
            await session.execute(
                text("SELECT inbound_silence_reason FROM agents WHERE id = :a"), {"a": agent_id}
            )
        ).scalar()


async def _opening(tenant_id: UUID, agent_id: UUID) -> str:
    async with tenant_session(tenant_id) as session:
        ref = (
            await session.execute(
                text("SELECT engine_agent_ref FROM agents WHERE id = :a"), {"a": agent_id}
            )
        ).scalar()
    snapshot = await get_engine().get_agent(str(ref))
    return str(snapshot.system_prompt or "")


async def test_a_held_line_survives_a_republish_and_comes_back_on_restore() -> None:
    tenant_id, agent_id, _ = await _published("hold")
    incident_id = await _incident(tenant_id=tenant_id, agent_id=agent_id)
    async with tenant_session(tenant_id) as session:
        held = await protection.protect_agent(
            session, tenant_id=tenant_id, incident_id=incident_id, agent_id=agent_id
        )
    # No engine in the suite can hand a caller over, so even with no fallback phone the
    # hold is the polite unavailable line.
    assert held.hold == "paused"
    assert await _reason(tenant_id, agent_id) == agents_service.INBOUND_SILENCE_HEALER
    assert agents_service.CREDIT_STOP_MESSAGE in await _opening(tenant_id, agent_id)

    async with tenant_session(tenant_id) as session:
        assert await protection.healer_holds_line(session, agent_id=agent_id)
        # A client's republish puts the ordinary script back; the hold must come back with it.
        await agents_service.publish_agent(session, tenant_id=tenant_id, agent_id=agent_id)
    assert await _reason(tenant_id, agent_id) == agents_service.INBOUND_SILENCE_HEALER
    assert agents_service.CREDIT_STOP_MESSAGE in await _opening(tenant_id, agent_id)

    async with tenant_session(tenant_id) as session:
        restored = await protection.restore_agent(
            session, tenant_id=tenant_id, incident_id=incident_id, agent_id=agent_id
        )
        state = (
            await session.execute(
                text("SELECT state FROM heal_client_incidents WHERE incident_id = :i"),
                {"i": incident_id},
            )
        ).scalar()
    assert restored.lifted is True
    assert state == "resolved"
    assert await _reason(tenant_id, agent_id) is None
    assert agents_service.CREDIT_STOP_MESSAGE not in await _opening(tenant_id, agent_id)


async def test_a_campaign_archived_while_the_line_was_held_is_not_resumed_on_restore() -> None:
    """Restore never brings a campaign back running (F-10): one the client archived while
    the healer held it stays paused, and only the other one counts as resumed."""
    from apps.api.campaigns.archive import archive_campaign

    tenant_id, agent_id, _ = await _published("archived")
    kept, shelved = uuid7(), uuid7()
    async with tenant_session(tenant_id) as session:
        for campaign_id in (kept, shelved):
            await session.execute(
                text(
                    "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification, "
                    "status, concurrency, launched_at, created_at, updated_at) VALUES (:id, :t, "
                    ":a, 'Renewals', 'service', 'running', 1, now(), now(), now())"
                ),
                {"id": campaign_id, "t": tenant_id, "a": agent_id},
            )
    incident_id = await _incident(tenant_id=tenant_id, agent_id=agent_id)
    async with tenant_session(tenant_id) as session:
        held = await protection.protect_agent(
            session, tenant_id=tenant_id, incident_id=incident_id, agent_id=agent_id
        )
    assert held.campaigns_paused == 2
    async with tenant_session(tenant_id) as session:
        await archive_campaign(session, campaign_id=shelved, by=None, realm="client")
    async with tenant_session(tenant_id) as session:
        restored = await protection.restore_agent(
            session, tenant_id=tenant_id, incident_id=incident_id, agent_id=agent_id
        )
        statuses = dict(
            (
                await session.execute(
                    text("SELECT id, status FROM campaigns WHERE id = ANY(:ids)"),
                    {"ids": [kept, shelved]},
                )
            ).all()
        )
    assert statuses == {kept: "running", shelved: "paused"}
    assert restored.campaigns_resumed == 1


async def test_a_campaign_whose_agent_was_archived_while_held_is_not_resumed() -> None:
    tenant_id, agent_id, _ = await _published("gone")
    campaign_id = uuid7()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification, "
                "status, concurrency, launched_at, created_at, updated_at) VALUES (:id, :t, "
                ":a, 'Renewals', 'service', 'running', 1, now(), now(), now())"
            ),
            {"id": campaign_id, "t": tenant_id, "a": agent_id},
        )
    incident_id = await _incident(tenant_id=tenant_id, agent_id=agent_id)
    async with tenant_session(tenant_id) as session:
        await protection.protect_agent(
            session, tenant_id=tenant_id, incident_id=incident_id, agent_id=agent_id
        )
        await session.execute(
            text("UPDATE agents SET status = 'archived', archived_at = now() WHERE id = :a"),
            {"a": agent_id},
        )
    async with tenant_session(tenant_id) as session:
        restored = await protection.restore_agent(
            session, tenant_id=tenant_id, incident_id=incident_id, agent_id=agent_id
        )
        status = (
            await session.execute(
                text("SELECT status FROM campaigns WHERE id = :c"), {"c": campaign_id}
            )
        ).scalar()
    assert (restored.campaigns_resumed, status) == (0, "paused")


async def test_the_wallet_does_not_lift_a_healer_hold() -> None:
    tenant_id, agent_id, _ = await _published("wallet")
    incident_id = await _incident(tenant_id=tenant_id, agent_id=agent_id)
    async with tenant_session(tenant_id) as session:
        await protection.protect_agent(
            session, tenant_id=tenant_id, incident_id=incident_id, agent_id=agent_id
        )
        outcome = await agents_service.reconcile_inbound_answering(
            session, get_engine(), tenant_id=tenant_id, exhausted=False
        )
    assert outcome.withheld >= 1
    assert await _reason(tenant_id, agent_id) == agents_service.INBOUND_SILENCE_HEALER


# --- HTTP -----------------------------------------------------------------------------------


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://api")


async def _owner(tenant_id: UUID) -> str:
    user_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, created_at, updated_at) "
                "VALUES (:id, :email, now(), now())"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO memberships (id, tenant_id, user_id, role, created_at, updated_at) "
                "VALUES (:id, :tid, :uid, 'owner', now(), now())"
            ),
            {"id": uuid.uuid4(), "tid": tenant_id, "uid": user_id},
        )
    return f"dev:client:{user_id}"


async def _admin() -> str:
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops', 'superadmin', now(), now())"
            ),
            {"id": admin_id},
        )
    return f"dev:admin:{admin_id}"


async def test_the_owner_sets_and_clears_a_fallback_phone() -> None:
    tenant_id, _, slug = await _org("phone")
    headers = {"Authorization": f"Bearer {await _owner(tenant_id)}", "X-Org-Slug": slug}
    async with _client() as client:
        refused = await client.put(
            "/v1/healer/fallback-phone", json={"phone_e164": "+14155550100"}, headers=headers
        )
        assert refused.status_code == 422, refused.text
        saved = await client.put(
            "/v1/healer/fallback-phone", json={"phone_e164": "+919000000073"}, headers=headers
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["phone_e164"] == "+919000000073"
        read = await client.get("/v1/healer/fallback-phone", headers=headers)
        assert read.json()["phone_e164"] == "+919000000073"
        cleared = await client.delete("/v1/healer/fallback-phone", headers=headers)
        assert cleared.json()["phone_e164"] is None
    async with tenant_session(tenant_id) as session:
        audited = (
            await session.execute(
                text(
                    "SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action LIKE "
                    "'healer.fallback_phone_%'"
                ),
                {"t": tenant_id},
            )
        ).scalar()
    assert audited == 2


async def test_the_client_reads_its_incidents_in_plain_words() -> None:
    tenant_id, agent_id, slug = await _org("words")
    await _seed(tenant_id, agent_id)
    headers = {"Authorization": f"Bearer {await _owner(tenant_id)}", "X-Org-Slug": slug}
    async with _client() as client:
        response = await client.get("/v1/healer/incidents", headers=headers)
        proposals_read = await client.get("/v1/healer/proposals", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["open"] == 1
    item = body["items"][0]
    assert item["kind"] == "line_protected" and item["headline"]
    assert "9000000071" not in response.text
    assert proposals_read.json()["pending"] == 1


async def test_the_operator_overview_lists_every_playbook() -> None:
    headers = {"Authorization": f"Bearer {await _admin()}"}
    async with _client() as client:
        overview = await client.get("/v1/ops/healer", headers=headers)
        listed = await client.get("/v1/ops/healer/incidents", headers=headers)
        actions = await client.get("/v1/ops/healer/actions", headers=headers)
    assert overview.status_code == 200, overview.text
    keys = {p["key"] for p in overview.json()["playbooks"]}
    assert {"engine_drift", "outbox_replay", "line_protection", "engine_outage"} <= keys
    assert listed.status_code == 200 and actions.status_code == 200


async def test_resolving_needs_the_step_up_word() -> None:
    incident_id = await _incident()
    headers = {"Authorization": f"Bearer {await _admin()}"}
    async with _client() as client:
        response = await client.post(
            f"/v1/ops/healer/incidents/{incident_id}/resolve", headers=headers
        )
    assert response.status_code in (401, 403), response.text


async def test_the_public_status_page_names_no_client() -> None:
    tenant_id, agent_id, _ = await _org("public")
    async with untenanted_session() as session:
        incident_id, _ = await incidents.open_incident(
            session,
            key=incidents.dedupe_key("status_post", uuid.uuid4()),
            playbook="status_post",
            trigger_code="status_post",
            scope="platform",
            tenant_id=tenant_id,
            agent_id=agent_id,
            component="numbers",
            public_title="Some numbers are slow to connect",
        )
    async with _client() as client:
        response = await client.get("/v1/public/status")
    assert response.status_code == 200, response.text
    assert str(tenant_id) not in response.text and str(agent_id) not in response.text
    components = {c["key"]: c["state"] for c in response.json()["components"]}
    assert components["numbers"] == "degraded"
    assert any(i["id"] == str(incident_id) for i in response.json()["incidents"])
    async with untenanted_session() as session:
        await incidents.set_public(session, incident_id, title=None, component=None)
        page = await status.status_page(session)
    assert all(i.id != str(incident_id) for i in page.incidents)


async def test_a_public_problem_always_names_the_component_it_turns_from_operational() -> None:
    """A public incident with no component read "ongoing" while every component read
    operational. Making one public without a component is refused, and one already public
    without a component is not shown."""
    incident_id = await _incident()
    headers = {
        "Authorization": f"Bearer {await _admin()}",
        "X-Confirm-Action": f"post_status:{incident_id}",
    }
    async with _client() as client:
        refused = await client.put(
            f"/v1/ops/healer/incidents/{incident_id}/status",
            json={"title": "Some calls are not connecting"},
            headers=headers,
        )
        assert refused.status_code == 422, refused.text
        assert refused.json()["type"].endswith("/status_component_required")
        async with untenanted_session() as session:
            await incidents.set_public(
                session, incident_id, title="Some calls are not connecting", component=None
            )
        page = (await client.get("/v1/public/status")).json()
    assert all(i["id"] != str(incident_id) for i in page["incidents"])

    async with _client() as client:
        posted = await client.put(
            f"/v1/ops/healer/incidents/{incident_id}/status",
            json={"title": "Some calls are not connecting", "component": "calls"},
            headers=headers,
        )
        assert posted.status_code == 200, posted.text
        page = (await client.get("/v1/public/status")).json()
    assert any(i["id"] == str(incident_id) for i in page["incidents"])
    assert {c["key"]: c["state"] for c in page["components"]}["calls"] != "operational"
    async with untenanted_session() as session:
        await incidents.set_public(session, incident_id, title=None, component=None)


async def _notice_state(row_id: UUID, tenant_id: UUID) -> tuple[Any, Any, Any]:
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT notified_at, notified_by, restored_notified_at "
                    "FROM heal_client_incidents WHERE id = :id"
                ),
                {"id": row_id},
            )
        ).one()
    return row[0], row[1], row[2]


async def test_a_notice_that_reached_nobody_is_retried_and_the_restore_still_goes() -> None:
    """Stamped as plain `dashboard` on a failed send, an incident's restored notice was
    then skipped for good, because `dashboard` marks a quiet row."""
    from apps.workers import healer

    tenant_id, agent_id, _ = await _org("notice")
    incident_id = await _incident(tenant_id=tenant_id, agent_id=agent_id)
    async with tenant_session(tenant_id) as session:
        row_id = await protection.client_incident(
            session,
            tenant_id=tenant_id,
            incident_id=incident_id,
            agent_id=agent_id,
            kind="line_protected",
        )
        await session.execute(
            text("UPDATE heal_client_incidents SET protection = 'forwarded' WHERE id = :id"),
            {"id": row_id},
        )

    # No address on file, so nothing is delivered: inside the window it waits for a retry.
    assert await healer._notify_tenant(tenant_id) == 0
    assert await _notice_state(row_id, tenant_id) == (None, None, None)

    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE heal_client_incidents SET opened_at = now() - interval '2 hours' "
                "WHERE id = :id"
            ),
            {"id": row_id},
        )
    assert await healer._notify_tenant(tenant_id) == 1
    notified_at, notified_by, _ = await _notice_state(row_id, tenant_id)
    assert notified_at is not None
    assert notified_by == "dashboard,undelivered"

    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE heal_client_incidents SET state = 'resolved', "
                "resolved_at = now() - interval '2 hours' WHERE id = :id"
            ),
            {"id": row_id},
        )
    assert await healer._notify_tenant(tenant_id) == 1
    assert (await _notice_state(row_id, tenant_id))[2] is not None


async def test_a_notice_another_tick_is_sending_is_skipped_not_sent_twice() -> None:
    """Two ticks overlapping (one overran its minute) must not both notify one incident."""
    import asyncio

    from apps.workers import healer

    tenant_id, agent_id, _ = await _org("notice-race")
    incident_id = await _incident(tenant_id=tenant_id, agent_id=agent_id)
    async with tenant_session(tenant_id) as session:
        row_id = await protection.client_incident(
            session,
            tenant_id=tenant_id,
            incident_id=incident_id,
            agent_id=agent_id,
            kind="line_protected",
        )
        await session.execute(
            text(
                "UPDATE heal_client_incidents SET protection = 'forwarded', "
                "opened_at = now() - interval '2 hours' WHERE id = :id"
            ),
            {"id": row_id},
        )

    async with tenant_session(tenant_id) as first_tick:
        await first_tick.execute(
            text("SELECT 1 FROM heal_client_incidents WHERE id = :id FOR UPDATE"),
            {"id": row_id},
        )
        assert await asyncio.wait_for(healer._notify_tenant(tenant_id), timeout=10) == 0
    assert await _notice_state(row_id, tenant_id) == (None, None, None)


async def test_accounts_whose_notices_wait_do_not_hold_every_slot_of_a_tick(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from apps.workers import healer

    mine = []
    for n in range(2):
        tenant_id, agent_id, _slug = await _org(f"noticewalk{n}")
        await _seed(tenant_id, agent_id)
        mine.append(tenant_id)
    reached: list[UUID] = []

    async def notify_tenant(tenant_id: UUID, _failures: Any = None) -> int:
        reached.append(tenant_id)
        return 0

    monkeypatch.setattr(healer, "_notify_tenant", notify_tenant)
    monkeypatch.setattr(healer, "NOTICE_BATCH", 1)
    async with untenanted_session() as session:
        waiting = len(
            (
                await session.execute(
                    text(
                        "SELECT DISTINCT tenant_id FROM heal_client_incidents WHERE "
                        "notified_at IS NULL OR (state = 'resolved' AND restored_notified_at "
                        "IS NULL AND notified_by IS DISTINCT FROM 'dashboard')"
                    )
                )
            ).all()
        )
    for _ in range(waiting + 1):
        await healer._deliver_client_notices(Counter())
    assert set(mine) <= set(reached)


def _unused(_: Any) -> None:  # pragma: no cover - keeps the import list honest for mypy
    return None


async def test_a_line_that_breaks_again_is_shown_held_and_the_owner_is_told_again() -> None:
    """A line the healer gave back and held again under the same incident left the client's
    row `resolved`: the screen said it was answering, nobody was told, and the owner could not
    turn it back on."""
    from apps.workers import healer

    tenant_id, agent_id, slug = await _published("again")
    incident_id = await _incident(tenant_id=tenant_id, agent_id=agent_id)
    async with tenant_session(tenant_id) as session:
        await protection.protect_agent(
            session, tenant_id=tenant_id, incident_id=incident_id, agent_id=agent_id
        )
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE heal_client_incidents SET notified_at = now(), notified_by = "
                "'dashboard,email' WHERE incident_id = :i"
            ),
            {"i": incident_id},
        )
        await protection.restore_agent(
            session, tenant_id=tenant_id, incident_id=incident_id, agent_id=agent_id
        )
        await session.execute(
            text(
                "UPDATE heal_client_incidents SET restored_notified_at = now() "
                "WHERE incident_id = :i"
            ),
            {"i": incident_id},
        )
    assert tenant_id not in await healer._notice_tenants(None, 100_000)

    async with tenant_session(tenant_id) as session:
        await protection.protect_agent(
            session, tenant_id=tenant_id, incident_id=incident_id, agent_id=agent_id
        )
    assert tenant_id in await healer._notice_tenants(None, 100_000)
    headers = {"Authorization": f"Bearer {await _owner(tenant_id)}", "X-Org-Slug": slug}
    async with _client() as client:
        listed = (await client.get("/v1/healer/incidents", headers=headers)).json()
        assert listed["open"] == 1
        (item,) = listed["items"]
        assert (item["state"], item["resolved_at"], item["can_restore"]) == ("open", None, True)
        restored = await client.post(f"/v1/healer/incidents/{item['id']}/restore", headers=headers)
    assert restored.status_code == 200, restored.text
    assert await _reason(tenant_id, agent_id) is None


async def test_the_client_list_shows_every_kind_of_incident_the_healer_writes() -> None:
    """A kind the list did not know made the whole Line protection list fail to load: the
    backup-voice kind was missing."""
    from typing import get_args

    tenant_id, agent_id, slug = await _org("kinds")
    kinds = get_args(protection.ClientIncidentKind)
    for kind in kinds:
        incident_id = await _incident(tenant_id=tenant_id, agent_id=agent_id)
        async with tenant_session(tenant_id) as session:
            await protection.client_incident(
                session,
                tenant_id=tenant_id,
                incident_id=incident_id,
                agent_id=agent_id,
                kind=kind,
            )
        # Closed, so it does not wait in the healer's shared batch for another test's tick.
        async with untenanted_session() as session:
            await incidents.close_by_person(session, incident_id)
    headers = {"Authorization": f"Bearer {await _owner(tenant_id)}", "X-Org-Slug": slug}
    async with _client() as client:
        listed = await client.get("/v1/healer/incidents", headers=headers)
    assert listed.status_code == 200, listed.text
    assert {item["kind"] for item in listed.json()["items"]} == set(kinds)
