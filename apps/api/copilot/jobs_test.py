"""D-694: background jobs and the Approvals inbox.

A job is a row and its outbox message, written together; its rows are invisible across
tenants; a confirm-tier step a job reaches waits for a person, who approves it against the
world as it is then, or declines it.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.api_security_test import _make_tenant

from apps.api.copilot import jobs, service, write_tools
from apps.api.copilot.models import MAX_JOB_PROGRESS
from apps.api.core.context import Principal
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.main import app


def _user_of(token: str) -> UUID:
    return UUID(token.rsplit(":", 1)[1])


def _principal(tenant_id: UUID, user_id: UUID, *, role: str = "owner") -> Principal:
    return Principal(realm="client", user_id=user_id, tenant_id=tenant_id, role=role)


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://api")


def _headers(token: str, slug: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-Org-Slug": slug}


async def _job(tenant_id: UUID, token: str, goal: str = "tidy my leads") -> jobs.JobRow:
    async with tenant_session(tenant_id) as session:
        return await jobs.create_job(
            session,
            tenant_id=tenant_id,
            user_id=_user_of(token),
            goal=goal,
            screen_route="/c/{slug}/leads",
        )


async def _lead_of(tenant_id: UUID) -> UUID:
    async with tenant_session(tenant_id) as session:
        row = (await session.execute(text("SELECT id FROM leads LIMIT 1"))).first()
    assert row is not None
    return UUID(str(row[0]))


async def _dnc_count(tenant_id: UUID) -> int:
    async with tenant_session(tenant_id) as session:
        value = (
            await session.execute(
                text("SELECT count(*) FROM dnc_list WHERE tenant_id = :t"), {"t": tenant_id}
            )
        ).scalar()
    return int(value or 0)


def test_the_job_limits_fit_inside_the_worker_and_leave_the_panel_alone() -> None:
    """A job ends with a sentence of its own before arq's `job_timeout` cancels it, and the
    interactive limits are the constants `deadline_test.py` measures, unchanged."""
    from apps.workers.settings import WorkerSettings

    limits = service.job_limits(UUID(int=1))
    assert limits.total_budget_s < WorkerSettings.job_timeout
    assert limits.mode == "job"
    assert service.INTERACTIVE_LIMITS.max_turns == service.MAX_TURNS
    assert service.INTERACTIVE_LIMITS.total_budget_s == service.TOTAL_BUDGET_S


async def test_a_job_is_a_row_and_its_outbox_message_together() -> None:
    tenant_id, _slug, token = await _make_tenant()
    job = await _job(tenant_id, token)
    assert job.status == "queued"
    async with untenanted_session() as session:
        queued = (
            await session.execute(
                text("SELECT job FROM outbox_messages WHERE payload->>'job_id' = :j"),
                {"j": str(job.id)},
            )
        ).all()
    assert [row[0] for row in queued] == [jobs.COPILOT_JOB]


async def test_a_person_may_run_only_two_jobs_at_once() -> None:
    tenant_id, _slug, token = await _make_tenant()
    await _job(tenant_id, token)
    await _job(tenant_id, token)
    with pytest.raises(jobs.TooManyJobsError):
        await _job(tenant_id, token)


async def test_parallel_requests_cannot_start_more_than_the_limit_between_them() -> None:
    """Each `_job` is its own tenant session on its own connection. FAILS IF the count and
    the insert are not serialised per person: every request reads zero active jobs."""
    tenant_id, _slug, token = await _make_tenant()
    attempts = jobs.MAX_ACTIVE_JOBS_PER_USER + 3
    outcomes = await asyncio.gather(
        *(_job(tenant_id, token, goal=f"task {n}") for n in range(attempts)),
        return_exceptions=True,
    )
    started = [o for o in outcomes if isinstance(o, jobs.JobRow)]
    refused = [o for o in outcomes if isinstance(o, jobs.TooManyJobsError)]
    assert len(started) == jobs.MAX_ACTIVE_JOBS_PER_USER
    assert len(refused) == attempts - jobs.MAX_ACTIVE_JOBS_PER_USER


async def test_copilot_jobs_rls_returns_zero_rows_across_tenants() -> None:
    tenant_a, _slug_a, token_a = await _make_tenant()
    tenant_b, slug_b, token_b = await _make_tenant()
    job = await _job(tenant_a, token_a)
    async with tenant_session(tenant_b) as session:
        seen = (await session.execute(text("SELECT count(*) FROM copilot_jobs"))).scalar()
    assert seen == 0
    async with _client() as http:
        response = await http.get(f"/v1/copilot/jobs/{job.id}", headers=_headers(token_b, slug_b))
    assert response.status_code == 404


async def test_progress_is_bounded_and_the_job_route_reads_it() -> None:
    tenant_id, slug, token = await _make_tenant()
    job = await _job(tenant_id, token)
    async with tenant_session(tenant_id) as session:
        await jobs.claim_job(session, job_id=job.id)
        await jobs.append_progress(
            session,
            job_id=job.id,
            entries=[jobs.progress_entry("step", f"step {n}") for n in range(MAX_JOB_PROGRESS + 5)],
        )
    async with _client() as http:
        response = await http.get(f"/v1/copilot/jobs/{job.id}", headers=_headers(token, slug))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "running"
    assert len(body["progress"]) == MAX_JOB_PROGRESS
    # The NEWEST are kept.
    assert body["progress"][-1]["text"] == f"step {MAX_JOB_PROGRESS + 4}"


async def test_only_a_retry_takes_back_a_running_job() -> None:
    """A redeploy cancels the attempt holding the job; arq's retry must be able to run it.
    FAILS IF a `running` row left by a cancelled attempt can never be claimed again."""
    tenant_id, _slug, token = await _make_tenant()
    job = await _job(tenant_id, token)
    async with tenant_session(tenant_id) as session:
        assert await jobs.claim_job(session, job_id=job.id) is not None
    async with tenant_session(tenant_id) as session:
        assert await jobs.claim_job(session, job_id=job.id) is None
        assert await jobs.claim_job(session, job_id=job.id, retry=True) is not None
        await jobs.cancel_job(session, job_id=job.id, user_id=job.user_id)
    async with tenant_session(tenant_id) as session:
        assert await jobs.claim_job(session, job_id=job.id, retry=True) is None


async def test_cancel_stops_a_queued_job() -> None:
    tenant_id, slug, token = await _make_tenant()
    job = await _job(tenant_id, token)
    async with _client() as http:
        response = await http.post(
            f"/v1/copilot/jobs/{job.id}/cancel", headers=_headers(token, slug)
        )
    assert response.json()["status"] == "cancelled"
    async with tenant_session(tenant_id) as session:
        assert await jobs.claim_job(session, job_id=job.id) is None


async def _stage_dnc(tenant_id: UUID, token: str) -> write_tools.StagedApproval:
    job = await _job(tenant_id, token)
    return await write_tools.stage_for_approval(
        "dnc_add",
        json.dumps({"lead_id": str(await _lead_of(tenant_id)), "reason": "manual"}),
        principal=_principal(tenant_id, _user_of(token)),
        job_id=job.id,
    )


async def test_a_staged_action_changes_nothing_until_it_is_approved() -> None:
    """NOTHING IRREVERSIBLE RUNS UNATTENDED: staging is a read, approval is the act."""
    tenant_id, slug, token = await _make_tenant()
    staged = await _stage_dnc(tenant_id, token)
    assert await _dnc_count(tenant_id) == 0

    async with _client() as http:
        inbox = await http.get("/v1/copilot/approvals", headers=_headers(token, slug))
        assert [row["id"] for row in inbox.json()["actions"]] == [str(staged.action_id)]
        approved = await http.post(
            f"/v1/copilot/approvals/{staged.action_id}/approve", headers=_headers(token, slug)
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["applied"] is True
        again = await http.post(
            f"/v1/copilot/approvals/{staged.action_id}/approve", headers=_headers(token, slug)
        )
    assert again.status_code == 409
    assert await _dnc_count(tenant_id) == 1
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text("SELECT status, pending_args FROM copilot_actions WHERE id = :i"),
                {"i": staged.action_id},
            )
        ).first()
    assert row is not None
    assert row[0] == "done"
    assert row[1] is None, "executable intent must not outlive the decision"


async def test_a_declined_action_never_runs() -> None:
    tenant_id, slug, token = await _make_tenant()
    staged = await _stage_dnc(tenant_id, token)
    async with _client() as http:
        declined = await http.post(
            f"/v1/copilot/approvals/{staged.action_id}/reject", headers=_headers(token, slug)
        )
    assert declined.status_code == 200, declined.text
    assert declined.json()["status"] == "rejected"
    assert await _dnc_count(tenant_id) == 0


async def test_another_tenant_cannot_approve() -> None:
    tenant_a, _slug_a, token_a = await _make_tenant()
    _tenant_b, slug_b, token_b = await _make_tenant()
    staged = await _stage_dnc(tenant_a, token_a)
    async with _client() as http:
        crossed = await http.post(
            f"/v1/copilot/approvals/{staged.action_id}/approve", headers=_headers(token_b, slug_b)
        )
    assert crossed.status_code == 404
    assert await _dnc_count(tenant_a) == 0


async def test_an_immediate_tool_is_staged_and_changes_nothing_until_approved() -> None:
    """D-729: inside a job an immediate-tier change waits for a click like any other."""
    tenant_id, slug, token = await _make_tenant()
    job = await _job(tenant_id, token)
    lead_id = await _lead_of(tenant_id)
    staged = await write_tools.stage_for_approval(
        "lead_set_status",
        json.dumps({"lead_id": str(lead_id), "status": "hot"}),
        principal=_principal(tenant_id, _user_of(token)),
        job_id=job.id,
    )

    async def status() -> str:
        async with tenant_session(tenant_id) as session:
            return str(
                (
                    await session.execute(
                        text("SELECT status FROM leads WHERE id = :i"), {"i": lead_id}
                    )
                ).scalar()
            )

    assert await status() != "hot"
    async with _client() as http:
        preview = await http.get(
            f"/v1/copilot/approvals/{staged.action_id}/preview", headers=_headers(token, slug)
        )
        approved = await http.post(
            f"/v1/copilot/approvals/{staged.action_id}/approve", headers=_headers(token, slug)
        )
    assert approved.status_code == 200, approved.text
    assert preview.status_code == 200, preview.text
    assert preview.json()["still_applies"] is True
    assert await status() == "hot"


async def test_a_staff_member_cannot_stage_what_their_role_cannot_do() -> None:
    tenant_id, _slug, token = await _make_tenant(role="staff")
    job = await _job(tenant_id, token)
    with pytest.raises(write_tools.WriteRefusedError) as refused:
        await write_tools.stage_for_approval(
            "dnc_add",
            json.dumps({"lead_id": str(await _lead_of(tenant_id)), "reason": "manual"}),
            principal=_principal(tenant_id, _user_of(token), role="staff"),
            job_id=job.id,
        )
    assert "role may not" in refused.value.reason


async def test_a_deactivated_person_s_queued_job_does_not_run() -> None:
    """Deactivating a person stops the work they queued, as removing their membership does:
    the worker finds nobody to run as and fails the job before any model call."""
    from apps.workers.copilot_jobs import run_copilot_job

    tenant_id, _slug, token = await _make_tenant()
    job = await _job(tenant_id, token)
    async with untenanted_session() as session:
        await session.execute(
            text("UPDATE users SET deactivated_at = now() WHERE id = :id"),
            {"id": _user_of(token)},
        )
    outcome = await run_copilot_job({}, {"job_id": str(job.id), "tenant_id": str(tenant_id)})
    assert outcome == "copilot_job_member_gone"
    async with tenant_session(tenant_id) as session:
        assert await jobs.job_status(session, job_id=job.id) == "failed"


async def test_a_job_no_model_could_answer_says_why_in_plain_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FAILS IF: a job refused with a sentence of its own (no AI provider can answer) ends
    as "copilot_job_interrupted" and "The job stopped before it finished", hiding why."""
    from collections.abc import AsyncIterator

    from tests.conftest import turn_pip_on_for_tests

    from apps.api.core.errors import ProblemError
    from apps.workers import copilot_jobs

    tenant_id, _slug, token = await _make_tenant()
    await turn_pip_on_for_tests(tenant_id)
    job = await _job(tenant_id, token)
    refusal = ProblemError(
        kind="dependency",
        code="assist_unavailable",
        title="AI help is not available",
        detail="AI help is not available right now. Try again later.",
        remediation="Try again later.",
    )

    def refuse(*_args: object, **_kwargs: object) -> AsyncIterator[service.CopilotEvent]:
        raise refusal

    monkeypatch.setattr(service, "run_copilot", refuse)
    outcome = await copilot_jobs.run_copilot_job(
        {}, {"job_id": str(job.id), "tenant_id": str(tenant_id)}
    )
    assert outcome == "failed"
    async with tenant_session(tenant_id) as session:
        row = await jobs.read_job(session, job_id=job.id, user_id=_user_of(token))
    assert row is not None
    assert row.status == "failed"
    assert row.error_code == "assist_unavailable"
    assert row.result == refusal.detail


