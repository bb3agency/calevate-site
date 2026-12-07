"""Write to a voice platform that cannot delete one call, asking it to delete an erasure's calls.

Promised by the erasure job through the outbox, in the transaction that opened the
`voice_engine_manual` task (`workers/retention`). The letter is fixed wording and the platform's
own ids, nothing else (hard rule 6): no name, no number, no client. It goes to the support address
the platform publishes (`processor_erasure.MANUAL_ERASURE_ADDRESSES`).

AT MOST ONCE. The transport has no idempotency key (`core/transport.get_transport`), and a send
that timed out may still have been delivered. So the task is claimed and the claim committed
before the send, and a claimed task is never sent again: a retry, or a second worker, finds the
claim and stops. A send whose outcome cannot be known raises `engine_erasure_request_unconfirmed`
for a person to check the sender's mailbox; a duplicate deletion demand would be harmless to the
person but noise to a support desk we need answers from, while a missing one is caught by this
alarm and by the 30-day overdue alarm on the task.

The task counts as done only when an operator records the platform's written answer
(`processor_erasure.record_answer`); an email sent moves it to `requested`, nothing more.
"""

from __future__ import annotations

import asyncio
from typing import Any, Final
from uuid import UUID

from calevate_shared.config import email_transport_reason
from sqlalchemy import text

from apps.api.compliance.processor_erasure import (
    ENGINE_ERASURE_REQUEST_JOB,
    MANUAL_ERASURE_ADDRESSES,
    MANUAL_ERASURE_ASK_AGENTS,
    MANUAL_ERASURE_ASK_CALLS,
    EmailClaim,
    claim_request_email,
    record_request_emailed,
)
from apps.api.core.alerting import alert
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.core.transport import EmailPurpose, get_transport
from apps.api.db.session import tenant_session

log = get_logger(__name__)

JOB_NAME: Final = ENGINE_ERASURE_REQUEST_JOB


def erasure_letter(claim: EmailClaim) -> tuple[str, str]:
    """(subject, body). Every id is one the platform minted; the reply is the written answer an
    operator records."""
    agents = claim.request_kind == "tenant"
    what = "agent" if agents else "call"
    count = len(claim.vendor_refs)
    subject = f"Data deletion request: {count} {what}{'' if count == 1 else 's'}"
    body = (
        (MANUAL_ERASURE_ASK_AGENTS if agents else MANUAL_ERASURE_ASK_CALLS)
        + "\n\n"
        + ("Agent ids:" if agents else "Call (execution) ids:")
        + "\n"
        + "\n".join(claim.vendor_refs)
        + f"\n\nPlease reply to this email with your confirmation. Our reference: {claim.task_id}."
    )
    return subject, body


async def _send(address: str, subject: str, body: str) -> bool:
    transport = get_transport(EmailPurpose.OPERATOR)
    # Off the event loop: the SMTP transport is synchronous.
    return await asyncio.to_thread(lambda: transport.send(to=address, subject=subject, body=body))


async def send_engine_erasure_request(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    del ctx
    tenant_id = UUID(str(payload["tenant_id"]))
    request_id = UUID(str(payload["request_id"]))
    address = MANUAL_ERASURE_ADDRESSES.get(str(payload.get("engine") or "bolna"))
    if address is None:
        return "no_address"
    if (reason := email_transport_reason(get_settings())) is not None:
        # Nothing could be sent, so nothing is claimed: the task stays for a person to send.
        alert(
            "WORKER_DELIVERY",
            "engine_erasure_request_not_sent",
            detail=f"email is not set up here ({reason}); send the request by hand.",
            tenant_id=str(tenant_id),
        )
        return "no_transport"
    unsent = None
    async with tenant_session(tenant_id) as session:
        claim = await claim_request_email(session, request_ref=request_id, address=address)
        if claim is None:
            unsent = (
                await session.execute(
                    text(
                        "SELECT id FROM processor_erasure_tasks WHERE request_ref = :ref "
                        "AND processor = 'voice_engine_manual' AND status = 'open' "
                        "AND email_claimed_at IS NOT NULL AND emailed_at IS NULL"
                    ),
                    {"ref": str(request_id)},
                )
            ).first()
    if claim is None:
        if unsent is not None:
            _unconfirmed(tenant_id, UUID(str(unsent[0])))
            return "unconfirmed"
        return "not_open"
    subject, body = erasure_letter(claim)
    if not await _send(address, subject, body):
        _unconfirmed(tenant_id, claim.task_id)
        return "unconfirmed"
    async with tenant_session(tenant_id) as session:
        await record_request_emailed(session, task_id=claim.task_id)
    log.info(
        "engine_erasure_request_emailed",
        extra={"tenant_id": str(tenant_id), "task_id": str(claim.task_id)},
    )
    return "sent"


def _unconfirmed(tenant_id: UUID, task_id: UUID) -> None:
    alert(
        "WORKER_DELIVERY",
        "engine_erasure_request_unconfirmed",
        detail="an emailed request to a voice platform to delete an erasure's calls may not "
        "have gone, and is not sent again by itself.",
        tenant_id=str(tenant_id),
        task_id=str(task_id),
    )


__all__ = ["JOB_NAME", "erasure_letter", "send_engine_erasure_request"]
