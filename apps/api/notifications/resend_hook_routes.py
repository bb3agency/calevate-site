"""Resend's webhook receiver: bounces, complaints and suppressions per address (D-1130).

`POST /hooks/v1/resend`, on the API host beside Meta's and Razorpay's receivers rather than on
`hooks.` (voice-runtime), which carries the voice engine's and the carrier's callbacks and
nothing else: an email outcome is not a call event and must not share that process's 500ms
ack budget or its deploy.

The order is `whatsapp/hook_routes.py`'s: bound the body, verify the Svix signature over the
RAW bytes (`svix.verify`), only then parse. Each delivery is claimed once in
`webhook_inbox_events` under its `svix-id`, which Svix keeps the same when it resends a message
(docs.svix.com/receiving/verifying-payloads/how-manual, read 18 Dec 2026), and handed to the
`record_email_event` job; nothing else is written here. A queue we cannot reach answers 503 so
Resend's retries carry the delivery, and the claim is released as `failed` so the retry takes it.

Hard rule 6: no address, subject or body reaches a log line here.
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Final, Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict

from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import enqueue
from apps.api.core.settings import get_settings
from apps.api.db.session import untenanted_session
from apps.api.ingest import meta
from apps.api.notifications import svix
from apps.api.notifications.email_events import slim
from apps.api.reliability.hook_health import (
    SELF_TEST_EVENT,
    carries_any,
    note_received,
    note_refused,
    refuse_unsigned,
)
from apps.api.reliability.service import (
    claim_inbox_event,
    mark_inbox_enqueued,
    mark_inbox_failed,
)

log = get_logger(__name__)

router = APIRouter(prefix="/hooks/v1", tags=["notifications"])

EVENT_JOB: Final = "record_email_event"
INBOX_PROVIDER: Final[Literal["resend"]] = "resend"
PATH: Final = "/hooks/v1/resend"


class ResendHookAckOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: False for an event type this endpoint does not act on (an open or a click): answered
    #: 200 so Resend does not retry it, and nothing is queued.
    accepted: bool
    duplicate: bool


@router.post(
    "/resend",
    response_model=ResendHookAckOut,
    summary="Resend's email delivery outcomes (bounces, complaints, suppressions), Svix-signed",
)
async def resend_events(request: Request) -> ResendHookAckOut:
    raw = await meta.read_bounded_body(request)
    if raw is None:
        raise ProblemError(
            kind="validation",
            code="payload_too_large",
            title="Notification too large",
            detail="The notification body exceeds the accepted size.",
            status=413,
        )
    if not carries_any(request.headers, "svix-signature", "svix-id"):
        raise refuse_unsigned(INBOX_PROVIDER)
    secret = get_settings().resend_webhook_secret
    msg_id = request.headers.get("svix-id")
    verdict = svix.verify(
        secret=secret,
        msg_id=msg_id,
        timestamp=request.headers.get("svix-timestamp"),
        signature=request.headers.get("svix-signature"),
        body=raw,
        now=time.time(),
    )
    if verdict == "no_secret":
        # A 503, which alarms (`resend_webhook_not_configured`, mailed at most once a day):
        # until the secret is installed every bounce Resend reports is lost, and Resend disables
        # an endpoint that keeps failing.
        await note_refused(INBOX_PROVIDER, "no_secret")
        raise ProblemError(
            kind="dependency",
            code="resend_webhook_not_configured",
            title="Email delivery reports are not set up",
            detail="No signing secret is saved for email delivery reports, so this was refused.",
            remediation=(
                "Copy the signing secret from Resend into Platform configuration, "
                "Credentials and keys."
            ),
            status=503,
        )
    if verdict != "ok":
        await note_refused(INBOX_PROVIDER, verdict)
        log.warning("resend_webhook_rejected", extra={"verdict": verdict})
        alert("ROUTE_HANDLER", "resend_webhook_signature_rejected", verdict=verdict)
        raise ProblemError.unauthorized("This notification was not signed by our email provider.")
    assert msg_id is not None  # `verify` answers "ok" only with an id
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise ProblemError(
            kind="validation",
            code="resend_hook_not_json",
            title="Notification is not JSON",
            detail="Only JSON notifications are accepted here.",
        ) from exc

    if not (isinstance(payload, dict) and payload.get("type") == SELF_TEST_EVENT):
        await note_received(INBOX_PROVIDER)
    event = slim(payload)
    if event is None:
        log.info("resend_hook_ignored")
        return ResendHookAckOut(accepted=False, duplicate=False)

    unqueued: UUID | None = None
    try:
        async with untenanted_session() as session:
            claim = await claim_inbox_event(
                session,
                provider=INBOX_PROVIDER,
                event_key=msg_id,
                payload_hash=hashlib.sha256(raw).hexdigest(),
                event_name=str(event["type"]),
            )
        if claim.state == "duplicate":
            log.info("resend_hook_duplicate", extra={"event": event["type"]})
            return ResendHookAckOut(accepted=True, duplicate=True)
        unqueued = claim.row_id
        await enqueue(EVENT_JOB, {"event": event, "inbox_id": str(claim.row_id)})
        unqueued = None
        async with untenanted_session() as session:
            await mark_inbox_enqueued(session, row_id=claim.row_id)
    except ProblemError:
        raise
    except Exception as exc:
        log.warning("resend_hook_deferred", extra={"error": type(exc).__name__})
        if unqueued is not None:
            try:
                async with untenanted_session() as session:
                    await mark_inbox_failed(session, row_id=unqueued, error=type(exc).__name__)
            except Exception as release:
                log.warning("resend_hook_claim_unreleased", extra={"error": type(release).__name__})
        raise ProblemError(
            kind="transient",
            code="resend_hook_deferred",
            title="Could not queue this notification",
            detail="The notification could not be queued; it will be delivered again.",
            remediation="No action is needed.",
        ) from exc
    log.info("resend_hook_received", extra={"event": event["type"]})
    return ResendHookAckOut(accepted=True, duplicate=False)


__all__ = ["EVENT_JOB", "INBOX_PROVIDER", "PATH", "router"]
