"""Restoring an archived agent republishes it before it counts as ready.

`paused` is the ready state (D-838), and the engine holds an archived agent as it was last
published, so a restore that only moved the status left a ready agent the engine held stale.
The restore republishes in the same transaction, and a refused publish leaves the agent
archived with the publish's problem as the answer. Both restore paths are driven: the agents
route and Pip's `agent_restore` executor.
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


async def _archived_agent() -> tuple[FakeEngine, list[str], uuid.UUID, uuid.UUID, str, str]:
    """A published agent, then archived, with the agent writes made from now on counted."""
    engine = _fresh_engine()
    tenant_id, agent_id, token = await _tenant()
    await _write_script(tenant_id, agent_id)
    assert (await _move(token, agent_id, "prepare"))[0] == 200
    code, body = await _move(token, agent_id, "archive")
    assert code == 200, body
    updates: list[str] = []
    real = engine.update_agent

    async def counting(ref: str, cfg: Any) -> None:
        updates.append(ref)
        await real(ref, cfg)

    setattr(engine, "update_agent", counting)  # noqa: B010 - an instance spy, not a patch
    return engine, updates, tenant_id, agent_id, token, await _engine_ref(tenant_id, agent_id)


async def test_a_restore_republishes_the_agent_before_it_is_ready() -> None:
    _engine, updates, tenant_id, agent_id, token, ref = await _archived_agent()

    code, body = await _move(token, agent_id, "restore")
    assert code == 200, body
    assert (body["status"], body["changed"]) == ("paused", True)
    assert await _status(tenant_id, agent_id) == ("paused", None)
    assert updates == [ref], "the restored agent came back ready without a republish"
    assert await _restored_audits(tenant_id, agent_id) == 1


async def test_a_refused_republish_leaves_the_agent_archived_with_the_publish_problem(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, _updates, tenant_id, agent_id, token, _ref = await _archived_agent()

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
    engine, updates, tenant_id, agent_id, _token, ref = await _archived_agent()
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
    async with tenant_session(tenant_id) as session:
        executed = await _execute_restore(session, actor, args)
    assert executed.applied
    assert (await _status(tenant_id, agent_id))[0] == "paused"
    assert updates == [ref]
