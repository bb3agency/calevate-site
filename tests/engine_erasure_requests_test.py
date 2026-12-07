"""The erasure job writes to a voice platform that deletes no single call, once (D-1098).

Pinned: the letter carries the platform's own ids and nothing of the person; it goes to the
address the platform publishes; the task moves to `requested` and no further; a retry, a second
worker or a send whose outcome is unknown never writes a second time; and with no email set up
nothing is claimed, so a person can still send it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import pytest
from apps.api.compliance.processor_erasure import (
    MANUAL_ERASURE_ADDRESSES,
    open_tasks_for_request,
    record_answer,
)
from apps.api.db.session import tenant_session
from apps.workers import engine_erasure_requests as job
from sqlalchemy import text
from tests.processor_erasure_test import _tenant

pytestmark = [pytest.mark.rls, pytest.mark.asyncio]


@dataclass
class Mailbox:
    accept: bool = True
    sent: list[dict[str, Any]] = field(default_factory=list)
    name: str = "test"

    def send(self, *, to: str, subject: str, body: str, html: str | None = None) -> bool:
        self.sent.append({"to": to, "subject": subject, "body": body})
        return self.accept


@pytest.fixture
def mailbox(monkeypatch: pytest.MonkeyPatch) -> Mailbox:
    box = Mailbox()
    monkeypatch.setattr(job, "get_transport", lambda _purpose: box)
    monkeypatch.setattr(job, "email_transport_reason", lambda _settings: None)
    return box


@pytest.fixture
def alarms(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    raised: list[str] = []
    monkeypatch.setattr(job, "alert", lambda _stage, code, **_kw: raised.append(code))
    return raised


async def _open(kind: str = "subject") -> tuple[UUID, UUID]:
    tenant_id, request_ref = await _tenant(), uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await open_tasks_for_request(
            session,
            tenant_id=tenant_id,
            request_ref=request_ref,
            request_kind=kind,
            subject_ref="abc123" if kind == "subject" else None,
            vendor_refs=["b7140255-af33-4608-8e97-04dd944b8e48", "exec_two"],
            processors=("voice_engine_manual",),
        )
    return tenant_id, request_ref


async def _task(tenant_id: UUID, request_ref: UUID) -> Any:
    async with tenant_session(tenant_id) as session:
        return (
            await session.execute(
                text(
                    "SELECT id, status, requested_at, email_claimed_at, emailed_at, emailed_to "
                    "FROM processor_erasure_tasks WHERE request_ref = :r"
                ),
                {"r": request_ref},
            )
        ).one()


def _payload(tenant_id: UUID, request_ref: UUID) -> dict[str, str]:
    return {"tenant_id": str(tenant_id), "request_id": str(request_ref), "engine": "bolna"}


async def test_the_request_goes_once_with_only_the_platforms_ids(mailbox: Mailbox) -> None:
    tenant_id, request_ref = await _open()
    assert await job.send_engine_erasure_request({}, _payload(tenant_id, request_ref)) == "sent"
    (letter,) = mailbox.sent
    assert letter["to"] == MANUAL_ERASURE_ADDRESSES["bolna"] == "support@bolna.ai"
    assert "b7140255-af33-4608-8e97-04dd944b8e48\nexec_two" in letter["body"]
    assert "calls listed below" in letter["body"] and "2 calls" in letter["subject"]
    task = await _task(tenant_id, request_ref)
    assert task.status == "requested" and task.requested_at is not None
    assert task.emailed_to == "support@bolna.ai" and task.emailed_at is not None
    # A retry of the job, or the outbox delivering it twice, writes nothing more.
    assert await job.send_engine_erasure_request({}, _payload(tenant_id, request_ref)) == "not_open"
    assert len(mailbox.sent) == 1
    # Sent is not done: only the platform's written answer, recorded by a person, closes it.
    async with tenant_session(tenant_id) as session:
        assert await record_answer(session, task_id=task.id, outcome="confirmed", note="Done.")


async def test_a_client_that_left_has_its_agents_named(mailbox: Mailbox) -> None:
    tenant_id, request_ref = await _open("tenant")
    await job.send_engine_erasure_request({}, _payload(tenant_id, request_ref))
    (letter,) = mailbox.sent
    assert "agents listed below" in letter["body"] and "Agent ids:" in letter["body"]


async def test_a_send_whose_outcome_is_unknown_is_never_repeated(
    mailbox: Mailbox, alarms: list[str]
) -> None:
    tenant_id, request_ref = await _open()
    mailbox.accept = False
    assert (
        await job.send_engine_erasure_request({}, _payload(tenant_id, request_ref)) == "unconfirmed"
    )
    mailbox.accept = True
    assert (
        await job.send_engine_erasure_request({}, _payload(tenant_id, request_ref)) == "unconfirmed"
    )
    assert len(mailbox.sent) == 1
    assert alarms == ["engine_erasure_request_unconfirmed"] * 2
    task = await _task(tenant_id, request_ref)
    # Still open, so a person who finds it was not delivered sends it and records it.
    assert task.status == "open" and task.email_claimed_at and task.emailed_at is None


async def test_with_no_email_set_up_nothing_is_claimed(
    mailbox: Mailbox, alarms: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(job, "email_transport_reason", lambda _settings: "no_email_provider")
    tenant_id, request_ref = await _open()
    assert (
        await job.send_engine_erasure_request({}, _payload(tenant_id, request_ref))
        == "no_transport"
    )
    assert mailbox.sent == [] and alarms == ["engine_erasure_request_not_sent"]
    task = await _task(tenant_id, request_ref)
    assert task.status == "open" and task.email_claimed_at is None


async def test_a_request_an_operator_already_sent_is_not_written_again(mailbox: Mailbox) -> None:
    tenant_id, request_ref = await _open()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE processor_erasure_tasks SET status = 'requested', requested_at = now() "
                "WHERE request_ref = :r"
            ),
            {"r": request_ref},
        )
    assert await job.send_engine_erasure_request({}, _payload(tenant_id, request_ref)) == "not_open"
    assert mailbox.sent == []
