"""A paying account's test calls (D-859, D-1020): an account that has paid, and numbers of its
own it can call out from, for tests of where its test calls ring from."""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

import pytest
from apps.api.agents import trial_calls
from apps.api.db.session import tenant_session
from apps.api.engine import get_engine
from calevate_shared.call_script import CallScript
from sqlalchemy import text
from tests.trial_call_placement_test import Line, _account

SCRIPT = CallScript(opening_line="Namaste, Trial Tea House calling about your order.")


async def paid_account(line: Line, monkeypatch: pytest.MonkeyPatch) -> tuple[UUID, UUID, Any]:
    """A trial account that has made its first payment, its agent published."""
    tenant_id, agent_id, principal = await _account(line)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE organizations SET first_paid_at = now(), first_paid_via = 'manual_topup' "
                "WHERE id = :t"
            ),
            {"t": tenant_id},
        )
    # A test call from the client's own number is offered only on an engine that places real
    # calls; the test deployment's is the fake.
    monkeypatch.setattr(trial_calls, "TRIAL_CALL_ENGINES", frozenset({get_engine().name}))
    return tenant_id, agent_id, principal


async def paid_without_engine_agent(
    line: Line, monkeypatch: pytest.MonkeyPatch
) -> tuple[UUID, UUID, Any]:
    """A paying account whose agent holds no engine agent of its own (D-1019)."""
    tenant_id, agent_id, principal = await paid_account(line, monkeypatch)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET engine_agent_ref = NULL WHERE id = :a"), {"a": agent_id}
        )
    return tenant_id, agent_id, principal


async def own_number(tenant_id: UUID, *, line_id: UUID | None = None) -> UUID:
    """A number of the client's it can call out from, answering `line_id`."""
    number_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO phone_numbers (id, tenant_id, e164, series, direction, "
                "engine_number_ref, inbound_line_id, created_at, updated_at) VALUES (:id, :t, "
                ":e, '160', 'both', :ref, :line, now(), now())"
            ),
            {
                "id": number_id,
                "t": tenant_id,
                "e": f"+9180{uuid.uuid4().int % 100000000:08d}",
                "ref": f"num_{uuid.uuid4().hex[:8]}",
                "line": line_id,
            },
        )
    return number_id


__all__ = ["SCRIPT", "own_number", "paid_account", "paid_without_engine_agent"]
