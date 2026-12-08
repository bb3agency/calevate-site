"""D-1116: the Try it chat opens before the agreements; nothing that reaches a phone does.

A typed chat holds what the owner typed and what their own agent said, with no caller in it,
so getting an agent ready for it and refreshing the "Just the business" copy it talks to are
not asked the agreements. Going live, a test call's copy and every dial still are: those are
the paths that put the agent where a person's data reaches it.
"""

from __future__ import annotations

import uuid

import pytest
from apps.api.agents import paid_test_calls
from apps.api.compliance.service import account_dial_blockers
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.legal.service import AGREEMENTS_RULE
from sqlalchemy import text
from tests.agent_lifecycle_test import _code, _fresh_engine, _write_script
from tests.agent_ready_state_test import _agent, _post
from tests.conftest import create_org_with_receptionist

pytestmark = [pytest.mark.rls]


async def _tenant_without_agreements() -> tuple[uuid.UUID, uuid.UUID, str]:
    """(tenant, receptionist, owner bearer) for an account that has accepted nothing."""
    created = await create_org_with_receptionist(
        name="Unsigned Clinic",
        slug=f"unsigned-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id = uuid.UUID(str(created["id"]))
    agent_id = uuid.UUID(str(created["agent_id"]))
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
    await _write_script(tenant_id, agent_id)
    return tenant_id, agent_id, f"dev:client:{user_id}"


async def test_an_agent_is_got_ready_for_the_chat_without_the_agreements() -> None:
    _fresh_engine()
    tenant_id, agent_id, token = await _tenant_without_agreements()

    code, body = await _post(token, f"/v1/agents/{agent_id}/prepare")
    assert code == 200, body
    row = await _agent(tenant_id, agent_id)
    assert row.status == "paused" and row.engine_agent_ref, "the chat has nothing to talk to"

    # Republished as it stands (what a script edit of a ready agent does): still not asked.
    code, body = await _post(token, f"/v1/agents/{agent_id}/prepare")
    assert (code, body["status"]) == (200, "paused"), body


async def test_going_live_is_still_refused_without_the_agreements() -> None:
    _fresh_engine()
    tenant_id, agent_id, token = await _tenant_without_agreements()
    code, _ = await _post(token, f"/v1/agents/{agent_id}/prepare")
    assert code == 200

    code, body = await _post(token, f"/v1/agents/{agent_id}/activate")
    assert (code, _code(body)) == (409, AGREEMENTS_RULE), body
    assert (await _agent(tenant_id, agent_id)).status == "paused"


async def test_the_chat_copy_opens_but_a_test_calls_copy_does_not() -> None:
    _fresh_engine()
    tenant_id, agent_id, _ = await _tenant_without_agreements()

    ref = await paid_test_calls.business_copy_ref(tenant_id=tenant_id, agent_id=agent_id)
    assert ref, "the chat's business-only copy was not made"

    # The same copy, refreshed for a test call: refused before it is republished.
    with pytest.raises(ProblemError) as refused:
        await paid_test_calls.refresh_test_copy(
            tenant_id=tenant_id, agent_id=agent_id, business=True
        )
    assert refused.value.code == AGREEMENTS_RULE
    with pytest.raises(ProblemError) as refused:
        await paid_test_calls.refresh_test_copy(tenant_id=tenant_id, agent_id=agent_id)
    assert refused.value.code == AGREEMENTS_RULE


async def test_every_dial_test_calls_included_is_still_refused() -> None:
    _fresh_engine()
    tenant_id, agent_id, token = await _tenant_without_agreements()
    code, _ = await _post(token, f"/v1/agents/{agent_id}/prepare")
    assert code == 200

    async with tenant_session(tenant_id) as session:
        for trial_call in (True, False):
            rules = [
                rule
                for rule, _ in await account_dial_blockers(
                    session, tenant_id=tenant_id, trial_call=trial_call
                )
            ]
            assert AGREEMENTS_RULE in rules, (trial_call, rules)
