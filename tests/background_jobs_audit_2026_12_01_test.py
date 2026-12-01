"""Background job reliability (audit wave 2, lane 8, 1 Dec 2026).

Each test fails on the tree before its fix.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.kb.reading import READ_KB_UPLOAD_JOB, queue_read
from apps.workers import interrupted_work
from sqlalchemy import text
from tests.conftest import FakeS3
from tests.kb_read_copy_test import PRICE_PAGE, _pdf, _pdf_upload, _upload_row
from tests.kb_workflow_test import _tenant_with_published_agent

# --- 1. a queued reading is not settled before its job runs -----------------------------


async def _age_reading(tenant_id: UUID, upload_id: object, age: timedelta) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE kb_uploads SET updated_at = :at WHERE id = :id"),
            {"at": datetime.now(UTC) - age, "id": upload_id},
        )


async def _set_message(source_id: object, *, status: str, consumed: bool) -> None:
    async with untenanted_session() as session:
        await session.execute(
            text(
                "UPDATE outbox_messages SET status = :status, "
                "consumed_at = CASE WHEN :consumed THEN now() END "
                "WHERE job = :job AND payload ->> 'source_id' = :sid"
            ),
            {
                "status": status,
                "consumed": consumed,
                "job": READ_KB_UPLOAD_JOB,
                "sid": str(source_id),
            },
        )


async def test_a_reading_still_owed_by_the_outbox_is_not_settled_as_failed(
    s3: FakeS3, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`read_kb_upload` is a bulk job: queued behind a backfill, it starts past the sweep's
    cutoff. Settled `failed` first, the unforced run then answered `already_failed`."""
    tenant_id, _agent = await _tenant_with_published_agent()
    waiting = await _pdf_upload(tenant_id, _pdf(PRICE_PAGE), name="Queued menu")
    async with tenant_session(tenant_id) as session:
        await queue_read(session, tenant_id=tenant_id, source_id=waiting["source_id"], force=False)
    await _age_reading(tenant_id, waiting["id"], timedelta(hours=1))

    async def _only(_now: datetime) -> list[UUID]:
        return [tenant_id]

    monkeypatch.setattr(interrupted_work, "tenants_with_recent_work", _only)

    # Pending, then published with no successful run: the outbox still owes the read.
    for status in ("pending", "published"):
        await _set_message(waiting["source_id"], status=status, consumed=False)
        outcome = await interrupted_work.end_interrupted_work({})
        assert outcome.endswith("readings=0"), status
        assert (await _upload_row(tenant_id, waiting["id"]))["read_state"] == "reading"

    # Dead-lettered: nothing will run it, so the row is settled.
    await _set_message(waiting["source_id"], status="failed", consumed=False)
    outcome = await interrupted_work.end_interrupted_work({})
    assert outcome.endswith("readings=1")
    assert (await _upload_row(tenant_id, waiting["id"]))["read_state"] in ("ready", "failed")


# --- 2. a maintenance window's restoration carries on past one tick ---------------------


class _Budget:
    """Spent after `allow` checks; `allow=None` never spends."""

    def __init__(self, allow: int | None) -> None:
        self.allow = allow
        self.exhausted = False
        self.budget = timedelta(seconds=180)

    def spent(self) -> bool:
        if self.allow is not None:
            if self.allow <= 0:
                self.exhausted = True
            self.allow -= 1
        return self.exhausted


