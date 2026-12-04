"""Our own ring that checks a forwarded number (`calls.forwarding_test_id`) is nobody's call: Pip
does not count it or diagnose with it, and Training does not learn from it."""

from __future__ import annotations

import json
import uuid
from typing import Any
from uuid import UUID

import pytest
from apps.api.agents import test_conversations
from apps.api.copilot import context, diagnostics, service, set_actions, tools
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session
from apps.api.teach import struggles, test_cases
from sqlalchemy import text
from tests.api_security_test import _make_tenant
from tests.forwarding_fixtures import add_line, give_calevate_number


async def _ring(tenant_id: UUID, agent_id: UUID, *, check: UUID | None) -> UUID:
    """An answered call of 10 minutes that needed the business, or our check of the number."""
    call_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, status, "
                "started_at, ended_at, duration_s, outcome_tag, next_step, next_step_by, "
                "forwarding_test_id) VALUES (:i, :t, :a, :e, 'inbound', 'completed', now(), "
                "now(), 600, 'needs_you', 'Call them.', 'business', :f)"
            ),
            {"i": call_id, "t": tenant_id, "a": agent_id, "e": f"x_{call_id}", "f": check},
        )
        await session.execute(
            text(
                "INSERT INTO call_extractions (id, tenant_id, call_id, schema_version, data, "
                "valid, out_of_scope) VALUES (:i, :t, :c, 1, '{}'::jsonb, true, true)"
            ),
            {"i": uuid.uuid4(), "t": tenant_id, "c": call_id},
        )
    return call_id


async def _seen(tenant_id: UUID, agent_id: UUID) -> dict[str, Any]:
    async with tenant_session(tenant_id) as session:
        live = await context.read_live_state(session, tenant_id=tenant_id)
        return {
            "today": live.counts.calls_today,
            "estimate": (await set_actions.dial_estimate(session, agent_id=agent_id, calls=1)).note,
            "struggles": len(await struggles.list_struggles(session, agent_id=agent_id)),
            "real": await test_conversations.count_real_calls(session, agent_id),
        }


async def test_a_check_of_a_forwarded_number_changes_nothing_pip_or_training_counts() -> None:
    tenant_id, _slug, _token = await _make_tenant()
    async with tenant_session(tenant_id) as session:
        agent_id = (await session.execute(text("SELECT id FROM agents LIMIT 1"))).scalar_one()
    await give_calevate_number(tenant_id, agent_id)
    line = await add_line(tenant_id, ring_seconds=20)
    check_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO forwarding_tests (id, tenant_id, line_id, status, settled_at) "
                "VALUES (:i, :t, :l, 'settled', now())"
            ),
            {"i": check_id, "t": tenant_id, "l": line.id},
        )
    before = await _seen(tenant_id, agent_id)
    check_call = await _ring(tenant_id, agent_id, check=check_id)
    assert await _seen(tenant_id, agent_id) == before
    async with tenant_session(tenant_id) as session:
        with pytest.raises(ProblemError):
            await test_cases.draft_from_call(session, check_call)

    # The same ring from a caller does count, so the sameness above is the filter's doing.
    real_call = await _ring(tenant_id, agent_id, check=None)
    after = await _seen(tenant_id, agent_id)
    assert all(after[key] != before[key] for key in before)
    async with tenant_session(tenant_id) as session:
        assert (await test_cases.draft_from_call(session, real_call)).agent_id == agent_id


async def test_pip_says_nothing_is_sent_for_a_check() -> None:
    tenant_id, _slug, _token = await _make_tenant()
    async with tenant_session(tenant_id) as session:
        agent_id = (await session.execute(text("SELECT id FROM agents LIMIT 1"))).scalar_one()
    await give_calevate_number(tenant_id, agent_id)
    line = await add_line(tenant_id, ring_seconds=20)
    check_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO forwarding_tests (id, tenant_id, line_id, status, settled_at) "
                "VALUES (:i, :t, :l, 'settled', now())"
            ),
            {"i": check_id, "t": tenant_id, "l": line.id},
        )
    call_id = await _ring(tenant_id, agent_id, check=check_id)
    result = await tools.run_read_tool(
        "delivery_diagnose",
        json.dumps({"channel": "sheet", "call_id": str(call_id)}),
        context=tools.ToolContext(tenant_id=tenant_id, role="owner"),
        registry=service._read_tool_registry("client"),
    )
    assert isinstance(result, diagnostics.DiagnosisText)
    sent = next(c for c in result.diagnosis.checks if c.key == "this_call")
    assert sent.status == "ok" and "forwarded number" in sent.detail
