"""The operator's list of copies a vendor must be asked in writing to delete (D-1097).

Pinned: a task a person closes is listed with what to ask and the ids to quote, a deleted
client's too; the two steps go in order, need the proof, are audited and cannot be repeated;
only an operator of the platform sees it.
"""

from __future__ import annotations

import uuid
from uuid import UUID

import pytest
from apps.api.compliance import processor_erasure_routes as routes
from apps.api.compliance.processor_erasure import open_tasks_for_request
from apps.api.db.session import tenant_session
from apps.api.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.number_accounts_test import _headers
from tests.processor_erasure_test import _tenant

pytestmark = [pytest.mark.rls, pytest.mark.asyncio]

PATH = "/v1/ops/vendor-deletions"


def _http() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _open(tenant_id: UUID, processor: str, *, kind: str = "subject") -> str:
    request_ref = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await open_tasks_for_request(
            session,
            tenant_id=tenant_id,
            request_ref=request_ref,
            request_kind=kind,
            subject_ref="abc123" if kind == "subject" else None,
            vendor_refs=["exec_one", "exec_two"],
            processors=(processor,),
        )
        found = await session.execute(
            text("SELECT id FROM processor_erasure_tasks WHERE request_ref = :r"),
            {"r": request_ref},
        )
        return str(found.scalar_one())


async def test_each_one_says_whom_to_ask_for_what_and_is_closed_with_proof() -> None:
    tenant_id = await _tenant()
    task = await _open(tenant_id, "voice_engine_manual")
    left = await _open(tenant_id, "voice_engine_manual", kind="tenant")
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE organizations SET status = 'churned', deleted_at = now() WHERE id = :t"),
            {"t": tenant_id},
        )
    headers = await _headers()
    async with _http() as http:
        mine = {
            row["task_id"]: row
            for row in (await http.get(PATH, headers=headers)).json()["waiting"]
            if row["tenant_id"] == str(tenant_id)
        }
        assert set(mine) == {task, left}
        assert mine[task]["holder"] == "Bolna"
        assert mine[task]["vendor_refs"] == ["exec_one", "exec_two"]
        assert "calls listed below" in mine[task]["ask"]
        assert "agents listed below" in mine[left]["ask"]

        base = f"{PATH}/{tenant_id}/{task}"
        early = await http.post(
            f"{base}/answered", json={"outcome": "confirmed", "note": "Done"}, headers=headers
        )
        assert early.status_code == 409
        sent = await http.post(f"{base}/sent", json={"reference": "T-9"}, headers=headers)
        assert sent.status_code == 204, sent.text
        again = await http.post(f"{base}/sent", json={}, headers=headers)
        assert again.status_code == 409
        no_proof = await http.post(
            f"{base}/answered", json={"outcome": "confirmed", "note": ""}, headers=headers
        )
        assert no_proof.status_code == 422
        done = await http.post(
            f"{base}/answered",
            json={"outcome": "confirmed", "note": "Email of 3 Dec, kept in support"},
            headers=headers,
        )
        assert done.status_code == 204, done.text
        board = (await http.get(PATH, headers=headers)).json()
    assert task not in {row["task_id"] for row in board["waiting"]}
    answered = next(row for row in board["answered"] if row["task_id"] == task)
    assert answered["status"] == "confirmed"
    assert answered["vendor_reference"] == "T-9"
    assert answered["note"] == "Email of 3 Dec, kept in support"
    async with tenant_session(tenant_id) as session:
        actions = (
            (
                await session.execute(
                    text("SELECT action FROM audit_log WHERE object_id = :t ORDER BY at"),
                    {"t": task},
                )
            )
            .scalars()
            .all()
        )
    assert list(actions) == ["vendor_deletion.sent", "vendor_deletion.answered"]


async def test_the_retired_platforms_deletions_are_asked_for_in_writing() -> None:
    """A retired engine's key is gone: nothing of ours can ask any more, so a task it
    holds is listed for a person to close."""
    tenant_id = await _tenant()
    task = await _open(tenant_id, "voice_engine")
    headers = await _headers()
    async with _http() as http:
        waiting = (await http.get(PATH, headers=headers)).json()["waiting"]
        row = next(row for row in waiting if row["task_id"] == task)
        assert row["holder"] == routes._ASKS["voice_engine"].holder
        assert row["vendor_refs"] == ["exec_one", "exec_two"]
        sent = await http.post(f"{PATH}/{tenant_id}/{task}/sent", json={}, headers=headers)
        assert sent.status_code == 204, sent.text


async def test_only_an_operator_of_the_platform_sees_the_list() -> None:
    headers = await _headers("operator")
    async with _http() as http:
        assert (await http.get(PATH, headers=headers)).status_code == 403


async def test_a_task_that_is_not_this_clients_is_not_found() -> None:
    """Another client's task, or one that never existed, cannot be closed through this one."""
    tenant_id, other = await _tenant(), await _tenant()
    theirs = await _open(other, "voice_engine")
    headers = await _headers()
    async with _http() as http:
        for task in (theirs, str(uuid.uuid4())):
            sent = await http.post(f"{PATH}/{tenant_id}/{task}/sent", json={}, headers=headers)
            assert sent.status_code == 404, sent.text
    async with tenant_session(other) as session:
        state = await session.scalar(
            text("SELECT status FROM processor_erasure_tasks WHERE id = :id"),
            {"id": theirs},
        )
    assert state == "open"