async def test_a_truncated_restoration_is_finished_by_the_next_ticks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Once a window is `completed` no tick reads it as open, so the agents a budget-cut
    restore did not reach kept saying the platform was down, and the campaigns stayed
    paused, for good."""
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from uuid import uuid4

    from apps.api.core.redis import get_redis
    from apps.workers import maintenance

    tenants = sorted((uuid4() for _ in range(3)), key=str)
    window = SimpleNamespace(id=uuid4(), state="active")
    listing = ", ".join(f"'{tenant}'" for tenant in tenants)
    monkeypatch.setattr(
        maintenance,
        "_CALLABLE_TENANTS_SQL",
        text(f"SELECT unnest(CAST(ARRAY[{listing}] AS uuid[]))"),
    )
    opened: list[UUID] = []

    @asynccontextmanager
    async def _recording(tenant_id: UUID):  # type: ignore[no-untyped-def]
        opened.append(tenant_id)
        async with tenant_session(tenant_id) as session:
            yield session

    monkeypatch.setattr(maintenance, "tenant_session", _recording)

    async def _no_open_window(_session: object) -> None:
        return None

    async def _the_window(_session: object, window_id: UUID) -> SimpleNamespace:
        assert window_id == window.id
        return window

    monkeypatch.setattr(maintenance, "read_open_window", _no_open_window)
    monkeypatch.setattr(maintenance, "read_window", _the_window)
    redis = get_redis()
    try:
        await redis.set(maintenance.COMPLETION_OWED_KEY, str(window.id))
        # Two tenants resumed, then the budget is gone: nothing is republished.
        first = await maintenance._restore_fleet(
            window,  # type: ignore[arg-type]
            budget=_Budget(2),  # type: ignore[arg-type]
            verb="completed",
        )
        assert first.endswith("finished=False")
        assert opened == tenants[:2]
        assert await redis.get(maintenance.COMPLETION_OWED_KEY) == str(window.id)

        # The next tick has no open window and carries on where the first stopped.
        opened.clear()
        monkeypatch.setattr(maintenance, "WalkBudget", lambda: _Budget(None))
        second = await maintenance.maintenance_tick({})
        assert second.startswith("restoring") and second.endswith("finished=True")
        # The third tenant's resume, then every tenant's republish walk.
        assert opened[0] == tenants[2]
        assert opened[1:] == tenants
        assert await redis.get(maintenance.COMPLETION_OWED_KEY) is None
        assert await maintenance.maintenance_tick({}) == "no_window"
    finally:
        await redis.delete(maintenance.COMPLETION_OWED_KEY)
        for step in ("campaigns", "scripts"):
            await redis.delete(
                maintenance._RESTORE_CURSOR_KEY.format(window_id=window.id, step=step)
            )


# --- 3. one account's error does not end a pass sweep for the rest ----------------------


@pytest.mark.parametrize("module_name", ["script_heal", "step_outcomes"])
async def test_one_failing_account_does_not_stop_the_pass_sweep(
    monkeypatch: pytest.MonkeyPatch, module_name: str
) -> None:
    import importlib
    from contextlib import asynccontextmanager
    from typing import Any
    from uuid import uuid4

    from apps.api.agents import agent_pass
    from apps.api.core.redis import get_redis
    from apps.workers.fleet_walk import FLEET_CURSOR_KEY

    module = importlib.import_module(f"apps.workers.{module_name}")
    tenants = [uuid4() for _ in range(3)]
    rows = [(str(tenant), "campaign", str(uuid4())) for tenant in tenants]

    class _Result:
        def all(self) -> list[tuple[str, str, str]]:
            return rows

    class _Directory:
        async def execute(self, *_args: Any, **_kwargs: Any) -> _Result:
            return _Result()

    @asynccontextmanager
    async def _admin():  # type: ignore[no-untyped-def]
        yield _Directory()

    queued_for: list[UUID] = []

    async def _queue(_session: Any, _slot: Any, *, tenant_id: UUID, row_id: UUID) -> bool:
        if tenant_id == tenants[0]:
            raise RuntimeError("lock timeout")
        queued_for.append(tenant_id)
        return True

    async def _allowed(_session: Any, *, tenant_id: UUID) -> bool:
        return True

    monkeypatch.setattr(module, "admin_session", _admin)
    monkeypatch.setattr(agent_pass, "queue", _queue)
    monkeypatch.setattr(module, "account_content_may_reach_models", _allowed)
    cursor = FLEET_CURSOR_KEY.format(walk=module.SWEEP_JOB)
    await get_redis().delete(cursor)
    try:
        sweep = getattr(module, f"sweep_{module_name}")
        outcome = await sweep({})
    finally:
        await get_redis().delete(cursor)
    assert sorted(queued_for, key=str) == sorted(tenants[1:], key=str)
    assert outcome.endswith("queued=2 failed=1")


# --- 4. one line the outage restore cannot give back does not hold every other ----------


async def test_the_outage_restore_gives_back_every_line_it_can(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`restore_agent` publishes. One agent whose publish was refused ended the walk, so
    every account after it stayed held, and the incident never resolved."""
    from types import SimpleNamespace
    from typing import Any

    from apps.api.healer import protection
    from apps.workers import healer
    from tests.healer_flow_test import _incident, _org

    first, first_agent, _ = await _org("w2l8a")
    second, second_agent, _ = await _org("w2l8b")
    incident_id = await _incident(tenant_id=first, agent_id=first_agent)
    for tenant_id, agent_id in ((first, first_agent), (second, second_agent)):
        async with tenant_session(tenant_id) as session:
            await protection.client_incident(
                session,
                tenant_id=tenant_id,
                incident_id=incident_id,
                agent_id=agent_id,
                kind="platform_outage",
            )
    restored: list[UUID] = []

    async def _restore(_session: Any, *, tenant_id: UUID, incident_id: UUID, agent_id: UUID) -> Any:
        if agent_id == first_agent:
            raise RuntimeError("publish refused")
        restored.append(agent_id)
        return SimpleNamespace()

    async def _tenants() -> list[UUID]:
        return [first, second]

    monkeypatch.setattr(protection, "restore_agent", _restore)
    monkeypatch.setattr(healer, "_platform_tenants", _tenants)
    incident = SimpleNamespace(id=incident_id, playbook="engine_outage")
    failed = await healer._restore_platform(
        incident,  # type: ignore[arg-type]
        actor_type="healer",
        actor_id=None,
    )
    assert failed == 1
    assert restored == [second_agent]