@pytest.mark.parametrize("acted", [True, False])
async def test_a_task_that_wrote_no_answer_says_what_happened(
    monkeypatch: pytest.MonkeyPatch, acted: bool
) -> None:
    from collections.abc import AsyncIterator
    from types import SimpleNamespace

    from tests.conftest import turn_pip_on_for_tests

    from apps.workers import copilot_jobs

    tenant_id, _slug, token = await _make_tenant()
    await turn_pip_on_for_tests(tenant_id)
    job = await _job(tenant_id, token)

    async def silent(*_args: object, **_kwargs: object) -> AsyncIterator[Any]:
        if acted:
            receipt = SimpleNamespace(detail="Ravi is now Hot.", action_id=uuid.uuid4())
            yield SimpleNamespace(
                action=receipt, approval=None, step=None, text=None, spend=None, proposal=None
            )
        yield service.CopilotEvent(text="")

    monkeypatch.setattr(service, "run_copilot", silent)
    outcome = await copilot_jobs.run_copilot_job(
        {}, {"job_id": str(job.id), "tenant_id": str(tenant_id)}
    )
    assert outcome == "done"
    async with tenant_session(tenant_id) as session:
        row = await jobs.read_job(session, job_id=job.id, user_id=_user_of(token))
    assert row is not None
    assert row.result == ("Ravi is now Hot." if acted else "The task finished. It changed nothing.")


