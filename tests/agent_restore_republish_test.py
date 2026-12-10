"""Restoring an archived agent republishes it before it counts as ready.

`paused` is the ready state (D-838), so a restore that only moved the status left a ready
agent the engine still held as it was when archived. The restore republishes in the same
transaction, and a refused publish leaves the agent archived with the publish's problem as
the answer. Both restore paths are driven: the agents route and Pip's `agent_restore`
executor.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from apps.api.copilot.actions import ToolActor
from apps.api.copilot.agent_setup_actions import _execute_restore
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session
from apps.api.engine.fake import FakeEngine
from sqlalchemy import text
from tests.agent_lifecycle_test import _code, _fresh_engine, _move, _status, _tenant, _write_script


async def _engine_ref(tenant_id: uuid.UUID, agent_id: uuid.UUID) -> str:
    async with tenant_session(tenant_id) as session:
        ref = (
            await session.execute(
                text("SELECT engine_agent_ref FROM agents WHERE id = :a"), {"a": agent_id}
            )
        ).scalar()
    assert ref, "the fixture agent holds no engine agent"
    return str(ref)


async def _restored_audits(tenant_id: uuid.UUID, agent_id: uuid.UUID) -> int:
    async with tenant_session(tenant_id) as session:
        return int(
            (
                await session.execute(
                    text(
                        "SELECT count(*) FROM audit_log WHERE action = 'agent.restored' "
                        "AND object_id = :a"
                    ),
                    {"a": str(agent_id)},
                )
            ).scalar_one()
        )


async def _archived_agent() -> tuple[FakeEngine, uuid.UUID, uuid.UUID, str, str]:
    """A published agent, then archived."""
    engine = _fresh_engine()
    tenant_id, agent_id, token = await _tenant()
    await _write_script(tenant_id, agent_id)
    assert (await _move(token, agent_id, "prepare"))[0] == 200
    code, body = await _move(token, agent_id, "archive")
    assert code == 200, body
    return engine, tenant_id, agent_id, token, await _engine_ref(tenant_id, agent_id)


def _updates(monkeypatch: pytest.MonkeyPatch, engine: FakeEngine) -> list[str]:
    """The refs the engine is sent an update for from here on."""
    sent: list[str] = []
    update = engine.update_agent

    async def recording(ref: str, cfg: Any) -> None:
        sent.append(ref)
        await update(ref, cfg)

    monkeypatch.setattr(engine, "update_agent", recording)
    return sent


async def test_a_restore_republishes_the_agent_before_it_is_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, tenant_id, agent_id, token, ref = await _archived_agent()
    updates = _updates(monkeypatch, engine)

    code, body = await _move(token, agent_id, "restore")
    assert code == 200, body
    assert (body["status"], body["changed"]) == ("paused", True)
    assert await _status(tenant_id, agent_id) == ("paused", None)
    assert ref in updates, "the restored agent came back ready without being republished"
    assert await _restored_audits(tenant_id, agent_id) == 1


async def test_a_refused_republish_leaves_the_agent_archived_with_the_publish_problem(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, tenant_id, agent_id, token, _ref = await _archived_agent()

    async def refuse(_ref: str, _cfg: Any) -> None:
        raise ProblemError.business_rule(
            "engine_refused_for_test", "The calling system would not take this agent."
        )

    monkeypatch.setattr(engine, "update_agent", refuse)
    code, body = await _move(token, agent_id, "restore")
    assert (code, _code(body)) == (422, "engine_refused_for_test"), body
    status, archived_at = await _status(tenant_id, agent_id)
    assert status == "archived", "a failed republish left the agent ready"
    assert archived_at is not None
    assert await _restored_audits(tenant_id, agent_id) == 0, "a refused restore was audited"


async def test_pips_restore_republishes_and_a_refusal_keeps_it_archived(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, tenant_id, agent_id, _token, ref = await _archived_agent()
    actor = ToolActor(tenant_id=tenant_id, user_id=uuid.uuid4(), role="owner", impersonating=False)
    args = {"agent_id": str(agent_id)}
    update = engine.update_agent

    async def refuse(_ref: str, _cfg: Any) -> None:
        raise ProblemError.business_rule(
            "engine_refused_for_test", "The calling system would not take this agent."
        )

    monkeypatch.setattr(engine, "update_agent", refuse)
    with pytest.raises(ProblemError) as refused:
        async with tenant_session(tenant_id) as session:
            await _execute_restore(session, actor, args)
    assert refused.value.code == "engine_refused_for_test"
    assert (await _status(tenant_id, agent_id))[0] == "archived"

    monkeypatch.setattr(engine, "update_agent", update)
    updates = _updates(monkeypatch, engine)
    async with tenant_session(tenant_id) as session:
        executed = await _execute_restore(session, actor, args)
    assert executed.applied
    assert (await _status(tenant_id, agent_id))[0] == "paused"
    assert ref in updates