# --- 5. the stalled-pipeline alarm stops inside its budget and says so ------------------


async def test_the_stall_probe_stops_inside_its_budget_and_counts_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from typing import Any
    from uuid import uuid4

    from apps.api.core.redis import get_redis
    from apps.workers import dispatcher
    from apps.workers.fleet_walk import FLEET_CURSOR_KEY

    tenants = [uuid4() for _ in range(3)]
    alerts: list[str] = []

    async def _tenants() -> list[UUID]:
        return tenants

    def _alert(_stage: str, _code: str, *, detail: str = "", **_: Any) -> None:
        alerts.append(detail)

    monkeypatch.setattr(dispatcher, "callable_tenants", _tenants)
    monkeypatch.setattr(dispatcher, "WalkBudget", lambda: _Budget(1))
    monkeypatch.setattr(dispatcher, "alert", _alert)
    cursor = FLEET_CURSOR_KEY.format(walk="stalled_pipeline")
    await get_redis().delete(cursor)
    try:
        outcome = await dispatcher.report_stalled_pipeline({})
    finally:
        await get_redis().delete(cursor)
    assert outcome == "stalled=0 unreached=2"
    assert alerts and "2 of 3 tenant(s) could not be probed" in alerts[0]


# --- 6. the API activity retention sweep reaches the tail ------------------------------


async def test_the_api_activity_sweep_resumes_and_contains_one_failing_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The nightly sweep walked every organization with no budget and no isolation: past
    `job_timeout`, or on one account's error, the same tail kept its rows past 30 days."""
    from typing import Any
    from uuid import uuid4

    from apps.api.core.redis import get_redis
    from apps.api.public_api import activity
    from apps.workers import api_requests
    from apps.workers.fleet_walk import FLEET_CURSOR_KEY

    tenants = sorted((uuid4() for _ in range(3)), key=str)
    swept: list[UUID] = []
    alerts: list[str] = []

    async def _directory() -> list[UUID]:
        return tenants

    async def _sweep(tenant_id: UUID, *, cutoff: datetime) -> int:
        if tenant_id == tenants[0]:
            raise RuntimeError("lock timeout")
        swept.append(tenant_id)
        return 1

    def _alert(_stage: str, _code: str, *, detail: str = "", **_: Any) -> None:
        alerts.append(detail)

    monkeypatch.setattr(activity, "sweep_directory", _directory)
    monkeypatch.setattr(activity, "sweep_tenant_expired", _sweep)
    monkeypatch.setattr(api_requests, "alert", _alert)
    monkeypatch.setattr(api_requests, "WalkBudget", lambda: _Budget(2))
    cursor = FLEET_CURSOR_KEY.format(walk="api_requests_sweep")
    await get_redis().delete(cursor)
    try:
        # The first night: the failing account, one more, then the budget is gone.
        assert await api_requests.sweep_api_requests({}) == 1
        assert swept == [tenants[1]]
        assert alerts and "reached 2 of 3" in alerts[0] and "failed on 1" in alerts[0]
        # The next night starts after the last account reached.
        assert await api_requests.sweep_api_requests({}) == 1
        assert swept == [tenants[1], tenants[2]]
    finally:
        await get_redis().delete(cursor)


