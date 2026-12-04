"""Outbound delivery worker (D-23, SEC-COMP §5).

The outbox has already guaranteed the event is real and committed. This job's only
question is whether the client's endpoint accepted it, and its only outputs are a
delivery row and — on a retryable failure — the next attempt: for a signed webhook a
`retrying` row with `next_attempt_at` on `service.WEBHOOK_RETRY_SCHEDULE` (about a day,
waited out in the database and re-enqueued by `retry_outbound_deliveries`), for a Sheets
append an `arq.Retry` that the shared ladder walks.

**Both D-23 endpoint kinds land here.** A signed POST (`kind='webhook'`) and a Google
Sheets append (`kind='google_sheets'`) differ only in the transport at the end: the
delivery id, the forensic row, the dedupe and the ladder below are shared. That is
deliberate — a second worker would mean a second definition of "we delivered a lead",
two delivery logs to reconcile when a client asks why a row is missing, and two ladders
to keep in step with `WORKER_MAX_TRIES`. The sheets transport and its row mapping live
in `apps/workers/sheets_sync.py`; everything about DELIVERY lives here.

The job keeps its name (`deliver_outbound_webhook`) because that name is arq's
registration key and the string every queued outbox row already carries; renaming it
would DLQ every message in flight for a wording improvement.

**`arq.Retry`, not a bare `raise`.** This is not a style choice. arq 0.28 retries a job
only for `Retry`, `RetryJob` or `CancelledError`; every other exception sets
`finish=True` and the job leaves the queue after ONE attempt (`arq/worker.py`, the
`else` branch in `run_job`'s handler). This module used to signal "try again later" by
raising `RuntimeError`, so `max_tries = 3` was decorative, the `attempt >= MAX_ATTEMPTS`
branch below was unreachable, and `outbound_webhook_exhausted` — the alert whose entire
job is to notice that a client's integration has gone stale — could never fire in
production. Anything raised from here that is NOT a `Retry` is a permanent stop.

**Not every failure deserves a retry.** A 5xx, a timeout or a refused connection is a
blip and gets the ladder. A 4xx (bar 408/425/429) or a redirect is the client's endpoint
telling us the request itself is wrong: the same signed body will be rejected identically
in two minutes, so retrying only delays the verdict on the delivery row and triples the
load on a host that is already unhappy. We stop, record `failed`, and alert — the client
needs to hear about it either way, and the two cases are told apart by the alert detail.

**The delivered body is retained, and that is a data-protection act, not a log line.**
`webhook_deliveries` recorded that a POST happened and nothing about what was in it, so
"you sent us the wrong lead" could only ever be answered with a reconstruction. The body
now goes to object storage under a key that names its SUBJECT, which is what lets the
DPDP erasure worker find it and the retention sweep expire it on the tenant's own `lead`
policy. Retention is BEST-EFFORT and deliberately subordinate to delivery: see
`_retain_body`.

A tenant that has deleted or deactivated its endpoint between enqueue and delivery is
NOT a failure — the client changed their mind, and retrying against a config row that
no longer exists would be noise forever.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from arq import Retry
from calevate_shared.backoff import ladder_delay_s

from apps.api.core.alerting import alert
from apps.api.core.logging import get_logger
from apps.api.core.queue import enqueue, job_id_for, job_try
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.integrations import leadsquared, service
from apps.api.integrations.breaker import HELD
from apps.api.reliability.service import outbox_message_id
from apps.workers import leadsquared_sync, sheets_sync, storage

log = get_logger(__name__)

#: This module's own job, by the name a retry is enqueued under (`service.
#: OUTBOUND_WEBHOOK_JOB` is the same string for the fan-out; the registration guard keeps
#: both answering to `settings.FUNCTIONS`).
JOB_NAME = "deliver_outbound_webhook"

# Seconds to wait before each retry, indexed by the attempt that just failed. One entry
# shorter than the budget, because the last attempt has nothing after it. Real backoff
# (not a flat re-poll): a receiver that is restarting wants half a minute, and a
# receiver that is genuinely down should not be re-hit every few seconds for the sake
# of a curve that looks busy.
RETRY_BACKOFF_S: tuple[float, ...] = (30.0, 120.0)

# 4xx that ARE worth another go: the request is fine, the receiver is not ready for it.
TRANSIENT_CLIENT_STATUS = frozenset({408, 425, 429})


def _is_transient(result: service.DeliveryResult) -> bool:
    """Transport failures (no status at all — DNS, refused, timeout, TLS) and 5xx are
    blips. Everything else the receiver actually answered with is a verdict on the
    request, and repeating the request cannot change it.

    A transport with no status codes states the answer itself (`transient`), because
    "no status" means something entirely different for a signed POST — where it is a
    network failure — than for an append refused for want of a service account.
    """
    if result.transient is not None:
        return result.transient
    if result.status_code is None:
        return True
    return result.status_code >= 500 or result.status_code in TRANSIENT_CLIENT_STATUS


def _kind_of(endpoint: dict[str, Any]) -> str:
    """Which D-23 kind this endpoint is. ONE resolution, used by every branch below —
    two readings of the same field would eventually disagree, and the disagreement
    would be "the dedupe thought it was a webhook and the delivery appended a row".

    `outbound_webhooks.kind` is NOT NULL, so a row always has one; an ABSENT key means a
    caller built this dict before the second kind existed, and the webhook is what it
    meant. An explicitly UNKNOWN kind is a different thing and still refuses — the
    fallback is for the missing key, never for a value we do not recognise.
    """
    return str(endpoint.get("kind") or service.WEBHOOK_KIND)


async def _deliver_to_endpoint(
    *,
    endpoint: dict[str, Any],
    tenant_id: UUID,
    event: str,
    data: dict[str, Any],
    delivery_id: UUID,
    attempt: int,
    payload_occurred_at: Any,
    event_id: Any = None,
    test: bool = False,
) -> service.DeliveryResult:
    """One attempt at one endpoint, whatever kind it is.

    The ONLY place the two D-23 kinds diverge. Everything the caller does with the
    result — the forensic row, the ladder, the alert — is common by construction.
    """
    kind = _kind_of(endpoint)
    mapping = endpoint["mapping"] or {}
    # None for an outbox row queued before the fan-out started stamping it;
    # `build_envelope` falls back to the clock and says why.
    occurred_at = str(payload_occurred_at) if payload_occurred_at else None

    if kind == service.SHEET_KIND:
        # The attempt number is part of the sheets CONTRACT, not telemetry: a sheet
        # cannot deduplicate for us, so the adapter reads the document's delivery-id
        # column before writing on a retry. A webhook needs none of this — its receiver
        # dedupes on the envelope id (WEBHOOKS §1.5) — which is why the number is passed
        # here and not into `service.deliver`.
        return await sheets_sync.append_event(
            endpoint=endpoint,
            tenant_id=tenant_id,
            event=event,
            data=data,
            delivery_id=delivery_id,
            attempt=attempt,
        )

    if kind == service.LEADSQUARED_KIND:
        # An upsert matched on the phone, so a retry lands on the lead the first attempt
        # wrote; it needs neither the sheets read-back nor the webhook envelope.
        return await leadsquared_sync.push_event(
            endpoint=endpoint, tenant_id=tenant_id, event=event, data=data
        )

    if kind == service.WEBHOOK_KIND:
        body = service.apply_mapping(data, mapping.get("fields") or {})
        envelope = service.build_envelope(
            event=event,
            tenant_id=tenant_id,
            delivery_id=delivery_id,
            data=body,
            occurred_at=occurred_at,
            event_id=event_id,
            test=test,
        )
        return await service.deliver(
            url=str(endpoint["url"]),
            secret=str(endpoint["secret"] or ""),
            previous_secret=endpoint.get("previous_secret"),
            event=event,
            envelope=envelope,
        )

    # A kind the CHECK constraint allows and this worker cannot deliver. Permanent by
    # nature, and recorded rather than swallowed: an endpoint nobody delivers is the
    # exact defect `DELIVERABLE_KINDS` exists to keep out of the queue.
    return service.DeliveryResult(
        delivered=False,
        status_code=None,
        error=f"unsupported_endpoint_kind:{kind}",
        channel="unknown",
        transient=False,
    )


async def _retain_body(
    *,
    tenant_id: UUID,
    endpoint_id: UUID,
    delivery_id: UUID,
    event: str,
    data: dict[str, Any],
    result: service.DeliveryResult,
) -> str | None:
    """Keep a copy of what we sent, and return its object key — or None.

    ASYNC because `storage.store_delivery_body` now is. The two early returns below still
    cost no thread hop: they answer from the payload alone and never reach the store.

    THE RULE THIS ENFORCES: nothing is retained that a DPDP erasure could not later
    find. `body_subject` reads OUR field names off the pre-mapping payload and answers
    "whose data is this?"; when it cannot, we store nothing rather than create an object
    no data principal can ever reach (`workers/storage`, the delivered-bodies section).

    STORAGE BEING DOWN MUST NOT COST A DELIVERY. This function never raises: the client's
    lead has already reached their CRM by the time it runs, and failing the job here
    would re-POST a body the receiver already accepted in order to save a support
    artifact. The absence is made VISIBLE instead — a warning from the store, and an
    alert on a stable code so an operator learns that bodies stopped being retained
    rather than discovering later that this delivery looks like one from before the
    feature existed.
    """
    if result.sent_body is None:
        # No transport reported a body. Today that is the sheets append (whose record IS
        # the row in the client's own document, delivery id and all) and the refusal for
        # an unknown kind. Neither is a silent drop: both are stated by the transport.
        return None
    subject = service.body_subject(data)
    if subject is None:
        return None
    subject_type, subject_id = subject
    key = storage.delivery_body_key(
        tenant_id=tenant_id,
        subject_type=subject_type,
        subject_id=subject_id,
        delivery_id=delivery_id,
    )
    stored = await storage.store_delivery_body(
        key=key,
        delivery_id=delivery_id,
        endpoint_id=endpoint_id,
        event=event,
        subject_type=subject_type,
        subject_id=subject_id,
        body=result.sent_body,
    )
    if stored is None:
        alert(
            "WORKER_DELIVERY",
            # A stable code, so the alerter's per-fingerprint suppression collapses an
            # object-store outage into one notice instead of one per lead.
            "delivery_body_not_retained",
            detail="object storage refused the delivered body; the delivery itself is unaffected",
            tenant_id=str(tenant_id),
        )
    return stored


async def deliver_outbound_webhook(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    tenant_id = UUID(str(payload["tenant_id"]))
    endpoint_id = UUID(str(payload["endpoint_id"]))
    event = str(payload["event"])
    data: dict[str, Any] = payload.get("data") or {}
    # Retries reuse the delivery id so the forensic row is one row per delivery, not
    # one per attempt — and so a receiver deduplicating on it sees a retry as a retry.
    delivery_id = UUID(str(payload["delivery_id"])) if payload.get("delivery_id") else uuid7()
    arq_try = job_try(ctx)
    # A scheduled retry or a "Send again" (`retry_outbound_deliveries`) names its attempt;
    # the outbox's own run, and arq's retries of a Sheets append, count with arq.
    attempt = int(payload.get("attempt") or 1) + arq_try - 1
    # The outbox message holding this body, recorded so a later retry can re-read it.
    # None for a sweep-run attempt, whose row already names it.
    message_id = outbox_message_id(JOB_NAME, ctx.get("job_id"))
    # A test delivery (D-1049, `events.queue_test_delivery`): made-up data, one attempt.
    is_test = bool(payload.get("test"))

    # ── 1. READ, and close. ────────────────────────────────────────────────────────
    #
    # NO TRANSACTION IS HELD ACROSS THE VENDOR CALL, and the vendor here is the CLIENT'S
    # OWN CRM (D-182). This used to be one `tenant_session` wrapping the load, the POST
    # and the write: a receiver that answers in nine seconds — an overloaded receiver, not
    # a dead one — parked one pooled connection per in-flight job, inside an open
    # transaction, for the whole nine. arq's default `max_jobs` is 10 against a
    # 16-connection pool with `max_overflow=1`, so ten slow deliveries starved the campaign
    # dispatch tick, which then reported `dispatch_tick_overrun` and pointed the operator
    # at the dispatcher for one client's slow CRM.
    #
    # Same shape `pipeline._copy_recording_once` uses for its 120-second vendor download
    # and `campaign_dispatch._dispatch_for_campaign` uses for its claim, followed rather
    # than re-invented (BACKEND-PATTERNS §5).
    async with tenant_session(tenant_id) as session:
        endpoint = await service.load_endpoint(session, endpoint_id)
        already_delivered = endpoint is not None and (
            _kind_of(endpoint) == service.SHEET_KIND
            and await service.delivery_status(session, delivery_id) == "delivered"
        )
        if endpoint is not None and not already_delivered and not is_test:
            data = await service.with_delivery_time_fields(
                session, endpoint=endpoint, event=event, data=data
            )

    if endpoint is None:
        log.info("outbound_endpoint_gone", extra={"tenant_id": str(tenant_id)})
        async with tenant_session(tenant_id) as session:
            await service.record_delivery(
                session,
                delivery_id=delivery_id,
                endpoint_id=endpoint_id,
                event=event,
                status="skipped",
                attempts=attempt,
                status_code=None,
                is_test=is_test,
            )
        return "endpoint_inactive"

    if is_test:
        return await _deliver_test(
            endpoint=endpoint,
            tenant_id=tenant_id,
            event=event,
            data=data,
            delivery_id=delivery_id,
            message_id=message_id,
            occurred_at=payload.get("occurred_at"),
        )

    if endpoint.get("paused"):
        # The breaker paused this endpoint (D-1049, `integrations/breaker.py`): kept for
        # Resume, which replays it in order, rather than sent to a receiver that has failed
        # for three days. Not an attempt, so the count stays at the attempts made.
        async with tenant_session(tenant_id) as session:
            await service.record_delivery(
                session,
                delivery_id=delivery_id,
                endpoint_id=endpoint_id,
                event=event,
                status=HELD,
                attempts=attempt - 1,
                status_code=None,
                reason="endpoint_paused",
                outbox_message_id=message_id,
            )
        return "held"

    if already_delivered:
        # A sheet cannot deduplicate for us and a duplicate row in a document a human is
        # reading cannot be un-seen, so the delivery log — the same row the forensic
        # screen shows, not a second bespoke mechanism — is the guard. Only `delivered`
        # blocks: a recorded ATTEMPT must not, or the ladder below would be decorative.
        # Not applied to the webhook path, which is documented at-least-once and whose
        # receivers dedupe on the envelope id (WEBHOOKS §1.5).
        #
        # READING IT ONE TRANSACTION EARLIER COSTS THIS GUARD NOTHING, which is why the
        # split is safe: the write it races is `record_delivery` below, and that only
        # commits AFTER the append it would suppress has already happened. A concurrent
        # duplicate saw `pending` under the old shape too — the row was uncommitted for
        # the whole ten seconds of the append. What actually keeps a retry from appending
        # twice is that arq runs one attempt at a time under one job id, and this guard
        # catches the retry AFTER the previous attempt committed.
        log.info("outbound_delivery_duplicate", extra={"delivery_id": str(delivery_id)})
        return "duplicate"

    skip_reason = (
        service.recording_ready_skip_reason(endpoint=endpoint, data=data)
        if event == service.RECORDING_READY_EVENT
        else None
    )
    if skip_reason is not None:
        # Not a failure and not retried: the client withdrew the opt-in, or the recording
        # is gone (erased, aged out) and there is nothing left to link. Recorded with its
        # reason so the client's own delivery screen says why nothing arrived.
        log.info(
            "outbound_delivery_skipped",
            extra={"tenant_id": str(tenant_id), "event": event, "reason": skip_reason},
        )
        async with tenant_session(tenant_id) as session:
            await service.record_delivery(
                session,
                delivery_id=delivery_id,
                endpoint_id=endpoint_id,
                event=event,
                status="skipped",
                attempts=attempt,
                status_code=None,
                reason=skip_reason,
            )
        return f"skipped {skip_reason}"

    # ── 2. The third party, with nothing checked out. ──────────────────────────────
    result = await _deliver_to_endpoint(
        endpoint=endpoint,
        tenant_id=tenant_id,
        event=event,
        data=data,
        delivery_id=delivery_id,
        attempt=attempt,
        payload_occurred_at=payload.get("occurred_at"),
        event_id=payload.get("event_id"),
    )
    # Object storage is a network round trip of its own, and it is best-effort by
    # design — it belongs on this side of the session boundary for the same reason the
    # delivery does.
    payload_ref = await _retain_body(
        tenant_id=tenant_id,
        endpoint_id=endpoint_id,
        delivery_id=delivery_id,
        event=event,
        data=data,
        result=result,
    )

    # A signed webhook waits for its next attempt as a row (`service.
    # WEBHOOK_RETRY_SCHEDULE`); a Sheets append keeps arq's shared ladder below.
    transient = not result.delivered and _is_transient(result)
    scheduled = (
        _kind_of(endpoint) == service.WEBHOOK_KIND
        and transient
        and attempt < service.WEBHOOK_MAX_ATTEMPTS
    )
    arq_retry = (
        transient and _kind_of(endpoint) != service.WEBHOOK_KIND and arq_try < service.MAX_ATTEMPTS
    )
    next_attempt_at = (
        datetime.now(UTC) + service.WEBHOOK_RETRY_SCHEDULE[attempt - 1] if scheduled else None
    )
    retry_delay_s = ladder_delay_s(RETRY_BACKOFF_S, arq_try) if arq_retry else 0.0
    if arq_retry:
        # Still being retried by arq, so `retrying` rather than `failed`: a failed row is on
        # the Needs-attention queue and offers "Send again", which would start a second
        # append beside the queued one. The time is the sweep's backstop for a retry the
        # queue lost, one claim lease after arq's own; the next attempt overwrites it.
        next_attempt_at = (
            datetime.now(UTC) + timedelta(seconds=retry_delay_s) + service.RETRY_CLAIM_LEASE
        )
    skipped = result.error in leadsquared.SKIPPED_REASONS
    if result.delivered:
        status = "delivered"
    elif skipped:
        status = "skipped"
    elif scheduled or arq_retry:
        status = service.RETRYING
    else:
        status = "failed"

    # ── 3. WRITE the outcome, in a transaction that opens after every wait is over. ──
    async with tenant_session(tenant_id) as session:
        await service.record_delivery(
            session,
            delivery_id=delivery_id,
            endpoint_id=endpoint_id,
            event=event,
            status=status,
            next_attempt_at=next_attempt_at,
            outbox_message_id=message_id,
            attempts=attempt,
            status_code=result.status_code,
            channel=result.channel,
            # WHY it failed, recorded rather than only logged. Until this was stored the
            # client's own screen could say no more than "sheets" — the transport's name
            # — for a delivery that failed because they had not shared the document with
            # us, which is a thing only they can fix and which no support ticket should
            # be needed to discover. Always one of OUR authored codes, never vendor
            # prose and never a payload (hard rule 6).
            reason=None if result.delivered else result.error,
            # The KEY of the body, never the body. Written in the same statement as the
            # status, so a delivery row and the evidence behind it arrive together.
            payload_ref=payload_ref,
        )

    if result.delivered:
        # An HTTP receiver's status code is the useful detail; an append has none, so it
        # names the channel instead of printing "delivered None".
        return (
            f"delivered {result.status_code}"
            if result.status_code is not None
            else f"delivered via {result.channel}"
        )

    if skipped:
        return f"skipped {result.error}"

    log.warning(
        "outbound_delivery_failed",
        # `reason` is either an HTTP status, an exception TYPE or one of our own
        # authored refusal codes — never vendor prose and never a payload (hard rule 6).
        extra={
            "tenant_id": str(tenant_id),
            "event": event,
            "channel": result.channel,
            "reason": result.error,
        },
    )
    if scheduled:
        assert next_attempt_at is not None
        return f"retry {attempt + 1} at {next_attempt_at.isoformat()}"
    if arq_retry:
        # The one exception type arq treats as "not finished". The delivery row is
        # already committed — the session closed above — so the retry starts from a
        # recorded attempt, not from nothing.
        raise Retry(defer=retry_delay_s)

    # Give up loudly, whether the budget ran out or the endpoint rejected the request
    # outright. The client's integration is broken and someone has to know; a silent
    # stop is indistinguishable from "no events happened".
    alert(
        "WORKER_DELIVERY",
        # One alert code for both kinds, because it is one runbook
        # (runbooks/webhook-delivery-failures.md) and one broken integration from the
        # client's point of view. The channel is in the detail so the responder knows
        # whether to look at an endpoint or a spreadsheet.
        "outbound_webhook_exhausted",
        detail=(
            f"{result.channel}: {result.error or 'unknown'} after {attempt} attempt(s)"
            if transient
            else f"{result.channel}: {result.error or 'unknown'} is permanent, not retried"
        ),
        tenant_id=str(tenant_id),
    )
    if transient:
        return f"exhausted after {attempt}"
    return f"rejected {result.status_code if result.status_code is not None else result.error}"


async def _deliver_test(
    *,
    endpoint: dict[str, Any],
    tenant_id: UUID,
    event: str,
    data: dict[str, Any],
    delivery_id: UUID,
    message_id: UUID | None,
    occurred_at: Any,
) -> str:
    """One signed test POST (D-1049). Made-up data, so no body is retained (it names no
    data subject), no retry is scheduled (the owner is watching for the answer now, and
    will press the button again) and no alert is raised. Recorded with `is_test` so the
    log shows it as a test and the breaker never counts it."""
    result = await _deliver_to_endpoint(
        endpoint=endpoint,
        tenant_id=tenant_id,
        event=event,
        data=data,
        delivery_id=delivery_id,
        attempt=1,
        payload_occurred_at=occurred_at,
        test=True,
    )
    async with tenant_session(tenant_id) as session:
        await service.record_delivery(
            session,
            delivery_id=delivery_id,
            endpoint_id=UUID(str(endpoint["id"])),
            event=event,
            status="delivered" if result.delivered else "failed",
            attempts=1,
            status_code=result.status_code,
            channel=result.channel,
            reason=None if result.delivered else result.error,
            outbox_message_id=message_id,
            is_test=True,
        )
    return f"test {'delivered' if result.delivered else 'failed'}"


async def retry_outbound_deliveries(ctx: dict[str, Any]) -> str:
    """Every ten seconds: re-enqueue the webhook deliveries whose scheduled retry (or
    "Send again") is due, each with its original outbox body, its delivery id and its
    attempt number.

    The claim and the enqueue share one transaction, so a queue that is down rolls the
    claim back and the next tick tries again. The job id names the delivery and the
    attempt, so a re-enqueue of the same attempt is refused by arq, and it is not an
    outbox job id, so `consume_outbox_once` runs it rather than skipping it as consumed.
    """
    del ctx
    enqueued = unheld = 0
    async with untenanted_session() as session:
        for due in await service.claim_due_retries(session):
            if due.payload is None:
                await service.fail_unheld_retry(session, delivery_id=due.delivery_id)
                unheld += 1
                continue
            await enqueue(
                JOB_NAME,
                {**due.payload, "attempt": due.attempt},
                job_id=job_id_for(JOB_NAME, "retry", str(due.delivery_id), str(due.attempt)),
            )
            enqueued += 1
    if unheld:
        log.info("outbound_retry_body_gone", extra={"count": unheld})
    return f"enqueued={enqueued} unheld={unheld}"


__all__ = ["deliver_outbound_webhook", "retry_outbound_deliveries"]
