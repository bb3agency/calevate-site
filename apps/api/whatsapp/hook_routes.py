"""Meta's WhatsApp webhook receiver: one callback for every client's WABA (D-784).

`GET /hooks/v1/meta/whatsapp` answers Meta's subscription handshake; `POST` takes the
deliveries. The order is `ingest/routes.meta_leadgen`'s, and for its reasons: bound the body,
verify `X-Hub-Signature-256` over the RAW bytes with WHYB Voice's app secret, only then parse.
The signature helpers are that module's (`ingest/meta.py`), so Meta's two receivers verify
one way.

FAST ACK, WORK LATER. Each event is claimed once in `webhook_inbox_events` (Meta retries for
up to 7 days and asks for deduplication) and handed to the `ingest_whatsapp_event` job; the
handler resolves no tenant and writes nothing else. A queue we cannot reach answers 503 so
Meta's own retries carry the delivery; the claim whose job was refused is released as `failed`
so the retry takes it, rather than reading it as a duplicate.

Hard rule 6: no number, no message body and no template text reach a log line here.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Annotated, Final, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict

from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import enqueue
from apps.api.core.settings import get_settings
from apps.api.db.session import untenanted_session
from apps.api.ingest import meta
from apps.api.reliability.hook_health import (
    SELF_TEST_EVENT,
    note_received,
    note_refused,
    refuse_unsigned,
)
from apps.api.reliability.service import (
    claim_inbox_event,
    mark_inbox_enqueued,
    mark_inbox_failed,
)
from apps.api.whatsapp.webhooks import MAX_EVENTS_PER_DELIVERY, extract_events

log = get_logger(__name__)

router = APIRouter(prefix="/hooks/v1/meta", tags=["whatsapp"])

INGEST_JOB: Final = "ingest_whatsapp_event"
INBOX_PROVIDER: Final = "meta_whatsapp"
#: Activity pings are coalesced per WABA per minute: they only move "last heard from Meta".
ACTIVITY_BUCKET_S: Final = 60
#: Meta's own ceiling, "Up to 3 MB per webhook payload" (whatsapp/webhooks/overview, read
#: 19 Dec 2026). A smaller one refuses a delivery Meta then repeats for seven days and drops.
#: `core/middleware.ROUTE_BODY_LIMITS` and nginx carry the same figure plus their own room.
MAX_HOOK_BODY_BYTES: Final = 3 * 1024 * 1024
HOOK: Final[Literal["whatsapp"]] = "whatsapp"
#: The event kinds coalesced that way: a change we do not act on, and a delivered or read
#: status, which only moves "last delivered".
BUCKETED_KINDS: Final = frozenset({"activity", "delivered"})


class WhatsAppHookAckOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    received: int
    accepted: int
    duplicate: int


@router.get(
    "/whatsapp",
    response_class=PlainTextResponse,
    summary="Meta's webhook subscription handshake for clients' WhatsApp accounts",
)
async def whatsapp_verify(
    hub_mode: Annotated[str | None, Query(alias="hub.mode", max_length=32)] = None,
    hub_verify_token: Annotated[str | None, Query(alias="hub.verify_token", max_length=512)] = None,
    hub_challenge: Annotated[str | None, Query(alias="hub.challenge", max_length=1024)] = None,
) -> PlainTextResponse:
    expected = get_settings().whatsapp_webhook_verify_token or ""
    if not expected or not meta.handshake_matches(
        mode=hub_mode, token=hub_verify_token, expected=expected
    ):
        log.warning("whatsapp_handshake_rejected")
        raise ProblemError(
            kind="permission",
            code="whatsapp_handshake_rejected",
            title="Verification failed",
            detail="The verify token does not match.",
            status=403,
        )
    if not hub_challenge or len(hub_challenge) > meta.MAX_CHALLENGE_LEN:
        raise ProblemError(
            kind="validation",
            code="whatsapp_challenge_missing",
            title="No challenge",
            detail="The handshake carried no challenge to echo.",
        )
    return PlainTextResponse(hub_challenge)


@router.post(
    "/whatsapp",
    response_model=WhatsAppHookAckOut,
    summary="Clients' WhatsApp account events from Meta, X-Hub-Signature-256 verified",
)
async def whatsapp_events(request: Request) -> WhatsAppHookAckOut:
    signature = request.headers.get(meta.SIGNATURE_HEADER)
    if not signature:
        raise refuse_unsigned(HOOK)
    raw = await meta.read_bounded_body(request, limit=MAX_HOOK_BODY_BYTES)
    if raw is None:
        raise ProblemError(
            kind="validation",
            code="payload_too_large",
            title="Notification too large",
            detail="The notification body exceeds the accepted size.",
            status=413,
        )
    secret = get_settings().meta_app_secret or ""
    if not secret:
        # 503, so Meta keeps the delivery for its seven days of retries and the events arrive
        # once the secret is saved. Mailed at most once a day (`MAIL_AT_MOST_EVERY_S`).
        await note_refused(HOOK, "no_secret")
        raise ProblemError(
            kind="dependency",
            code="whatsapp_webhook_not_configured",
            title="Clients' WhatsApp reports are not set up",
            detail="Meta is sending us reports about clients' WhatsApp and its app secret is "
            "not saved.",
            remediation="Save it as meta_app_secret in Platform configuration, Credentials "
            "and keys.",
            status=503,
        )
    if not meta.verify_signature(app_secret=secret, body=raw, header=signature):
        await note_refused(HOOK, "bad_signature")
        alert("ROUTE_HANDLER", "whatsapp_webhook_signature_rejected")
        raise ProblemError.unauthorized("This notification was not signed by Meta.")
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise ProblemError(
            kind="validation",
            code="whatsapp_hook_not_json",
            title="Notification is not JSON",
            detail="Only JSON notifications are accepted here.",
        ) from exc

    if not (isinstance(payload, dict) and payload.get("object") == SELF_TEST_EVENT):
        await note_received(HOOK)
    events = extract_events(payload)[:MAX_EVENTS_PER_DELIVERY]
    accepted = duplicate = 0
    bucket = int(datetime.now(UTC).timestamp()) // ACTIVITY_BUCKET_S
    #: A claim committed whose job is not yet queued. Released as `failed` when the queue
    #: refuses it, because Meta's redelivery inside `CLAIM_LEASE` would otherwise read the
    #: `processing` row as a duplicate, be answered 200, and the event would be lost.
    unqueued: UUID | None = None
    try:
        for event in events:
            if event.kind in BUCKETED_KINDS:
                # Each only moves a "last heard" time: one job per account and bucket is
                # the whole of it, so no inbox row per message status.
                await enqueue(
                    INGEST_JOB,
                    {"event": event.payload()},
                    job_id=f"wa-{event.kind}:{event.waba_id}:{bucket}",
                )
                accepted += 1
                continue
            key = event.key()
            # The claim commits BEFORE the job is queued: a worker that ran first would
            # otherwise mark a row it cannot yet see, and the row would then commit as
            # `processing` and be re-marked `enqueued` forever after the work was done.
            async with untenanted_session() as session:
                claim = await claim_inbox_event(
                    session,
                    provider=INBOX_PROVIDER,
                    event_key=key,
                    payload_hash=key,
                    event_name=event.change,
                )
            if claim.state == "duplicate":
                duplicate += 1
                continue
            unqueued = claim.row_id
            await enqueue(INGEST_JOB, {"event": event.payload(), "inbox_id": str(claim.row_id)})
            # Queued: from here a failure must NOT release the claim, or the redelivery
            # would queue the same event a second time.
            unqueued = None
            # Guarded on `processing`, so it is a no-op when the worker already finished.
            async with untenanted_session() as session:
                await mark_inbox_enqueued(session, row_id=claim.row_id)
            accepted += 1
    except ProblemError:
        raise
    except Exception as exc:
        # The queue (Redis) or the inbox could not take it. Not a verdict on the delivery:
        # the 503 makes Meta redeliver, and the claim whose job was refused is released so
        # that redelivery takes it. Should the release fail too, the `processing` row is
        # re-claimed by `claim_inbox_event` once its lease lapses.
        log.warning("whatsapp_hook_deferred", extra={"error": type(exc).__name__})
        if unqueued is not None:
            try:
                async with untenanted_session() as session:
                    await mark_inbox_failed(session, row_id=unqueued, error=type(exc).__name__)
            except Exception as release:
                log.warning(
                    "whatsapp_hook_claim_unreleased", extra={"error": type(release).__name__}
                )
        raise ProblemError(
            kind="transient",
            code="whatsapp_hook_deferred",
            title="Could not queue this notification",
            detail="The notification could not be queued; Meta will redeliver it.",
            remediation="No action is needed.",
        ) from exc
    log.info(
        "whatsapp_hook_received",
        extra={"received": len(events), "accepted": accepted, "duplicate": duplicate},
    )
    return WhatsAppHookAckOut(received=len(events), accepted=accepted, duplicate=duplicate)


__all__ = ["INBOX_PROVIDER", "INGEST_JOB", "router"]
