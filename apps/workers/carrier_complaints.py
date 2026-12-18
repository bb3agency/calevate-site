"""Complaints the phone company forwards (TRAI's UCC process): each one recorded, the complainant
taken off calling, the operator paged and the business owner told (`compliance/carrier_complaints`).

Three ways in, one path through `record_complaint`:

* `settle_carrier_complaint`: the carrier's callback, queued by voice-runtime (`ucc_routes`).
* `sweep_carrier_complaints`: once a day, every complaint the carrier registered lately, because
  "callbacks are the low-latency path, not the only path" and a lost one must not use up the
  seven-day window (plivo.com/docs/numbers/ucc.md, read 18 Dec 2026).
* `check_complaint_deadlines`: hourly, the complaints still owed proof whose deadline is near or
  past, paged until proof is sent.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from uuid import UUID

from sqlalchemy import text
from whyb_shared.calling_window import IST

from apps.api.compliance.carrier_complaints import (
    BELL_KIND,
    CLIENT_HREF,
    every_complaint,
    record_complaint,
)
from apps.api.core.alerting import alert
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.core.transport import EmailPurpose, get_transport
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine.carrier_complaints import (
    AWAITING_PROOF,
    carrier_complaints,
    read_complaint_callback,
)
from apps.api.notifications.preferences import post_bell
from apps.api.reliability.engine_intake_keys import open_delivery
from apps.api.reliability.service import mark_inbox_failed, mark_inbox_processed
from apps.workers.account_closure import account_recipients
from apps.workers.auth_email import CONSOLE_BASE
from apps.workers.email_render import account_reason, product_email

log = get_logger(__name__)

ENGINE: Final = "pipecat"
#: How far back the daily sweep asks: past day 24, when a complaint still unanswered gets the
#: compliance ID revoked (`compliance/carrier_complaints`), so one whose callback was lost is
#: still found while answering it can save the business.
SWEEP_DAYS: Final = 30
#: The most complaints one sweep reads; past it the operator is told the sweep stopped short.
SWEEP_MOST: Final = 1000
#: When the two crons run (IST, `workers/settings`). The sweep once a day before the working day.
SWEEP_HOUR: Final = 6
SWEEP_MINUTE: Final = 41
DEADLINE_MINUTE: Final = 23


def _fields(payload: Mapping[str, Any]) -> dict[str, Any]:
    body = open_delivery(payload["delivery"], engine=ENGINE, execution_id=str(payload["key_id"]))
    fields = json.loads(body)
    return fields if isinstance(fields, dict) else {}


async def settle_carrier_complaint(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    del ctx
    inbox_row_id = payload.get("inbox_row_id")
    try:
        outcome = await _settle(payload)
    except Exception as exc:
        if inbox_row_id:
            async with untenanted_session() as session:
                await mark_inbox_failed(
                    session, row_id=UUID(str(inbox_row_id)), error=type(exc).__name__
                )
        # The carrier sends it again, and the daily sweep reads it whatever happens here.
        raise
    if inbox_row_id:
        async with untenanted_session() as session:
            await mark_inbox_processed(session, row_id=UUID(str(inbox_row_id)))
    return outcome


async def _settle(payload: Mapping[str, Any]) -> str:
    complaint = read_complaint_callback(_fields(payload))
    if complaint is None:
        alert("ROUTE_HANDLER", "webhook_unkeyable", detail="a complaint callback named none")
        return "unreadable"
    recorded = await record_complaint(complaint)
    if recorded is None:
        return "unowned"
    if recorded.fresh:
        await tell_owner(recorded.tenant_id, recorded.complaint_id)
    return recorded.status


async def sweep_carrier_complaints(ctx: dict[str, Any]) -> str:
    """Everything the carrier registered in the last `SWEEP_DAYS`, through the same path."""
    del ctx
    if not (cfg := get_settings()).plivo_auth_id or not cfg.plivo_auth_token:
        return "no_carrier_account"
    since = datetime.now(UTC) - timedelta(days=SWEEP_DAYS)
    found, cut_short = await carrier_complaints().listing(since=since, most=SWEEP_MOST)
    fresh = unowned = 0
    for complaint in found:
        recorded = await record_complaint(complaint)
        if recorded is None:
            unowned += 1
        elif recorded.fresh:
            fresh += 1
            await tell_owner(recorded.tenant_id, recorded.complaint_id)
    if cut_short:
        alert(
            "WORKER_STALL",
            "ucc_sweep_truncated",
            detail=f"the daily complaint sweep read {SWEEP_MOST} and stopped; check the "
            "carrier's complaints dashboard for the rest",
        )
    summary = {"read": len(found), "fresh": fresh, "unowned": unowned}
    log.info("carrier_complaints_swept", extra=summary)
    return json.dumps(summary)


async def check_complaint_deadlines(ctx: dict[str, Any]) -> str:
    """Page for every complaint still owed proof whose deadline is inside the warning, and tell
    its business once. Each complaint is its own episode, so each is mailed once and closes when
    proof is sent."""
    del ctx
    now = datetime.now(UTC)
    warn = timedelta(hours=get_settings().ucc_proof_warn_hours)
    near = overdue = 0
    for complaint in await every_complaint():
        if complaint.status not in AWAITING_PROOF or complaint.proof_due_at - now > warn:
            continue
        late = complaint.proof_due_at <= now
        overdue += late
        near += not late
        detail = (
            f"complaint {complaint.reference_id}: proof is due "
            f"{complaint.proof_due_at:%d %b %H:%M} UTC and none has been accepted; upload it on "
            "the admin Call complaints page"
        )
        if late:
            alert(
                "CORE_LOGIC",
                "ucc_proof_overdue",
                detail=detail,
                episode=f"ucc_proof_overdue:{complaint.reference_id}",
                tenant_id=str(complaint.tenant_id),
            )
        else:
            alert(
                "CORE_LOGIC",
                "ucc_proof_due_soon",
                detail=detail,
                episode=f"ucc_proof_due_soon:{complaint.reference_id}",
                tenant_id=str(complaint.tenant_id),
            )
        async with tenant_session(complaint.tenant_id) as session:
            await post_bell(
                session,
                tenant_id=complaint.tenant_id,
                kind=BELL_KIND,
                dedupe_key=f"complaint:{complaint.reference_id}:due",
                title="Proof for a complaint is due soon",
                detail="Send our team proof this person agreed to your calls.",
                href=CLIENT_HREF,
            )
    summary = {"near": near, "overdue": overdue}
    log.info("carrier_complaint_deadlines_checked", extra=summary)
    return json.dumps(summary)


async def tell_owner(tenant_id: UUID, complaint_id: UUID) -> int:
    """Mail the business once about a new complaint. The claim is taken before sending, so a
    retry never mails twice; a mail nobody received is an operator's alarm, and the bell holds
    it either way."""
    async with tenant_session(tenant_id) as session:
        claimed = (
            await session.execute(
                text(
                    "UPDATE carrier_complaints SET owner_told_at = now() "
                    "WHERE id = :id AND owner_told_at IS NULL "
                    "RETURNING from_e164, call_date, proof_due_at"
                ),
                {"id": complaint_id},
            )
        ).first()
        if claimed is None:
            return 0
        recipients = await account_recipients(session, tenant_id=tenant_id)
        slug, business = (
            await session.execute(
                text("SELECT slug, name FROM organizations WHERE id = :id"), {"id": tenant_id}
            )
        ).one()
    from_e164, call_date, due = claimed
    called = f" on {call_date:%d %b %Y}" if call_date else ""
    due_day = f"{due.astimezone(IST):%d %b %Y}"
    # The complainant's number is on the screen behind the sign-in, not in a mail.
    message = product_email(
        subject="Someone complained about a call from your number",
        preheader=f"We stopped all calls to them. We need your proof by {due_day}.",
        heading="Someone complained about a call",
        lines=[
            f"Someone complained about a call from {from_e164}{called}.",
            "We have stopped all calls to them.",
            "Send our team proof they agreed to your calls: your logo, the date they agreed "
            f"and their number. We need it by {due_day}.",
        ],
        cta="See it",
        url=f"{CONSOLE_BASE}/c/{slug}{CLIENT_HREF}",
        reason=account_reason(str(business)),
    )
    transport = get_transport(EmailPurpose.NOTIFICATIONS)
    delivered = 0
    for address in recipients:
        delivered += bool(
            await asyncio.to_thread(
                transport.send,
                to=address,
                subject=message.subject,
                body=message.text,
                html=message.html,
            )
        )
    if not delivered:
        alert(
            "WORKER_DELIVERY",
            "ucc_owner_not_told",
            detail="a business was not mailed about a complaint against its calls; it is on "
            "their bell. Tell them directly.",
            tenant_id=str(tenant_id),
        )
    return delivered


__all__ = [
    "DEADLINE_MINUTE",
    "SWEEP_HOUR",
    "SWEEP_MINUTE",
    "check_complaint_deadlines",
    "settle_carrier_complaint",
    "sweep_carrier_complaints",
    "tell_owner",
]
