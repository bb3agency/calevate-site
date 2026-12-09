"""What happens between a change being shown and being made: an approval from a background
task is planned again from what it kept, a confirm finds the thing changed, a refusal is
logged while its own transaction holds locks."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from dataclasses import replace
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from tests.api_security_test import _make_tenant

from apps.api.copilot import jobs, write_tools
from apps.api.copilot.actions import ToolActor
from apps.api.core.context import Principal
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session
from apps.api.main import app
from apps.api.tenancy.business_profile import Faq
from apps.api.tenancy.profile_service import ProfilePatch, save_profile


def _user_of(token: str) -> UUID:
    return UUID(token.rsplit(":", 1)[1])


def _principal(tenant_id: UUID, token: str) -> Principal:
    return Principal(realm="client", user_id=_user_of(token), tenant_id=tenant_id, role="owner")


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://api")


def _headers(token: str, slug: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-Org-Slug": slug}


async def _one(tenant_id: UUID, sql: str, **params: Any) -> Any:
    async with tenant_session(tenant_id) as session:
        return (await session.execute(text(sql), params)).first()


async def _stage(
    tenant_id: UUID, token: str, name: str, args: Mapping[str, Any], *, job_id: UUID | None = None
) -> write_tools.StagedApproval:
    if job_id is None:
        async with tenant_session(tenant_id) as session:
            job_id = (
                await jobs.create_job(
                    session,
                    tenant_id=tenant_id,
                    user_id=_user_of(token),
                    goal="tidy up",
                    screen_route="/c/{slug}/leads",
                )
            ).id
    return await write_tools.stage_for_approval(
        name, json.dumps(args), principal=_principal(tenant_id, token), job_id=job_id
    )


async def _approve(token: str, slug: str, action_id: UUID) -> Any:
    """The preview the person reads, then Approve."""
    async with _client() as http:
        shown = await http.get(
            f"/v1/copilot/approvals/{action_id}/preview", headers=_headers(token, slug)
        )
        assert shown.status_code == 200, shown.text
        assert shown.json()["still_applies"] is True, shown.json()
        done = await http.post(
            f"/v1/copilot/approvals/{action_id}/approve", headers=_headers(token, slug)
        )
    assert done.status_code == 200, done.text
    assert done.json()["applied"] is True, done.json()
    return done.json()


async def _undo(token: str, slug: str, action_id: UUID) -> Any:
    async with _client() as http:
        return await http.post(
            f"/v1/copilot/actions/{action_id}/undo", headers=_headers(token, slug)
        )


async def test_a_lead_source_change_from_a_task_can_be_approved_and_undone() -> None:
    tenant_id, slug, token = await _make_tenant()
    source_id = uuid4()
    await _one(
        tenant_id,
        "INSERT INTO inbound_webhooks (id, tenant_id, source, secret_ref, mapping, active, "
        "created_at, updated_at) SELECT :i, :t, 'custom', 'x', CAST(:m AS jsonb), true, "
        "now(), now() RETURNING id",
        i=source_id,
        t=tenant_id,
        m=json.dumps({"phone": "Mobile"}),
    )
    staged = await _stage(
        tenant_id,
        token,
        "lead_source_mapping",
        {
            "lead_source_id": str(source_id),
            "fields": [{"field": "phone", "form_field": "Phone"}],
        },
    )
    await _approve(token, slug, staged.action_id)
    assert (await _one(tenant_id, "SELECT mapping FROM inbound_webhooks"))[0] == {"phone": "Phone"}
    assert (await _undo(token, slug, staged.action_id)).status_code == 200
    assert (await _one(tenant_id, "SELECT mapping FROM inbound_webhooks"))[0] == {"phone": "Mobile"}


async def test_calling_rules_from_a_task_can_be_approved() -> None:
    tenant_id, slug, token = await _make_tenant()
    staged = await _stage(
        tenant_id,
        token,
        "lead_calling_rules",
        {
            "hours_start": "10:00",
            "hours_end": None,
            "days": None,
            "after_hours": None,
            "detect_machines": None,
        },
    )
    await _approve(token, slug, staged.action_id)
    row = await _one(tenant_id, "SELECT hours_start FROM lead_call_policies")
    assert str(row[0]).startswith("10:00")


async def test_a_number_added_by_hand_comes_off_do_not_call_from_a_task() -> None:
    tenant_id, slug, token = await _make_tenant()
    lead_id = (await _one(tenant_id, "SELECT id FROM leads LIMIT 1"))[0]
    added = await _stage(tenant_id, token, "dnc_add", {"lead_id": str(lead_id), "reason": "manual"})
    await _approve(token, slug, added.action_id)
    staged = await _stage(tenant_id, token, "dnc_remove", {"lead_id": str(lead_id)})
    await _approve(token, slug, staged.action_id)
    left = await _one(tenant_id, "SELECT count(*) FROM dnc_list WHERE tenant_id = :t", t=tenant_id)
    assert left[0] == 0


async def test_undo_of_an_approved_new_agent_removes_that_agent() -> None:
    """The agent has no id until the approval runs, and Undo finds it by that id."""
    tenant_id, slug, token = await _make_tenant()
    staged = await _stage(
        tenant_id,
        token,
        "agent_create",
        {
            "name": "From a task",
            "direction": "inbound",
            "language_primary": "en-IN",
            "job": None,
        },
    )
    done = await _approve(token, slug, staged.action_id)
    made = await _one(tenant_id, "SELECT id FROM agents WHERE name = 'From a task'")
    assert done["object_id"] == str(made[0])
    undone = await _undo(token, slug, staged.action_id)
    assert undone.status_code == 200, undone.text
    row = await _one(tenant_id, "SELECT status FROM agents WHERE id = :i", i=made[0])
    assert row[0] == "archived"


async def test_a_task_that_starts_again_leaves_one_approval_for_one_change() -> None:
    tenant_id, _slug, token = await _make_tenant()
    lead_id = str((await _one(tenant_id, "SELECT id FROM leads LIMIT 1"))[0])
    async with tenant_session(tenant_id) as session:
        job = await jobs.create_job(
            session,
            tenant_id=tenant_id,
            user_id=_user_of(token),
            goal="tidy up",
            screen_route="/c/{slug}/leads",
        )
    one = {"lead_id": lead_id, "status": "won"}
    many = {"lens": None, "lead_ids": [lead_id], "action": "status", "status": "lost"}
    for name, args in (("lead_set_status", one), ("leads_bulk_update", many)):
        first = await _stage(tenant_id, token, name, args, job_id=job.id)
        again = await _stage(tenant_id, token, name, args, job_id=job.id)
        assert again.action_id == first.action_id, name
    other = await _stage(
        tenant_id, token, "lead_set_status", {**one, "status": "lost"}, job_id=job.id
    )
    count = await _one(
        tenant_id, "SELECT count(*) FROM copilot_actions WHERE job_id = :j", j=job.id
    )
    assert count[0] == 3
    assert other.action_id


async def test_a_staged_call_keeps_its_attempt_however_often_it_is_planned_again() -> None:
    """Approve pressed again after a failed commit must not ring the person twice."""
    tenant_id, _slug, token = await _make_tenant()
    real = write_tools.tool_named("call_place")
    assert real is not None and real.replans_as_asked

    async def plan(
        session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
    ) -> write_tools.Plan:
        del session, actor
        assert "attempt" not in args
        return write_tools.Plan(
            object_id="",
            title="t",
            summary="s",
            current=None,
            proposed="p",
            cost=None,
            reversal="r",
            args={**args, "attempt": str(uuid4())},
        )

    tool = replace(real, plan=plan)
    actor = write_tools.actor_for(_principal(tenant_id, token))
    assert actor is not None
    async with tenant_session(tenant_id) as session:
        pending = {"phone": "9800000000", "attempt": "kept"}
        planned = await write_tools.replan_staged(session, actor, tool, pending)
    assert planned.args == pending


async def test_a_confirm_that_no_longer_applies_says_so_and_changes_nothing() -> None:
    """The owner answered the same question on the page while the card was open."""
    tenant_id, slug, token = await _make_tenant()
    actor = write_tools.actor_for(_principal(tenant_id, token))
    proposal = await write_tools.plan_write(
        "business_faqs_add",
        json.dumps({"faqs": [{"question": "Is there parking?", "answer": "Yes, behind us."}]}),
        actor=actor,
    )
    async with tenant_session(tenant_id) as session:
        await save_profile(
            session,
            tenant_id=tenant_id,
            patch=ProfilePatch(faqs=[Faq(question="Is there parking?", answer="On the street.")]),
            user_id=_user_of(token),
        )
    async with _client() as http:
        answered = await http.post(
            "/v1/copilot/confirm", json={"token": proposal.token}, headers=_headers(token, slug)
        )
    assert answered.status_code == 409, answered.text
    assert "copilot_change_outdated" in answered.text


async def test_a_refusal_is_logged_while_the_account_row_was_locked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, _slug, token = await _make_tenant()
    lead_id = (await _one(tenant_id, "SELECT id FROM leads LIMIT 1"))[0]
    principal = _principal(tenant_id, token)
    proposal = await write_tools.plan_write(
        "dnc_add",
        json.dumps({"lead_id": str(lead_id), "reason": "manual"}),
        actor=write_tools.actor_for(principal),
    )

    async def refuses(session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]) -> Any:
        del args
        await session.execute(
            text("SELECT 1 FROM organizations WHERE id = :t FOR UPDATE"), {"t": actor.tenant_id}
        )
        raise ProblemError.business_rule("full", "There is no room.")

    tool = write_tools.tool_named("dnc_add")
    assert tool is not None
    monkeypatch.setitem(write_tools._BY_NAME, "dnc_add", replace(tool, execute=refuses))
    with pytest.raises(ProblemError) as refused:
        async with asyncio.timeout(8), tenant_session(tenant_id) as session:
            await write_tools.confirm(session, proposal.token, principal=principal, ip=None)
    assert refused.value.code == "full"
    row = await _one(tenant_id, "SELECT status FROM copilot_actions WHERE tool = 'dnc_add'")
    assert row is not None and row[0] == "refused"


async def test_an_approval_about_something_deleted_says_it_no_longer_applies() -> None:
    tenant_id, slug, token = await _make_tenant()
    lead_id = (await _one(tenant_id, "SELECT id FROM leads LIMIT 1"))[0]
    staged = await _stage(
        tenant_id, token, "lead_set_status", {"lead_id": str(lead_id), "status": "won"}
    )
    await _one(
        tenant_id, "UPDATE leads SET deleted_at = now() WHERE id = :i RETURNING id", i=lead_id
    )
    async with _client() as http:
        shown = await http.get(
            f"/v1/copilot/approvals/{staged.action_id}/preview", headers=_headers(token, slug)
        )
    assert shown.status_code == 200, shown.text
    assert shown.json()["still_applies"] is False


async def _staged_plan(
    tenant_id: UUID, token: str, job_id: UUID, status: str
) -> tuple[UUID, UUID, str]:
    lead_id = str((await _one(tenant_id, "SELECT id FROM leads LIMIT 1"))[0])
    staged = await _stage(
        tenant_id,
        token,
        "leads_bulk_update",
        {"lens": None, "lead_ids": [lead_id], "action": "status", "status": status},
        job_id=job_id,
    )
    pending = (
        await _one(
            tenant_id, "SELECT pending_args FROM copilot_actions WHERE id = :i", i=staged.action_id
        )
    )[0]
    return staged.action_id, UUID(pending["plan_id"]), str(pending["plan_hash"])


async def test_a_staged_plan_decided_on_its_own_card_leaves_no_approval_waiting() -> None:
    """Cancelled or approved from Tasks, the inbox row is decided with it; declined in the
    inbox, the plan cannot be approved from Tasks afterwards."""
    tenant_id, slug, token = await _make_tenant()
    async with tenant_session(tenant_id) as session:
        job = await jobs.create_job(
            session,
            tenant_id=tenant_id,
            user_id=_user_of(token),
            goal="tidy up",
            screen_route="/c/{slug}/leads",
        )
    async with _client() as http:
        cancelled_row, cancelled_plan, _ = await _staged_plan(tenant_id, token, job.id, "lost")
        stopped = await http.post(
            f"/v1/copilot/plans/{cancelled_plan}/cancel", headers=_headers(token, slug)
        )
        assert stopped.status_code == 200, stopped.text

        approved_row, approved_plan, digest = await _staged_plan(tenant_id, token, job.id, "won")
        ran = await http.post(
            f"/v1/copilot/plans/{approved_plan}/approve",
            headers=_headers(token, slug),
            json={"plan_hash": digest},
        )
        assert ran.status_code == 200, ran.text

        declined_row, declined_plan, digest = await _staged_plan(
            tenant_id, token, job.id, "contacted"
        )
        no = await http.post(
            f"/v1/copilot/approvals/{declined_row}/reject", headers=_headers(token, slug)
        )
        assert no.status_code == 200, no.text
        late = await http.post(
            f"/v1/copilot/plans/{declined_plan}/approve",
            headers=_headers(token, slug),
            json={"plan_hash": digest},
        )
        assert late.status_code == 409, late.text

        waiting = await http.get("/v1/copilot/approvals", headers=_headers(token, slug))
    assert waiting.json()["actions"] == []
    for row, status in ((cancelled_row, "rejected"), (approved_row, "done")):
        found = await _one(
            tenant_id, "SELECT status, pending_args FROM copilot_actions WHERE id = :i", i=row
        )
        assert (found[0], found[1]) == (status, None)
    plan = await _one(tenant_id, "SELECT status FROM copilot_plans WHERE id = :i", i=declined_plan)
    assert plan[0] == "cancelled"


async def test_an_approval_for_an_agent_deleted_since_previews_as_no_longer_applying() -> None:
    """The preview and Approve give one answer: no Approve button for a change Approve
    would refuse."""
    tenant_id, slug, token = await _make_tenant()
    agent_id = (await _one(tenant_id, "SELECT id FROM agents LIMIT 1"))[0]
    staged = await _stage(
        tenant_id, token, "agent_rename", {"agent_id": str(agent_id), "name": "Front desk two"}
    )
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET status = 'archived', archived_at = now() WHERE id = :i"),
            {"i": agent_id},
        )
    async with _client() as http:
        shown = await http.get(
            f"/v1/copilot/approvals/{staged.action_id}/preview", headers=_headers(token, slug)
        )
        assert shown.status_code == 200, shown.text
        assert shown.json()["still_applies"] is False, shown.json()
        done = await http.post(
            f"/v1/copilot/approvals/{staged.action_id}/approve", headers=_headers(token, slug)
        )
    assert done.status_code == 200, done.text
    assert done.json()["applied"] is False
    name = await _one(tenant_id, "SELECT name FROM agents WHERE id = :i", i=agent_id)
    assert name[0] != "Front desk two"