async def test_a_tasks_steps_are_written_in_the_persons_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The task list shows each stored step as it is, so it must not be the lookup's code name."""
    from collections.abc import AsyncIterator

    from tests.conftest import turn_pip_on_for_tests

    from apps.workers import chat, copilot_jobs

    tenant_id, _slug, token = await _make_tenant()
    await turn_pip_on_for_tests(tenant_id)
    job = await _job(tenant_id, token)
    call = chat.ToolCall(id="c", name="calls_recent", arguments="{}")

    async def looked(*_args: object, **_kwargs: object) -> AsyncIterator[service.CopilotEvent]:
        yield service.CopilotEvent(
            step=service._step_end(call, status="done", detail="4 calls.", started_at=None)
        )
        yield service.CopilotEvent(text="Done.")

    monkeypatch.setattr(service, "run_copilot", looked)
    await copilot_jobs.run_copilot_job({}, {"job_id": str(job.id), "tenant_id": str(tenant_id)})
    async with tenant_session(tenant_id) as session:
        row = await jobs.read_job(session, job_id=job.id, user_id=_user_of(token))
    assert row is not None
    (entry,) = row.progress
    assert "calls_recent" not in entry["text"] and entry["text"].endswith(": 4 calls.")


@pytest.mark.parametrize(
    ("meanwhile", "code"),
    [
        ("pip_off", "copilot_consent_required"),
        ("account_closed", "copilot_job_member_gone"),
        ("person_removed", "copilot_job_member_gone"),
    ],
)
async def test_a_running_task_stops_when_the_account_no_longer_allows_it(
    monkeypatch: pytest.MonkeyPatch, meanwhile: str, code: str
) -> None:
    """A task runs for minutes. FAILS IF: the owner turning Pip off, the account closing or
    the person being removed in that time lets it go on sending the account's data to the
    models and changing things."""
    from collections.abc import AsyncIterator

    from tests.conftest import turn_pip_on_for_tests

    from apps.api.copilot.consent import withdraw_consent
    from apps.api.copilot.schemas import CopilotStepEvent
    from apps.workers import copilot_jobs

    tenant_id, _slug, token = await _make_tenant()
    await turn_pip_on_for_tests(tenant_id)
    job = await _job(tenant_id, token)
    asked_again: list[bool] = []

    async def _run(*_args: object, **_kwargs: object) -> AsyncIterator[service.CopilotEvent]:
        async with tenant_session(tenant_id) as session:
            if meanwhile == "pip_off":
                await withdraw_consent(
                    session, tenant_id=tenant_id, user_id=_user_of(token), ip=None
                )
            elif meanwhile == "account_closed":
                await session.execute(
                    text("UPDATE organizations SET status = 'churned' WHERE id = :t"),
                    {"t": tenant_id},
                )
            else:
                await session.execute(
                    text("DELETE FROM memberships WHERE user_id = :u"), {"u": _user_of(token)}
                )
        yield service.CopilotEvent(
            step=CopilotStepEvent(
                id="1", tool="leads_search", args="", label="Looked at leads", status="done"
            )
        )
        asked_again.append(True)
        yield service.CopilotEvent(text="the next answer")

    monkeypatch.setattr(service, "run_copilot", _run)
    payload = {"job_id": str(job.id), "tenant_id": str(tenant_id)}
    assert await copilot_jobs.run_copilot_job({}, payload) == "failed"
    assert asked_again == []
    async with tenant_session(tenant_id) as session:
        row = await jobs.read_job(session, job_id=job.id, user_id=_user_of(token))
    assert row is not None and row.error_code == code and row.result
    # Delivered a second time, it does nothing: the row has ended.
    assert await copilot_jobs.run_copilot_job({}, payload) == "not_queued"


async def test_a_closed_accounts_queued_ai_work_is_refused() -> None:
    """The background work that reads an account's content asks one of these two questions
    before it pays a model. FAILS IF: it goes on after the account closed."""
    from tests.conftest import turn_pip_on_for_tests

    from apps.api.billing.ai_quota import require_ai_assist
    from apps.api.copilot.consent import account_content_may_reach_models
    from apps.api.core.errors import ProblemError

    tenant_id, _slug, _token = await _make_tenant()
    await turn_pip_on_for_tests(tenant_id)
    async with tenant_session(tenant_id) as session:
        await require_ai_assist(session, tenant_id=tenant_id)
        assert await account_content_may_reach_models(session, tenant_id=tenant_id)
        await session.execute(
            text("UPDATE organizations SET status = 'churned' WHERE id = :t"), {"t": tenant_id}
        )
        with pytest.raises(ProblemError) as refused:
            await require_ai_assist(session, tenant_id=tenant_id)
        assert refused.value.code == "account_closed"
        assert not await account_content_may_reach_models(session, tenant_id=tenant_id)