# --- 7. a truncated weekly digest does not starve the same tail every week ---------------


async def test_a_truncated_digest_week_resumes_after_the_last_agent_reached(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from typing import Any
    from uuid import uuid4

    from apps.api.core.redis import get_redis
    from apps.workers import kb_aggregation
    from apps.workers.fleet_walk import FLEET_CURSOR_KEY

    tenant = uuid4()
    agents = sorted((uuid4() for _ in range(2)), key=str)
    rows = ", ".join(f"(CAST('{tenant}' AS uuid), CAST('{agent}' AS uuid))" for agent in agents)
    monkeypatch.setattr(
        kb_aggregation,
        "_LIVE_AGENTS_SQL",
        f"SELECT * FROM (VALUES {rows}) v(t, a) ORDER BY a LIMIT :limit",
    )
    reached: list[UUID] = []

    async def _digest(target: Any, **_: Any) -> str:
        reached.append(target.agent_id)
        return "skipped"

    monkeypatch.setattr(kb_aggregation, "_digest_one", _digest)
    monkeypatch.setattr(kb_aggregation, "alert", lambda *_a, **_k: None)
    monkeypatch.setattr(kb_aggregation, "WalkBudget", lambda: _Budget(1))
    cursor = FLEET_CURSOR_KEY.format(walk="kb_digest")
    await get_redis().delete(cursor)
    try:
        await kb_aggregation._sweep(datetime.now(UTC))
        await kb_aggregation._sweep(datetime.now(UTC))
    finally:
        await get_redis().delete(cursor)
    assert reached == agents


# --- 8. tenants stuck owing a workspace do not hide the ones behind them ----------------


async def test_the_workspace_sweep_rotates_past_tenants_that_stay_owed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from typing import Any
    from uuid import uuid4

    from apps.api.core.redis import get_redis
    from apps.workers import engine_workspaces
    from apps.workers.fleet_walk import FLEET_CURSOR_KEY

    tenants = sorted((uuid4() for _ in range(3)), key=str)

    class _Result:
        def all(self) -> list[tuple[UUID, bool]]:
            return [(tenant, True) for tenant in tenants]

    class _Directory:
        async def execute(self, *_args: Any, **_kwargs: Any) -> _Result:
            return _Result()

    @asynccontextmanager
    async def _admin():  # type: ignore[no-untyped-def]
        yield _Directory()

    async def _workspaces() -> list[SimpleNamespace]:
        # Every tenant's provisioning keeps failing, so every tenant stays owed.
        return [SimpleNamespace(tenant_id=tenant, status="failed") for tenant in tenants]

    queued: list[UUID] = []

    async def _queue(_session: Any, *, tenant_id: UUID) -> bool:
        queued.append(tenant_id)
        return True

    monkeypatch.setattr(engine_workspaces, "engine_has_workspaces", lambda: True)
    monkeypatch.setattr(engine_workspaces, "admin_session", _admin)
    monkeypatch.setattr(engine_workspaces, "workspace_directory", _workspaces)
    monkeypatch.setattr(engine_workspaces, "queue_workspace_provisioning", _queue)
    monkeypatch.setattr(engine_workspaces, "PROVISION_SWEEP_BUDGET", 2)
    cursor = FLEET_CURSOR_KEY.format(walk="engine_workspace_sweep")
    await get_redis().delete(cursor)
    try:
        await engine_workspaces.retry_engine_workspaces({})
        await engine_workspaces.retry_engine_workspaces({})
    finally:
        await get_redis().delete(cursor)
    assert queued[:2] == tenants[:2]
    assert queued[2] == tenants[2]
