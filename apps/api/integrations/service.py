"""Outbound CRM sync — us → the client's tools (D-23).

Three properties this module exists to guarantee, in the order they matter:

**Nothing is delivered that the domain write did not commit.** Every event goes out
through the transactional outbox (BACKEND-PATTERNS §4): `enqueue_event` writes the
outbox row in the CALLER's transaction, so "lead created but the CRM never heard" and
"CRM told about a lead that rolled back" are both impossible.

**Every request is signed, and the signature covers the timestamp.** HMAC-SHA256 over
`{timestamp}.{body}` in `X-Whyb-Signature`, the scheme SEC-COMP §5 requires of our
inbound partners and therefore the one we owe ours. Signing the body alone would let a
captured request be replayed forever; the timestamp gives the receiver a window to
reject.

**Payloads are redacted unless the endpoint asked otherwise, and D-436 does not change
that.** A lead's phone number is PII whether it is in a log line or an HTTP body, so the
envelope withholds it unless the endpoint is explicitly configured to receive it — an
opt-in the client makes about their own data, recorded in the config row rather than
assumed. D-436 unmasked the client's own SCREENS, where a role check stands behind the
reader; this is a body posted to a system we do not hold, and "who may see it there" is
a question the config row answers and nothing else can.

Delivery outcomes land in `webhook_deliveries(direction='out')`, which is the forensic
half of SEC-COMP §5 and the data the "webhook activity" screen reads.

**WHAT THAT TABLE CAN AND CANNOT ANSWER, because two documents send an investigator to
it and one of them used to overstate it (R-9).** The OUT direction is complete:
`record_delivery` upserts a row per delivery id whatever the outcome, so every attempt we
made — delivered, failed, skipped — is on file with its status, its attempts and its
`payload_ref`. The IN direction is NOT a record of what arrived, and must not be read as
one: `apps/voice-runtime/webhook_routes.py` writes its row inside `if claimed:`, so a
delivery refused at the source-IP check, refused over the size cap, refused as unkeyable,
or abandoned at the claim deadline leaves NOTHING here. The population an intrusion
investigation most wants is exactly the population absent from the table, and what carries
that signal instead is the alert stream — `INBOUND_REFUSAL_ALERTS` below is the list,
derived once and cited by OPERATIONS §7 rather than re-typed there.

**THIS GAP IS NOT CLOSED, AND THE REASON IT USED TO GIVE WAS WRONG** (D-219). It said
"closing it properly needs a bounded, aggregated counter rather than a row per refusal,
which needs the metrics pipeline `DEPLOYMENT.md` §8 defers". D-204 falsified the second
half while this was standing: `platform_engine_health` IS a bounded, aggregated
minute-bucket counter, it lives in Postgres, and it shipped without any metrics pipeline.
So the deferral had to be re-argued or discharged, and it survives on two reasons that are
about this endpoint rather than about missing infrastructure:

1. **Hard rule 3.** All four refusals happen on the receiver's ack path, and three of them
   happen before the request has become an event at all — the source check reads no body
   by design, "on a public, unsigned endpoint that ordering is the difference between a
   rejection and a memory-exhaustion primitive". A counter written there is a DB write
   beyond the minimal event row, which is the rule, not a preference.
2. **The write rate is the CALLER'S to choose.** `platform_engine_health` is written from
   OUR outbound failures, at a rate we control, which is what makes an upsert-per-event
   affordable there. On an unauthenticated public endpoint the same pattern hands a prober
   one database write per POST. A minute bucket is a smaller ROW than a row per refusal;
   it is the same NUMBER of writes, so it does not answer the objection that rejected the
   row per refusal — it only makes the amplifier tidier.

   What would answer it is in-process aggregation flushed on a timer, and that is a
   stateful receiver: hard rule 3's other half, and state that dies with a container the
   deploy recreates on every release (`DEPLOYMENT.md` §4b).

**`duplicate` IS NOT ONE OF THE FOUR.** R-9 listed it, and it is the one inbound outcome
that leaves no `webhook_deliveries` row and is still durably recorded:
`claim_inbox_event` bumps `webhook_inbox_events.duplicate_count` on the transition's own
row. It raises no alert because ordinary retries are not an incident — but a burst of
them is queryable evidence of a replay, which "deliberately silent" wrongly implied it
was not.

**Two endpoint kinds, ONE definition of "delivered".** D-23 promises webhooks *and*
Google Sheets. They differ only in the transport at the very end: the fan-out, the
per-endpoint redaction, the delivery id, the forensic row and the retry ladder are
shared, because a client asking "did my lead arrive?" must get an answer built the same
way whichever box they ticked. The sheets-specific pieces live below under
`# --- google sheets ---` and are used by `apps/workers/sheets_sync.py`.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import secrets
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Final
from uuid import UUID

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.compliance.audit import write_audit
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger, redact_mapping
from apps.api.core.queue import WORKER_MAX_TRIES
from apps.api.core.spreadsheet_safety import disarm_for_sheets
from apps.api.crm.turn_times import TimedLine, line_times, stored_timeline
from apps.api.db.base import uuid7
from apps.api.db.result import rowcount_of
from apps.api.integrations import leadsquared
from apps.api.integrations.egress_guard import (
    EgressRefusedError,
    assert_public_http_url,
    egress_client,
)
from apps.api.integrations.payload import FIELDS_KEY, event_value
from apps.api.public_api.version import CURRENT_VERSION
from apps.api.reliability.service import enqueue_outbox, enqueue_outbox_once

log = get_logger(__name__)

# The events a client endpoint may subscribe to (DATA-MODEL §6). Deliberately small:
# each one is a promise about payload shape we have to keep across versions.
EVENT_TYPES: tuple[str, ...] = (
    "lead.created",
    "lead.updated",
    "call.completed",
    "call.updated",
    "call.recording_ready",
    "campaign.completed",
    # The failure-state and compliance events (D-1049); producers in `integrations/events.py`.
    "call.not_connected",
    "call.inbound_missed",
    "campaign.status_changed",
    "lead.consent_changed",
    "dnc.added",
)

#: Each event as the owner reads it in a sentence ("A new lead did not reach your
#: spreadsheet"). The web's twin is `EVENT_LABELS` in `apps/web/src/lib/api/integrations.ts`;
#: `tests/owner_messages_guard_test.py` keeps this one covering `EVENT_TYPES`.
EVENT_WORDS: Final[dict[str, str]] = {
    "lead.created": "A new lead",
    "lead.updated": "A lead's changed details",
    "call.completed": "A finished call",
    "call.updated": "A call's changed outcome",
    "call.recording_ready": "A call recording",
    "campaign.completed": "A finished campaign",
    "call.not_connected": "A call that did not connect",
    "call.inbound_missed": "A missed call",
    "campaign.status_changed": "A campaign's start, pause or stop",
    "lead.consent_changed": "A change of permission",
    "dnc.added": "A number added to Do not call",
}

#: In an endpoint's `events`, "every event there is now" (D-1049). Expanded when the
#: endpoint is saved, so an event added later is not sent to a receiver that never saw it,
#: unless the endpoint also asked for that (`auto_subscribe_new_events`).
ALL_EVENTS: Final = "*"

#: The one event the recording/transcript opt-ins augment. Named rather than spelled at
#: the branch so the fan-out and the builder cannot disagree about which event is
#: call-shaped.
CALL_COMPLETED_EVENT = "call.completed"

#: A completed call whose reading changed after `call.completed` went out: the failed-read
#: retry read it again and its outcome came out different (D-841). Its own event rather
#: than a second `call.completed`, because that one was already delivered under its own id
#: and a receiver deduplicating on ids would take a re-send as news of a second call.
CALL_UPDATED_EVENT = "call.updated"

#: The fixed `data` keys of `call.completed` and `call.updated`, in their Sheets column
#: order. Beside them, `FIELDS_KEY` carries the details the agent captured, keyed by its own
#: schema: not a column, because each agent's keys differ, so a sheet names the ones it wants
#: as `fields.<key>` (`payload.event_value`).
CALL_EVENT_COLUMNS: tuple[str, ...] = (
    "call_id",
    "lead_id",
    "direction",
    "duration_s",
    "outcome",
    "sentiment",
    "summary",
    "business_outcome",
    "business_outcome_label",
)

#: Our copy of a call's recording has been stored (D-670). `call.completed` usually fires
#: before the carrier reports the recording, so its link is usually absent; this event is
#: the one that carries it. Sent only to endpoints with `include_recording_url` on, once
#: per (call, endpoint) — see `enqueue_events`.
RECORDING_READY_EVENT = "call.recording_ready"

#: Events a Google Sheet cannot take: the link this one carries expires within minutes,
#: so a cell holding it is a dead link. They have no `DEFAULT_SHEET_COLUMNS` layout, which
#: is what makes the Sheets route refuse them.
WEBHOOK_ONLY_EVENTS: frozenset[str] = frozenset({RECORDING_READY_EVENT})

#: The events whose body carries a link to OUR copy of the recording, signed per delivery
#: by `with_delivery_time_fields`.
RECORDING_LINK_EVENTS: frozenset[str] = frozenset({CALL_COMPLETED_EVENT, RECORDING_READY_EVENT})

#: The audit action written when an unredacted transcript is placed on a webhook body.
#: Read by `scripts/check_redaction_exposure.py`'s sibling audit checks the same way
#: `webhook_delivery.read_payload` is — a raw-PII egress that must leave a trail.
RAW_TRANSCRIPT_INCLUDED_ACTION = "webhook.raw_transcript_included"

# The endpoint kinds in `outbound_webhooks.kind`.
WEBHOOK_KIND = "webhook"
SHEET_KIND = "google_sheets"
#: The client's own LeadSquared, written through Lead.Capture (D-942, `leadsquared.py`).
LEADSQUARED_KIND = "leadsquared"

# Kinds `enqueue_event` will fan out to. Deliberately NOT `models.OUTBOUND_KINDS`: that
# tuple is the CHECK constraint — what may EXIST — and a kind added there must not start
# queueing deliveries into a worker that has no branch for it. A kind joins this tuple
# when it has a delivery path, and `tests/sheets_sync_test.py` asserts the two sets match
# so the reverse (a kind a client can configure and nothing delivers) cannot come back.
DELIVERABLE_KINDS: tuple[str, ...] = (WEBHOOK_KIND, SHEET_KIND, LEADSQUARED_KIND)


def subscribed_endpoint_sql(alias: str) -> str:
    """The predicate for "which endpoints does this event fan out to", spelled ONCE.

    Binds `:event` and `:kinds` — pass `{"event": ..., "kinds": list(DELIVERABLE_KINDS)}`.

    EXPORTED BECAUSE IT WAS RESTATED, and the restatement was already wrong.
    `workers/pipeline._pipeline_settled` probes "was a CRM fan-out owed for this call"
    and its own docstring says it mirrors this predicate; it asked `active = true AND
    'call.completed' = ANY(events)` and left the `kind` half out. The two agree today
    only because `ck_outbound_webhooks_kind_enum` happens to allow exactly
    `DELIVERABLE_KINDS` — so the day a third kind lands in the CHECK ahead of its
    delivery worker (the ordinary way a third kind arrives), `enqueue_event` writes zero
    outbox rows for that tenant while the probe expects the artefact anyway, and every
    completed call becomes a permanent `unfinished_pipeline` the poller re-drives once an
    hour WITH A BILLED EXTRACTION. Two spellings of one rule is a defect while they still
    agree; this is the same move `billing.caps.over_cap_sql` and
    `pipeline.EXTRACTION_OWED_SQL` already make.

    `alias` is required rather than defaulted: both call sites sit in a query with other
    tables in scope, and an unqualified `events`/`kind` resolving to somebody else's
    column is precisely the silent wrong answer this function exists to stop.
    """
    return (
        f"{alias}.active = true AND {alias}.kind = ANY(:kinds) AND (:event = ANY({alias}.events) "
        # An endpoint that asked for events added after it was saved (D-1049). A signed
        # webhook only: a sheet or a LeadSquared destination writes a fixed layout per event.
        f"OR ({alias}.auto_subscribe_new_events AND {alias}.kind = 'webhook'))"
    )


#: The arq job this module fans out to, promoted from a bare literal (P6.9). A job name
#: passed inline is invisible to `tests/job_registration_test.py`, whose entire purpose is
#: noticing a name no worker answers to — and the outbox publishes an unrecognised name
#: straight into arq's void while every screen above reports the message as queued.
#:
#: Spelled here rather than imported from `apps/workers/outbound_webhooks.py`, following
#: `compliance/deletion.DELETION_JOB`: the constant lives with the ENQUEUER so `apps/api`
#: never imports a worker module to name a job. `apps/workers/pipeline.py` declares the
#: same name as `OUTBOUND_WEBHOOK_JOB` for its own call site, and the registration guard
#: is what keeps the two agreeing with `settings.FUNCTIONS`.
OUTBOUND_WEBHOOK_JOB = "deliver_outbound_webhook"

#: Every webhook body's shape is the public API's current dated version: there is one, and
#: an endpoint is not pinned to a key that could name an older one.
WEBHOOK_API_VERSION: Final = CURRENT_VERSION

SIGNATURE_HEADER = "X-Whyb-Signature"
TIMESTAMP_HEADER = "X-Whyb-Timestamp"
EVENT_HEADER = "X-Whyb-Event"
DELIVERY_HEADER = "X-Whyb-Delivery"

#: The same four headers under the names receivers built before the rename check. Sent
#: beside the new ones so no receiver starts refusing our deliveries on rename day; they go
#: once every client has said their receiver reads the new names
#: (`docs/rebrand/MANUAL-TASKS.md` E4).
LEGACY_HEADER_PREFIX = "X-Calevate-"

# Receivers are third-party endpoints on Indian SMB infrastructure; slow is normal,
# hanging is not. The retry ladder is ARQ's, so the exhaustion threshold MUST be
# ARQ's budget — a local number larger than the real one means the last try does not
# know it is the last, and the exhausted alert never fires (found by the runbook
# audit, pinned by a test).
DELIVERY_TIMEOUT_S = 10.0
MAX_ATTEMPTS = WORKER_MAX_TRIES

#: A signed webhook's own retry schedule: the wait before each retry, indexed by the
#: attempt that just failed: eight attempts over about 27.6 hours. The first six waits are
#: the Standard Webhooks recommended schedule (5s, 5m, 30m, 2h, 5h, 10h; spec/standard-
#: webhooks.md "Retry schedule", read 26 Oct 2026), which then goes on to 14h, 20h and 24h;
#: we stop after one more 10h, so a receiver down for a day still gets every lead and a
#: dead one is reported the next day rather than the third. The
#: Sheets append keeps the shared `MAX_ATTEMPTS` ladder. The waits are rows, not arq
#: deferrals: `webhook_deliveries.next_attempt_at`, swept by
#: `workers/outbound_webhooks.retry_outbound_deliveries`, so a redeploy or a Redis restart
#: loses none of them.
WEBHOOK_RETRY_SCHEDULE: Final[tuple[timedelta, ...]] = (
    timedelta(seconds=5),
    timedelta(minutes=5),
    timedelta(minutes=30),
    timedelta(hours=2),
    timedelta(hours=5),
    timedelta(hours=10),
    timedelta(hours=10),
)
WEBHOOK_MAX_ATTEMPTS: Final = len(WEBHOOK_RETRY_SCHEDULE) + 1

#: The delivery status of a webhook waiting for its next scheduled attempt.
RETRYING: Final = "retrying"

#: How long a rotated-out webhook secret keeps signing, by default and at most (the
#: inbound twin's `ingest.service.MAX_GRACE_MINUTES`, one day).
ROTATION_GRACE_MINUTES: Final = 24 * 60

#: The four inbound outcomes that leave NO row in `webhook_deliveries`, by the alert code
#: each one raises. This is the list an intrusion investigation reads for inbound scope,
#: and it is here — beside the module docstring that argues why the table cannot answer —
#: rather than only in `runbooks/` and OPERATIONS §7, because two prose copies of a list
#: of alarm codes is how one of them goes stale (`scripts/check_alarm_wiring.py` exists
#: for that defect class).
#:
#: ORDERED AS THE RECEIVER REACHES THEM, which is also strongest-evidence first: the
#: source rejection carries the caller's IP, the size cap and the unkeyable payload carry
#: the engine only, and the claim timeout is ours rather than theirs (the database did not
#: answer inside `_DURABLE_DEADLINE_S`) and belongs on the list so an investigator reading
#: a gap in the accepted traffic can tell an attack from an outage.
INBOUND_REFUSAL_ALERTS = (
    "webhook_source_rejected",
    "webhook_payload_too_large",
    "webhook_unkeyable",
    "webhook_claim_timeout",
    # D-678: a signed delivery our side could not verify (intake key, secret lookup).
    "webhook_intake_unavailable",
)


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    """The outcome of ONE attempt at one endpoint, whatever the transport was."""

    delivered: bool
    status_code: int | None
    error: str | None = None
    # Which transport produced this. Written into the forensic row's `source`, so a
    # delivery log read six months later says how the lead was supposed to travel.
    channel: str = "http"
    # Whether another attempt could plausibly change the answer. `None` means "decide
    # from the HTTP status" — the webhook path's rules, which are the only ones a status
    # code can express. A transport with no status codes (the sheets append) MUST say,
    # because "no status" would otherwise read as a transport blip and a permanent
    # refusal would climb the ladder three times to reach the same no.
    transient: bool | None = None
    # EXACTLY what went on the wire, for the delivery-body retention (D-23). Reported by
    # the transport rather than rebuilt by the caller, because a body rebuilt from the
    # same inputs is a body that agrees with the mapping and the serializer we HAPPEN to
    # run today — and the whole value of the artifact is that it is what the client's
    # endpoint actually received, mapping renames and all.
    #
    # `repr=False`: this field is personal data, and a dataclass repr is one careless
    # `log.info(..., extra={"result": result})` away from a hard rule 6 violation.
    # Nothing that formats a `DeliveryResult` can print it by accident.
    sent_body: str | None = field(default=None, repr=False)


def secret_fingerprint(secret: str) -> str:
    """First 8 hex of the digest — enough to tell two secrets apart in a support call,
    useless for forging one.

    Lives here rather than beside either config screen because BOTH webhook directions
    need it: outbound endpoints show it for a signing secret they issued, inbound lead
    sources for a shared secret they accept. Two copies would be two answers to "is the
    value in my form vendor the one you hold" the first time somebody changed the
    length.
    """
    return hashlib.sha256(secret.encode()).hexdigest()[:8]


def _mac(secret: str, *, timestamp: str, body: str) -> str:
    return hmac.new(secret.encode(), f"{timestamp}.{body}".encode(), hashlib.sha256).hexdigest()


def sign_payload(
    secret: str, *, timestamp: str, body: str, previous_secret: str | None = None
) -> str:
    """`t={ts},v1={hex}` — the timestamp is INSIDE the signed string.

    A signature over the body alone is a bearer token for that body forever. With the
    timestamp signed, a receiver that rejects old timestamps also rejects replays, and
    an attacker cannot move a valid signature onto a fresh timestamp.

    During a rotation window (`previous_secret`) the header carries one `v1=` per secret,
    the current one first: `t={ts},v1={new},v1={old}`. That is Stripe's shape for the same
    header grammar (one v1 signature per active secret while a secret rolls; REPORTED from
    secondary write-ups of docs.stripe.com/webhooks, 26 Oct 2026), so a receiver that
    accepts any matching `v1` keeps verifying whichever secret it holds. Standard Webhooks
    separates its signatures with spaces instead; ours stays comma-separated because the
    header was already `key=value` pairs joined by commas.
    """
    header = f"t={timestamp},v1={_mac(secret, timestamp=timestamp, body=body)}"
    if previous_secret:
        header += f",v1={_mac(previous_secret, timestamp=timestamp, body=body)}"
    return header


def verify_signature(secret: str, *, header: str, body: str, tolerance_s: int = 300) -> bool:
    """The receiver's side, shipped so our docs can point at real code (and so the
    tests assert the scheme rather than our implementation of it). Accepts the header
    when ANY `v1` signature matches `secret`, which is what keeps a receiver working
    through a rotation whichever of the two secrets it holds."""
    pieces = [piece.split("=", 1) for piece in header.split(",") if "=" in piece]
    timestamps = [value for key, value in pieces if key == "t"]
    provided = [value for key, value in pieces if key == "v1"]
    if len(timestamps) != 1 or not provided:
        return False
    timestamp = timestamps[0]
    try:
        age = abs(int(datetime.now(UTC).timestamp()) - int(timestamp))
    except ValueError:
        return False
    if age > tolerance_s:
        return False
    expected = _mac(secret, timestamp=timestamp, body=body).encode("ascii")
    # Bytes: `compare_digest` raises TypeError on a `str` with any non-ASCII character.
    # Every candidate is compared, so the time taken does not say which one matched.
    matches = [hmac.compare_digest(expected, value.encode("utf-8")) for value in provided]
    return any(matches)


def build_envelope(
    *,
    event: str,
    tenant_id: UUID,
    delivery_id: UUID,
    data: dict[str, Any],
    occurred_at: str | None = None,
    event_id: UUID | str | None = None,
    test: bool = False,
) -> dict[str, Any]:
    """OUR envelope, stable across event types (D-23).

    `id` is the delivery id, not the object id, so a receiver deduplicating on it
    deduplicates RETRIES rather than collapsing two genuine updates to one lead.

    **`created_at` IS WHEN THE EVENT HAPPENED, NOT WHEN WE MANAGED TO POST IT**, and it
    used to be the second thing. `now()` was read HERE, in the delivery worker, which
    made the field two wrong things at once:

    * **It could not be used to order two updates to one lead.** Attempt 3 of an event
      enqueued at 09:00 is posted at 09:03 and carried `09:03`, so a receiver applying
      last-write-wins by timestamp would apply it AFTER an unrelated edit made at 09:01
      and delivered first — silently reverting the client's own newer data in their CRM.
      A receiver has no other ordering key: `delivery_id` is a uuid7 and therefore
      time-ordered, but nothing in docs/WEBHOOKS.md says so and no client should have to
      know our id scheme to sort their inbox.
    * **The same delivery id carried a different body on every attempt**, so the retained
      `sent_body` (D-23) and the copy the receiver kept could differ on a field for a
      delivery that is by contract one delivery.

    The fan-out stamps it once, in the caller's transaction, beside the `delivery_id`
    that is minted there for the identical reason. `None` falls back to now() for the
    outbox rows that were already queued when this changed, and for the direct callers
    (tests, the docs' worked example) that have no enqueue moment to name.
    """
    envelope: dict[str, Any] = {
        "id": str(delivery_id),
        # The dated version this body's shape belongs to (docs/WEBHOOKS.md §0), the one the
        # public API answers in.
        "api_version": WEBHOOK_API_VERSION,
        "event": event,
        "account_id": str(tenant_id),
        "created_at": occurred_at or datetime.now(UTC).isoformat(),
        "data": data,
    }
    # The EVENT's id (D-1049): one per event however many endpoints it fans out to, and the
    # id the events feed serves it under. Absent on an outbox row queued before it existed.
    if event_id is not None:
        envelope["event_id"] = str(event_id)
    # A test delivery says so in the body as well as in the log, so a receiver can drop it.
    if test:
        envelope["test"] = True
    return envelope


async def enqueue_event(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    event: str,
    data: dict[str, Any],
) -> int:
    """One object's event, fanned out. The single-row case of `enqueue_events`.

    Kept as the name every producer already calls, and implemented in terms of the
    plural rather than beside it: two fan-outs would be two answers to "which endpoints
    is this event for" and the second one is where `include_raw_phone` gets forgotten.
    """
    return await enqueue_events(session, tenant_id=tenant_id, event=event, rows=(data,))


#: The events that happen at most once per call, whatever re-runs their producer: the
#: feed row's id is fixed by the call (`feed.once_event_id`) and a repeat fans out nothing.
ONCE_PER_CALL_EVENTS: Final[frozenset[str]] = frozenset(
    {"call.recording_ready", "call.not_connected", "call.inbound_missed"}
)


def call_completed_event_id(call_id: UUID | str) -> UUID:
    """The feed's one `call.completed` for a call, whichever run of the pipeline wrote it."""
    from apps.api.integrations import feed

    return feed.once_event_id(f"{CALL_COMPLETED_EVENT}:{call_id}")


async def enqueue_call_update(
    session: AsyncSession, *, tenant_id: UUID, data: dict[str, Any]
) -> int:
    """`call.updated` when the call's result is not the one last told, and nothing when it is, or
    when the call was never told at all.

    Judged against the last event itself, in the transaction that writes the next: a run that
    stored a new result and died before telling it finds the old one still told, and tells it."""
    last = (
        await session.execute(
            text(
                "SELECT data ->> 'outcome', data ->> 'business_outcome' FROM integration_events "
                "WHERE call_id = :cid AND event_type = ANY(:events) "
                "ORDER BY txid DESC, created_at DESC LIMIT 1"
            ),
            {
                "cid": UUID(str(data["call_id"])),
                "events": [CALL_COMPLETED_EVENT, CALL_UPDATED_EVENT],
            },
        )
    ).first()
    if last is None or (last[0], last[1]) == (data["outcome"], data["business_outcome"]):
        return 0
    return await enqueue_event(session, tenant_id=tenant_id, event=CALL_UPDATED_EVENT, data=data)


async def enqueue_outcome_updates(session: AsyncSession, call_ids: Sequence[UUID]) -> int:
    """`call.updated` for each of these calls whose outcome is no longer the one last told, for a
    change made after the call was read: everything else is as that event told it. The caller
    has written the outcome and holds the calls' row locks."""
    changed = (
        await session.execute(
            text(
                "SELECT c.tenant_id, c.outcome_tag, told.data FROM calls c CROSS JOIN LATERAL ("
                "  SELECT e.data FROM integration_events e "
                "  WHERE e.call_id = c.id AND e.event_type = ANY(:events) "
                "  ORDER BY e.txid DESC, e.created_at DESC LIMIT 1) told "
                "WHERE c.id = ANY(:ids) AND c.erased_subject_ref IS NULL "
                "AND told.data ->> 'outcome' IS DISTINCT FROM c.outcome_tag ORDER BY c.id"
            ),
            {"ids": list(call_ids), "events": [CALL_COMPLETED_EVENT, CALL_UPDATED_EVENT]},
        )
    ).all()
    written = 0
    for tenant_id, outcome, data in changed:
        written += await enqueue_event(
            session,
            tenant_id=UUID(str(tenant_id)),
            event=CALL_UPDATED_EVENT,
            data={**data, "outcome": outcome},
        )
    return written


async def enqueue_events(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    event: str,
    rows: Sequence[dict[str, Any]],
) -> int:
    """Fan ONE event type over n objects out to every active endpoint subscribed to it —
    one outbox row per (object, endpoint), in the caller's transaction.

    One row per endpoint rather than one per event: endpoints fail independently, and a
    shared row would make a dead endpoint retry deliveries that already succeeded
    elsewhere.

    **Plural because a bulk edit is one transaction and n events.** `crm.service`'s bulk
    action moves up to `MAX_BULK_LEADS` leads in a single request, and calling the
    singular form per lead would re-run the endpoint SELECT once per lead — 500 identical
    queries inside one transaction for a set of endpoints that cannot change while it is
    open. The endpoints are read ONCE here and the loop is pure INSERTs.

    **Redaction happens HERE, per endpoint, because the fan-out is the last point that
    still knows which endpoint a payload is for.** The raw phone is a per-endpoint
    opt-in (docs/WEBHOOKS.md §1.2, recorded as `mapping.include_raw_phone`), and a
    caller that masked once before this call could not express it — every endpoint got
    the same body, so the opt-in was documented and unreachable. Masking on this side
    of the fan-out also means a caller that simply passes the domain row cannot leak:
    an endpoint that did not ask never gets a raw number in its outbox row.

    Returns the number of OUTBOX ROWS written, which for a single object is the number of
    endpoints — the meaning `enqueue_event`'s callers already assert on.
    """
    if event not in EVENT_TYPES:
        raise ValueError(f"unknown outbound event: {event}")
    if not rows:
        # No objects changed, so no endpoint is told anything. Returning before the
        # SELECT keeps a bulk action that moved nothing free of a query as well as of
        # deliveries.
        return 0

    # The events feed's row for each object (D-1049), written whether or not any endpoint
    # is subscribed: a receiver that pulls has no endpoint. Its id rides on every delivery
    # of the same event as `event_id`.
    from apps.api.integrations import feed

    once_keys: list[str | None] = [
        f"{event}:{data.get('call_id')}"
        if event in ONCE_PER_CALL_EVENTS | {CALL_COMPLETED_EVENT} and data.get("call_id")
        else None
        for data in rows
    ]
    event_ids = await feed.record_events(
        session, tenant_id=tenant_id, event=event, rows=rows, once_keys=once_keys
    )
    if event == CALL_COMPLETED_EVENT:
        # Once in the feed, and still fanned out on a re-run: which endpoints have had it is
        # the caller's to know (`calls.crm_notified_at`), and one added since has not.
        event_ids = [
            eid or call_completed_event_id(str(data["call_id"]))
            for data, eid in zip(rows, event_ids, strict=True)
        ]
    fresh = [(data, eid) for data, eid in zip(rows, event_ids, strict=True) if eid is not None]
    if not fresh:
        return 0

    # Every kind we can actually deliver, not just `webhook`: a client who picked
    # Google Sheets subscribed to the same events and gets the same fan-out. The kind
    # is NOT copied into the payload — the worker reads it off the endpoint row, which
    # is the only place it can change.
    #
    # The two transcript opt-ins ride here too, for the same reason the raw-phone opt-in
    # does: the fan-out is the last point that still knows WHICH endpoint a payload is for,
    # so a transcript can only be added — or withheld — per endpoint here. The recording
    # opt-in does not: its link expires, so the worker signs it per delivery
    # (`with_delivery_time_fields`).
    endpoints = (
        await session.execute(
            text(
                "SELECT w.id, w.mapping, w.include_transcript, "
                "w.include_raw_transcript, w.include_recording_url "
                "FROM outbound_webhooks w WHERE " + subscribed_endpoint_sql("w")
            ),
            {"event": event, "kinds": list(DELIVERABLE_KINDS)},
        )
    ).all()

    is_call_completed = event == CALL_COMPLETED_EVENT
    is_recording_ready = event == RECORDING_READY_EVENT
    # ONE reading of the clock for the whole fan-out. A bulk edit is one transaction and
    # n events, and n endpoints each get the same event: they describe the same instant,
    # and n clock reads would spread one edit over a few milliseconds of `created_at` for
    # no reason a receiver could ever act on.
    occurred_at = datetime.now(UTC).isoformat()

    written = 0
    for endpoint_id, mapping, inc_transcript, inc_raw_transcript, inc_recording in endpoints:
        if is_recording_ready and not inc_recording:
            # The event exists to carry the recording link, so it goes only where the
            # client opted into that link. Subscribing without the opt-in is refused at
            # registration; this covers a row written before that check.
            continue
        opted_in = raw_phone_opted_in(mapping)
        captured = captured_fields_opted_in(mapping)
        for data, event_id in fresh:
            payload_data = lead_payload(data, include_raw_phone=opted_in)
            if not captured:
                payload_data.pop(FIELDS_KEY, None)
            if is_call_completed and (inc_transcript or inc_raw_transcript):
                # Only opted-in endpoints pay for the extra reads and the audit write.
                # Not folded into `lead_payload` because it is call-shaped and needs the
                # session (transcript reads) and the tenant (the raw audit row) — none of
                # which a pure masking pass over a lead row has.
                payload_data = await call_completed_payload(
                    session,
                    base=payload_data,
                    tenant_id=tenant_id,
                    endpoint_id=endpoint_id,
                    include_transcript=bool(inc_transcript),
                    include_raw_transcript=bool(inc_raw_transcript),
                )
            outbox_payload = {
                "tenant_id": str(tenant_id),
                "endpoint_id": str(endpoint_id),
                "event": event,
                "data": payload_data,
                # Minted HERE, not in the worker: ARQ replays the same payload on
                # retry, so a worker-side id would mint a new one per attempt and the
                # "one forensic row per delivery" claim would be false — and a
                # receiver deduplicating on it would treat every retry as a new event.
                "delivery_id": str(uuid7()),
                # Stamped here for the SAME reason, one line up: it is when the event
                # happened, and a worker-side read of the clock would make it when we
                # managed to post it. `build_envelope` carries the argument.
                "occurred_at": occurred_at,
                "event_id": str(event_id),
            }
            if is_recording_ready:
                # At most once per (call, endpoint), decided by the database rather than
                # by the caller's CAS alone: a re-run copy, a replayed job or a second
                # producer cannot tell the same CRM twice that one recording is ready.
                if await enqueue_outbox_once(
                    session,
                    job=OUTBOUND_WEBHOOK_JOB,
                    payload=outbox_payload,
                    dedupe_key=recording_ready_dedupe_key(
                        call_id=str(data.get("call_id") or ""), endpoint_id=endpoint_id
                    ),
                ):
                    written += 1
                continue
            await enqueue_outbox(session, job=OUTBOUND_WEBHOOK_JOB, payload=outbox_payload)
            written += 1
    return written


def recording_ready_dedupe_key(*, call_id: str, endpoint_id: UUID | str) -> str:
    """The outbox promise "this endpoint hears once that this call's recording is ready"."""
    if not call_id:
        raise ValueError(f"{RECORDING_READY_EVENT} needs a call_id")
    return f"recording-ready:{call_id}:{endpoint_id}"


async def load_endpoint(session: AsyncSession, endpoint_id: UUID) -> dict[str, Any] | None:
    """The endpoint as the worker sees it. MUST run inside a `tenant_session`: this is a
    plain select and RLS on `outbound_webhooks` is the whole of its tenant scoping, so a
    neighbour's endpoint id returns None rather than a row (hard rule 1)."""
    row = (
        await session.execute(
            text(
                "SELECT id, url, secret_ref, mapping, active, kind, include_recording_url, "
                "CASE WHEN previous_secret_expires_at > now() THEN previous_secret_ref END, "
                "include_transcript, include_raw_transcript, paused_at "
                "FROM outbound_webhooks WHERE id = :id"
            ),
            {"id": endpoint_id},
        )
    ).first()
    if row is None or not row[4]:
        return None
    # `secret` is the raw signing secret for a webhook and a secrets-manager REFERENCE
    # for a sheet (DATA-MODEL §6) — the column holds whichever the kind implies, and
    # neither is ever logged.
    return {
        "id": row[0],
        "url": row[1],
        "secret": row[2],
        "mapping": row[3] or {},
        "kind": row[5],
        "include_recording_url": bool(row[6]),
        # The secret a rotation retired, while its window is open; None after it.
        "previous_secret": row[7],
        "include_transcript": bool(row[8]),
        "include_raw_transcript": bool(row[9]),
        "include_raw_phone": raw_phone_opted_in(row[3]),
        # Paused by the breaker (D-1049): the worker holds the delivery instead of sending.
        "paused": row[10] is not None,
    }


def raw_phone_opted_in(mapping: dict[str, Any] | None) -> bool:
    """The endpoint's raw-phone opt-in (docs/WEBHOOKS.md §1.2), recorded in `mapping`."""
    return bool((mapping or {}).get("include_raw_phone"))


def captured_fields_opted_in(mapping: dict[str, Any] | None) -> bool:
    """Whether this endpoint receives a call's captured details (`FIELDS_KEY`).

    They are the client's own answers, read out of a call, landing in a third party's
    system, so they leave only where the endpoint asked: `include_captured_fields` in its
    mapping, or a Sheets column, webhook rename or LeadSquared attribute that names one
    (`fields.<key>`). An endpoint that asked for neither gets the payload it always had."""
    m = mapping or {}
    if m.get("include_captured_fields") is True:
        return True
    # A webhook's `fields` maps ours to theirs and LeadSquared's theirs to ours: read both.
    renames = m.get("fields")
    pairs = [*renames.keys(), *renames.values()] if isinstance(renames, dict) else []
    named = [*(m.get("columns") or []), *pairs]
    return any(isinstance(n, str) and n.startswith(f"{FIELDS_KEY}.") for n in named)


#: The body keys each transcript opt-in adds at fan-out (`call_completed_payload`), and the
#: endpoint flag that must still be on when the body is sent.
_TRANSCRIPT_KEYS_BY_OPT_IN: Final = (
    ("transcript", "include_transcript"),
    ("raw_transcript", "include_raw_transcript"),
)


async def with_delivery_time_fields(
    session: AsyncSession, *, endpoint: dict[str, Any], event: str, data: dict[str, Any]
) -> dict[str, Any]:
    """`data` widened by what must be minted per delivery attempt rather than at fan-out.

    The recording link is the one such field: it lives `PRESIGN_TTL_S`, and a link signed
    when the event was queued is already dead on a delivery made later — a backlog, the
    retry ladder, a dead-letter replay — while docs/WEBHOOKS.md §1.7 tells the receiver it
    is good when the delivery arrives. Read from the endpoint as it is NOW, so an opt-in
    withdrawn after the event was queued is honoured, and from the call as it is now, so a
    recording erased in between is not linked. Never mutates `data`.

    `call.recording_ready` also takes `lead_id` and `duration_s` from the call as it is now:
    the copy that queues it usually finishes before the post-call pipeline has resolved the
    lead, so a value read at fan-out would be null where a later one is not.

    A transcript is added at fan-out, so a body queued before the owner switched its
    opt-in off still holds it; it is taken out here, against the endpoint as it is now,
    so a retry or a "Send again" never carries call content the owner has withdrawn.
    """
    withheld = [
        key
        for key, opt_in in _TRANSCRIPT_KEYS_BY_OPT_IN
        if key in data and not endpoint.get(opt_in)
    ]
    if withheld:
        data = {key: value for key, value in data.items() if key not in withheld}
    # The raw phone is applied at fan-out like a transcript, so a body queued while the
    # endpoint was opted in is masked here once the owner has switched the opt-in off.
    if not endpoint.get("include_raw_phone"):
        data = lead_payload(data, include_raw_phone=False)
    # Captured details likewise, against the endpoint's mapping as it is now.
    if FIELDS_KEY in data and not captured_fields_opted_in(endpoint.get("mapping")):
        data = {key: value for key, value in data.items() if key != FIELDS_KEY}
    if event not in RECORDING_LINK_EVENTS or not endpoint.get("include_recording_url"):
        return data
    call_id = data.get("call_id")
    if not call_id:
        return data
    widened = dict(data)
    if event == RECORDING_READY_EVENT:
        widened.update(await _recording_ready_call_fields(session, UUID(str(call_id))))
    url = await _recording_url(session, UUID(str(call_id)))
    if url is not None:
        widened["recording_url"] = url
    return widened


async def _recording_ready_call_fields(session: AsyncSession, call_id: UUID) -> dict[str, Any]:
    row = (
        await session.execute(
            text("SELECT lead_id, duration_s FROM calls WHERE id = :cid"), {"cid": call_id}
        )
    ).first()
    if row is None:
        return {}
    return {"lead_id": str(row[0]) if row[0] else None, "duration_s": row[1]}


def recording_ready_skip_reason(*, endpoint: dict[str, Any], data: dict[str, Any]) -> str | None:
    """Why a `call.recording_ready` delivery must not go out, or None to send it.

    A recording-ready event with no link is a promise of nothing. The opt-in is read from
    the endpoint as it is NOW, so withdrawing it stops deliveries already queued. A link is
    missing when the recording was erased or aged out since the event was queued, or when
    the store could not sign one (`presign_failed` in the log names that cause).
    """
    if not endpoint.get("include_recording_url"):
        return "recording_opt_in_withdrawn"
    if not data.get("recording_url"):
        return "recording_unavailable"
    return None


def assert_raw_transcript_opt_in(
    *, include_transcript: bool, include_raw_transcript: bool, role: str | None
) -> None:
    """Refuse a raw-transcript opt-in the caller may not make (hard rule 5).

    Raw widens a transcript already asked for, so a lone raw switch is refused; and sending
    the unredacted transcript to a third party is the same class of act as reading it, so
    it needs `calls:read_raw` whatever role reaches the endpoint routes."""
    from apps.api.core.rbac import role_has

    if not include_raw_transcript:
        return
    if not include_transcript:
        raise ProblemError(
            kind="validation",
            code="raw_transcript_requires_transcript",
            title="Raw transcript needs the transcript opt-in too",
            detail=(
                "The unredacted transcript widens the redacted one, so “the transcript, "
                "redacted” has to be switched on before “the transcript, unredacted” "
                "can be."
            ),
            remediation="Turn on the redacted transcript as well, or turn off the raw one.",
            fields=[
                {
                    "field": "include_raw_transcript",
                    "rule": "requires",
                    "message": "include_transcript must be true",
                }
            ],
        )
    if role is None or not role_has(role, "calls:read_raw"):
        raise ProblemError.forbidden(
            "Sending the unredacted transcript to an endpoint needs the same "
            "permission as reading a raw transcript."
        )


def assert_recording_ready_opt_in(*, events: Sequence[str], include_recording_url: bool) -> None:
    """Refuse `call.recording_ready` without the recording opt-in: the fan-out sends that
    event only to endpoints that opted into the link (`enqueue_events`), so the
    subscription alone would register an endpoint that is never sent anything."""
    if RECORDING_READY_EVENT not in events or include_recording_url:
        return
    raise ProblemError(
        kind="validation",
        code="recording_ready_requires_recording_url",
        title="Recording ready needs the recording link",
        detail=(
            "“Recording ready” sends the link to the call recording, so “a link to the "
            "recording” has to be switched on for this endpoint too."
        ),
        remediation="Turn on the recording link as well, or untick “Recording ready”.",
        fields=[
            {
                "field": "include_recording_url",
                "rule": "requires",
                "message": "include_recording_url must be true for call.recording_ready",
            }
        ],
    )


@dataclass(frozen=True, slots=True)
class CreatedEndpoint:
    id: UUID
    #: The signing secret, returned this once and never again.
    secret: str
    host: str
    port: int
    #: The subscription as stored, `*` expanded.
    events: tuple[str, ...] = ()


def expand_events(
    events: Sequence[str], *, include_recording_url: bool, auto_subscribe_new_events: bool
) -> list[str]:
    """The stored subscription for what a caller asked for (D-1049).

    `*` becomes every event that exists now. `call.recording_ready` is in it only with the
    recording opt-in, because that event is never sent without it (`enqueue_events`), and a
    wildcard must not register a subscription that is refused when named.
    `auto_subscribe_new_events` is accepted only with `*`: "and every event added later" is
    a widening of "every event", never of a hand-picked list."""
    wildcard = ALL_EVENTS in events
    if auto_subscribe_new_events and not wildcard:
        raise ProblemError(
            kind="validation",
            code="auto_subscribe_needs_all_events",
            title="New events need every event",
            detail="Receiving events we add later is offered only with every event (`*`).",
            remediation="Choose every event (`*`), or stop asking for events added later.",
            fields=[
                {
                    "field": "auto_subscribe_new_events",
                    "rule": "requires",
                    "message": 'events must be ["*"]',
                }
            ],
        )
    if not wildcard:
        return list(dict.fromkeys(events))
    return [
        event for event in EVENT_TYPES if event != RECORDING_READY_EVENT or include_recording_url
    ]


async def create_webhook_endpoint(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    url: str,
    events: Sequence[str],
    include_recording_url: bool,
    include_transcript: bool,
    include_raw_transcript: bool,
    role: str | None,
    auto_subscribe_new_events: bool = False,
    managed_by_key_id: UUID | None = None,
) -> CreatedEndpoint:
    """Register a webhook endpoint: `POST /v1/integrations/endpoints`, Pip's
    `crm_endpoint_create` and a key's `/api/v1` create (`integrations/machine.py`). The
    destination is vetted before the row exists and again on every delivery (`deliver`),
    because the tenant controls that name's DNS."""
    assert_raw_transcript_opt_in(
        include_transcript=include_transcript,
        include_raw_transcript=include_raw_transcript,
        role=role,
    )
    stored = expand_events(
        events,
        include_recording_url=include_recording_url,
        auto_subscribe_new_events=auto_subscribe_new_events,
    )
    assert_recording_ready_opt_in(events=stored, include_recording_url=include_recording_url)
    destination = await assert_public_http_url(url)
    endpoint_id = uuid7()
    secret = secrets.token_urlsafe(32)
    await session.execute(
        text(
            "INSERT INTO outbound_webhooks (id, tenant_id, kind, url, secret_ref, events, "
            "include_recording_url, include_transcript, include_raw_transcript, "
            "auto_subscribe_new_events, managed_by_key_id, "
            "active, created_at, updated_at) VALUES (:id, :tid, 'webhook', :url, :secret, "
            ":events, :inc_recording, :inc_transcript, :inc_raw_transcript, :auto, :key, "
            "true, now(), now())"
        ),
        {
            "id": endpoint_id,
            "tid": tenant_id,
            "url": url,
            "secret": secret,
            "events": stored,
            "inc_recording": include_recording_url,
            "inc_transcript": include_transcript,
            "inc_raw_transcript": include_raw_transcript,
            "auto": auto_subscribe_new_events,
            "key": managed_by_key_id,
        },
    )
    return CreatedEndpoint(
        id=endpoint_id,
        secret=secret,
        host=destination.host,
        port=destination.port,
        events=tuple(stored),
    )


@dataclass(frozen=True, slots=True)
class EndpointChoices:
    """What can be changed on an endpoint after it exists. The destination is not among
    them: pointing lead data somewhere new is a new endpoint, behind its emailed code."""

    kind: str
    events: tuple[str, ...]
    include_recording_url: bool
    include_transcript: bool
    include_raw_transcript: bool
    include_raw_phone: bool = False
    auto_subscribe_new_events: bool = False
    #: The API key that created it through `/api/v1`, or None (`integrations/machine.py`).
    managed_by_key_id: UUID | None = None


#: The emailed-code verb for switching call content on for an existing endpoint, beside the
#: create's `create_endpoint`: the console edit and Pip's `crm_endpoint_edit` ask for it.
ENDPOINT_OPT_IN_VERB: Final = "endpoint_opt_in"


def opens_call_content(
    before: EndpointChoices,
    *,
    include_recording_url: bool,
    include_transcript: bool,
    include_raw_transcript: bool,
) -> bool:
    """Does this change switch ON a recording link or a transcript the endpoint was not sent?
    Switching one off, or changing only the events, sends nothing new."""
    return (
        (include_recording_url and not before.include_recording_url)
        or (include_transcript and not before.include_transcript)
        or (include_raw_transcript and not before.include_raw_transcript)
    )


async def read_endpoint_choices(session: AsyncSession, endpoint_id: UUID) -> EndpointChoices:
    row = (
        await session.execute(
            text(
                "SELECT kind, events, include_recording_url, include_transcript, "
                "include_raw_transcript, active, mapping, auto_subscribe_new_events, "
                "managed_by_key_id FROM outbound_webhooks WHERE id = :id"
            ),
            {"id": endpoint_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Endpoint")
    if not row[5]:
        raise ProblemError.business_rule(
            "endpoint_inactive",
            "This endpoint is switched off, so there is nothing to change.",
            remediation="Add the destination again to start sending to it.",
        )
    return EndpointChoices(
        kind=str(row[0]),
        events=tuple(row[1] or ()),
        include_recording_url=bool(row[2]),
        include_transcript=bool(row[3]),
        include_raw_transcript=bool(row[4]),
        include_raw_phone=raw_phone_opted_in(row[6]),
        auto_subscribe_new_events=bool(row[7]),
        managed_by_key_id=UUID(str(row[8])) if row[8] else None,
    )


def assert_leadsquared_events(events: Sequence[str]) -> None:
    """A LeadSquared destination writes a lead and its call results, nothing else."""
    unsupported = sorted(set(events) - set(leadsquared.EVENTS))
    if unsupported:
        raise ProblemError(
            kind="validation",
            code="leadsquared_event_unsupported",
            title="LeadSquared cannot take that event",
            detail="A LeadSquared destination takes leads and call results only: "
            + ", ".join(unsupported),
            remediation="Choose new leads, lead changes or call results.",
        )


async def update_endpoint(
    session: AsyncSession,
    *,
    endpoint_id: UUID,
    events: Sequence[str],
    include_recording_url: bool,
    include_transcript: bool,
    include_raw_transcript: bool,
    role: str | None,
    include_raw_phone: bool | None = None,
    auto_subscribe_new_events: bool | None = None,
) -> EndpointChoices:
    """Change which events an ACTIVE endpoint receives and what each carries:
    `PATCH /v1/integrations/endpoints/{id}` and Pip's `crm_endpoint_edit`. Returns what
    the row held before, for the audit row and Pip's Undo.

    The same body checks as the create (`assert_raw_transcript_opt_in`,
    `assert_recording_ready_opt_in`). A Google Sheets destination takes events only: it
    writes rows, never a recording link or a transcript. The row is locked first so two
    edits serialise rather than each computing from the same "before".

    `include_raw_phone` None leaves the raw-phone opt-in as it is. False switches it off,
    and the worker masks the number on every delivery from then on, retries of bodies
    queued earlier included (`with_delivery_time_fields`). True is accepted only where it
    is already on: the opt-in is made with our team (docs/WEBHOOKS.md §1.2), never here."""
    if not events:
        raise ProblemError(
            kind="validation",
            code="endpoint_needs_an_event",
            title="Choose at least one event",
            detail="An endpoint with no events would never be sent anything.",
            remediation="Tick at least one event, or switch the endpoint off instead.",
        )
    unknown = sorted(set(events) - set(EVENT_TYPES) - {ALL_EVENTS})
    if unknown:
        raise ProblemError(
            kind="validation",
            code="unknown_event",
            title="Unknown event",
            detail="One of the events is not offered: " + ", ".join(unknown),
            remediation="Choose from the events the Integrations screen lists.",
        )
    await session.execute(
        text("SELECT 1 FROM outbound_webhooks WHERE id = :id FOR UPDATE"), {"id": endpoint_id}
    )
    before = await read_endpoint_choices(session, endpoint_id)
    if auto_subscribe_new_events is None:
        # Left out: kept while the subscription is still "every event", dropped with it.
        auto_subscribe_new_events = before.auto_subscribe_new_events and ALL_EVENTS in events
    if auto_subscribe_new_events and before.kind != WEBHOOK_KIND:
        raise ProblemError.business_rule(
            "sheets_endpoint_events_only",
            "This destination writes a fixed layout for each event, so it cannot take "
            "events we add later.",
            remediation="Choose the events for this destination one by one.",
        )
    events = expand_events(
        events,
        include_recording_url=include_recording_url,
        auto_subscribe_new_events=auto_subscribe_new_events,
    )
    extras = include_recording_url or include_transcript or include_raw_transcript
    if before.kind != WEBHOOK_KIND and extras:
        raise ProblemError.business_rule(
            "sheets_endpoint_events_only",
            "A Google Sheets destination writes rows; it cannot carry recordings or transcripts.",
            remediation="Change only the events for this destination.",
        )
    if before.kind == LEADSQUARED_KIND:
        assert_leadsquared_events(events)
    assert_raw_transcript_opt_in(
        include_transcript=include_transcript,
        include_raw_transcript=include_raw_transcript,
        role=role,
    )
    assert_recording_ready_opt_in(events=events, include_recording_url=include_recording_url)
    if include_raw_phone and not before.include_raw_phone:
        raise ProblemError.business_rule(
            "raw_phone_opt_in_with_us",
            "Sending full phone numbers is switched on with our team, not here.",
            remediation="Ask our team to send full numbers to this destination.",
        )
    raw_phone = before.include_raw_phone if include_raw_phone is None else include_raw_phone
    await session.execute(
        text(
            "UPDATE outbound_webhooks SET events = :events, "
            "include_recording_url = :rec, include_transcript = :tr, "
            "include_raw_transcript = :raw, auto_subscribe_new_events = :auto, "
            "mapping = CASE WHEN :phone THEN mapping "
            "ELSE mapping - 'include_raw_phone' END, "
            "updated_at = now() WHERE id = :id"
        ),
        {
            "id": endpoint_id,
            "auto": auto_subscribe_new_events,
            "events": list(events),
            "rec": include_recording_url,
            "tr": include_transcript,
            "raw": include_raw_transcript,
            "phone": raw_phone,
        },
    )
    return before


async def deactivate_endpoint(session: AsyncSession, *, endpoint_id: UUID) -> bool:
    """CAS on the flag (BACKEND-PATTERNS §5); True when THIS call is what changed it.

    Same shape as the inbound twin, `ingest.service.set_active`, deliberately: the two
    directions of D-23 are one surface to a client and answering "disabled" one way and
    "not found" the other for the identical second click is a difference nobody asked
    for. This used to be the route's single UPDATE, whose CAS predicate (`active = true`)
    and existence check were the same statement — so `rowcount == 0` meant either "no
    such endpoint" or "already off", and the second click of Disable was told the
    endpoint did not exist. DELETE is required to be idempotent (RFC 9110 §9.2.2: the
    side effects of N > 1 identical requests are the same as for one), and it was also
    simply a false statement about a row we can see.

    The CAS still runs FIRST and unconditionally, so two concurrent disables both reach
    the database and exactly one of them reports the transition; the SELECT below only
    ever runs after the write lost, and only to name which of the two zero-row facts it
    was. It cannot reintroduce a read-then-write race because it writes nothing.

    MUST run inside a `tenant_session`: both statements are scoped by RLS alone, so a
    neighbour's endpoint id disables nothing and then reads no row — it 404s exactly
    like an id that never existed, which is the answer `ProblemError.not_found`
    documents as deliberate (hard rule 1).
    """
    result = await session.execute(
        text(
            # A retiring secret goes with the endpoint, as the inbound twin's does.
            "UPDATE outbound_webhooks SET active = false, previous_secret_ref = NULL, "
            "previous_secret_expires_at = NULL, updated_at = now() "
            "WHERE id = :id AND active = true"
        ),
        {"id": endpoint_id},
    )
    if rowcount_of(result) == 1:
        await _forget_leadsquared_keys(session, endpoint_id=endpoint_id)
        return True
    exists = (
        await session.execute(
            text("SELECT 1 FROM outbound_webhooks WHERE id = :id"), {"id": endpoint_id}
        )
    ).first()
    if exists is None:
        raise ProblemError.not_found("Endpoint")
    return False


async def _forget_leadsquared_keys(session: AsyncSession, *, endpoint_id: UUID) -> None:
    """A stopped LeadSquared destination's sealed keys go with it. Nothing re-activates an
    endpoint (connecting again seals new keys), so keys left behind would be held with no
    use; kept only while another active destination still sends with them."""
    await session.execute(
        text(
            "DELETE FROM integration_credentials c USING outbound_webhooks w "
            "WHERE w.id = :id AND w.kind = :kind AND c.id::text = w.secret_ref "
            "AND NOT EXISTS (SELECT 1 FROM outbound_webhooks o WHERE o.active "
            "AND o.secret_ref = w.secret_ref AND o.id <> w.id)"
        ),
        {"id": endpoint_id, "kind": LEADSQUARED_KIND},
    )


@dataclass(frozen=True, slots=True)
class SecretRotation:
    secret: str
    previous_secret_expires_at: datetime | None


async def rotate_endpoint_secret(
    session: AsyncSession, *, endpoint_id: UUID, grace_minutes: int
) -> SecretRotation:
    """Give an active webhook endpoint a new signing secret, in place.

    The old secret keeps signing beside the new one for `grace_minutes` (every delivery
    carries both signatures, `sign_payload`), so the client can deploy the new secret to
    their receiver without one delivery failing verification; `grace_minutes = 0` retires
    it at once, which is what a leaked secret needs. One UPDATE, so the row never holds a
    new secret without the record of the old one (`ingest.service.rotate_secret`'s
    argument). A rotation during a rotation retires the older of the two immediately: only
    the secret being replaced is kept. Sheets endpoints hold a credential reference, not a
    signing secret, and are refused.
    """
    if not 0 <= grace_minutes <= ROTATION_GRACE_MINUTES:
        raise ProblemError(
            kind="validation",
            code="grace_out_of_range",
            title="Grace period out of range",
            detail=f"The old secret may stay valid for at most {ROTATION_GRACE_MINUTES} minutes.",
            fields=[{"field": "grace_minutes", "rule": "range", "message": str(grace_minutes)}],
        )
    secret = secrets.token_urlsafe(32)
    row = (
        await session.execute(
            text(
                "UPDATE outbound_webhooks SET secret_ref = :new, "
                "  previous_secret_ref = CASE WHEN :grace > 0 THEN secret_ref END, "
                "  previous_secret_expires_at = CASE WHEN :grace > 0 "
                "    THEN now() + make_interval(mins => :grace) END, "
                "  updated_at = now() "
                "WHERE id = :id AND kind = 'webhook' AND active "
                "RETURNING previous_secret_expires_at"
            ),
            {"id": endpoint_id, "new": secret, "grace": grace_minutes},
        )
    ).first()
    if row is None:
        found = (
            await session.execute(
                text("SELECT kind, active FROM outbound_webhooks WHERE id = :id"),
                {"id": endpoint_id},
            )
        ).first()
        if found is None:
            raise ProblemError.not_found("Endpoint")
        raise ProblemError.business_rule(
            "endpoint_secret_not_rotatable",
            "Only an active webhook endpoint has a signing secret to replace.",
            remediation="A Google Sheets destination has no signing secret; a deactivated "
            "endpoint signs nothing.",
        )
    return SecretRotation(secret=secret, previous_secret_expires_at=row[0])


async def resend_delivery(session: AsyncSession, *, delivery_id: UUID) -> None:
    """Queue one more attempt of a delivery that finally failed, under the same delivery
    id (so the receiver's dedupe on the envelope `id` still holds) and the same body.

    CAS on `status = 'failed'`: a second click, or a click racing the scheduled sweep,
    moves nothing. The body comes from the outbox message that carried it, so a delivery
    whose message has been pruned or erased cannot be sent again. Scoped through
    `outbound_webhooks` because this table has no RLS policy (`delivery_status`).
    """
    result = await session.execute(
        text(
            "UPDATE webhook_deliveries d SET status = :retrying, next_attempt_at = now(), "
            "  reason = NULL, last_at = now() "
            "WHERE d.id = :id AND d.direction = 'out' AND d.status = 'failed' "
            "  AND d.endpoint_id IN (SELECT id FROM outbound_webhooks WHERE active) "
            "  AND EXISTS (SELECT 1 FROM outbox_messages m WHERE m.id = d.outbox_message_id "
            "  AND m.payload <> '{}'::jsonb)"
        ),
        {"id": delivery_id, "retrying": RETRYING},
    )
    if rowcount_of(result) == 1:
        return
    row = (
        await session.execute(
            text(
                "SELECT d.status, w.active, EXISTS (SELECT 1 FROM outbox_messages m "
                "  WHERE m.id = d.outbox_message_id AND m.payload <> '{}'::jsonb) "
                "FROM webhook_deliveries d JOIN outbound_webhooks w ON w.id = d.endpoint_id "
                "WHERE d.id = :id AND d.direction = 'out'"
            ),
            {"id": delivery_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Delivery")
    status, active, held = row
    if status != "failed":
        raise ProblemError.conflict(
            "delivery_not_failed",
            "Only a delivery that failed can be sent again.",
            remediation="A delivery that arrived, or is still being retried, needs nothing.",
        )
    if not active:
        raise ProblemError.business_rule(
            "delivery_endpoint_inactive",
            "This delivery's destination has been deactivated.",
            remediation="Add the destination again; new events will be sent to it.",
        )
    if not held:
        raise ProblemError.business_rule(
            "delivery_body_not_held",
            "We no longer hold what was sent, so it cannot be sent again.",
            remediation="Bodies are kept for 90 days and destroyed by an erasure request.",
        )
    raise ProblemError.conflict("delivery_not_failed", "This delivery cannot be sent again.")


@dataclass(frozen=True, slots=True)
class DueRetry:
    delivery_id: UUID
    attempt: int
    payload: dict[str, Any] | None


#: Deliveries one sweep re-enqueues at most; the rest wait for the next tick, oldest first.
RETRY_SWEEP_BATCH: Final = 200

#: How long a claimed retry may stay in flight before the sweep takes it again. A claim
#: pushes `next_attempt_at` this far ahead rather than clearing it (a visibility timeout,
#: the SQS pattern): the attempt's own `record_delivery` overwrites it with the next
#: scheduled time or NULL, so only an attempt that never recorded an outcome — a job that
#: raised something other than `arq.Retry`, or hit `job_timeout` — is re-claimed. Clearing
#: it left such a row `retrying` with no next attempt, which no sweep reads and "Send
#: again" refuses (it needs `failed`). Longer than the worker's `job_timeout` (300 s) and
#: than the job's result window (`OUTBOX_RESULT_WINDOW_S`, 5 min), so a live attempt is
#: never doubled and arq accepts the re-enqueue under the same job id.
RETRY_CLAIM_LEASE: Final = timedelta(minutes=15)


async def claim_due_retries(
    session: AsyncSession, *, limit: int = RETRY_SWEEP_BATCH
) -> list[DueRetry]:
    """The `retrying` deliveries whose time has come, claimed by moving their
    `next_attempt_at` one `RETRY_CLAIM_LEASE` ahead (SKIP LOCKED, so two sweeps never take
    the same row), with the outbox payload that is their body. Platform machinery: neither
    table has a tenant policy, so this runs in an untenanted session and the caller
    enqueues in the same transaction — a failed enqueue rolls the claim back."""
    rows = (
        await session.execute(
            text(
                "UPDATE webhook_deliveries d "
                "SET next_attempt_at = now() + CAST(:lease AS interval) "
                "FROM (SELECT id FROM webhook_deliveries WHERE status = :retrying "
                "  AND next_attempt_at <= now() ORDER BY next_attempt_at "
                "  LIMIT :limit FOR UPDATE SKIP LOCKED) due "
                "WHERE d.id = due.id "
                "RETURNING d.id, d.attempts, "
                "  (SELECT m.payload FROM outbox_messages m WHERE m.id = d.outbox_message_id)"
            ),
            {"retrying": RETRYING, "limit": limit, "lease": RETRY_CLAIM_LEASE},
        )
    ).all()
    return [
        DueRetry(
            delivery_id=UUID(str(r[0])),
            attempt=int(r[1] or 0) + 1,
            # `{}` is a body a run scrubbed before `KEEP_PAYLOAD_AFTER_RUN_JOBS`: not held.
            payload=r[2] if isinstance(r[2], dict) and r[2] else None,
        )
        for r in rows
    ]


async def fail_unheld_retry(session: AsyncSession, *, delivery_id: UUID) -> None:
    """A due retry whose body is gone (the outbox message was erased or pruned) ends
    `failed`, saying so, rather than waiting for ever."""
    await session.execute(
        text(
            "UPDATE webhook_deliveries SET status = 'failed', reason = 'delivery_body_not_held', "
            "last_at = now() WHERE id = :id"
        ),
        {"id": delivery_id},
    )


async def delivery_status(session: AsyncSession, delivery_id: UUID) -> str | None:
    """The recorded status of one delivery, or None if this tenant has no such row.

    Scoped THROUGH `outbound_webhooks` rather than read by primary key, for the same
    reason the client-facing delivery screen is: `webhook_deliveries` carries no RLS
    policy (engine webhooks arrive before a tenant is resolved), so a bare
    `WHERE id = :id` would let one tenant's delivered row answer for another's — and
    for the sheets path that answer SUPPRESSES an append.
    """
    row = (
        await session.execute(
            text(
                "SELECT status FROM webhook_deliveries WHERE id = :id "
                "AND endpoint_id IN (SELECT id FROM outbound_webhooks)"
            ),
            {"id": delivery_id},
        )
    ).first()
    if row is None or row[0] is None:
        return None
    return str(row[0])


async def delivery_body_ref(session: AsyncSession, delivery_id: UUID) -> tuple[str | None, str]:
    """`(payload_ref, event_type)` for one of THIS tenant's deliveries.

    Scoped THROUGH `outbound_webhooks` for the reason `delivery_status` is: this table
    carries no RLS policy, so a bare `WHERE id = :id` would hand one tenant the object
    key of another tenant's CRM payload — and that key is all a reader needs, because
    the object behind it is the personal data. A delivery belonging to somebody else is
    404, indistinguishable from one that never existed (hard rule 1).
    """
    row = (
        await session.execute(
            text(
                "SELECT payload_ref, event_type FROM webhook_deliveries WHERE id = :id "
                "AND direction = 'out' AND endpoint_id IN (SELECT id FROM outbound_webhooks)"
            ),
            {"id": delivery_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Delivery")
    return (str(row[0]) if row[0] else None), str(row[1] or "")


def apply_mapping(data: dict[str, Any], mapping: dict[str, Any]) -> dict[str, Any]:
    """Rename our field names to the client's, if they asked us to.

    Absent mapping means our names. A mapping that names a field we did not send drops
    out silently rather than sending a null — a CRM column set to null on every sync is
    worse than a column that is simply not written.
    """
    if not mapping:
        return data
    renamed: dict[str, Any] = {}
    for ours, theirs in mapping.items():
        value = event_value(data, str(ours))
        if ours in data or value is not None:
            renamed[str(theirs)] = value
    return renamed


# WHOSE DATA A DELIVERED BODY IS — the question that decides whether we may keep it.
#
# A retained body is personal data with an erasure duty (SEC-COMP §4), and the DPDP
# worker locates a subject through `calls` and `leads`. So the rule is: we retain a body
# only when we can name a row the erasure will find. `call_id` first, because that is
# how a `call.completed` body is located (the erasure matches calls on `from_e164` /
# `to_e164`); `lead_id` otherwise, which is how a `lead.*` body is located.
#
# An event with NEITHER — `campaign.completed`, whose payload is campaign aggregates —
# is not retained at all. That is not an oversight: an object nobody can enumerate for a
# data principal is exactly the breach this store is designed not to become, and
# refusing to write it is stronger than writing it and hoping. The cost is that the one
# event carrying no person's data is also the one with no forensic body, which is the
# right way round.
BODY_SUBJECT_FIELDS: tuple[tuple[str, str], ...] = (("call", "call_id"), ("lead", "lead_id"))


def body_subject(data: dict[str, Any]) -> tuple[str, str] | None:
    """`(subject_type, subject_id)` for a delivered body, or None if we cannot name one.

    Read from OUR field names, so it must run on the payload BEFORE `apply_mapping`
    renames them to the client's — after the rename `lead_id` may be called `Lead Ref`
    and the subject would silently become unnameable for every mapped endpoint.
    """
    for subject_type, key in BODY_SUBJECT_FIELDS:
        value = data.get(key)
        if value not in (None, ""):
            return subject_type, str(value)
    return None


async def record_delivery(
    session: AsyncSession,
    *,
    delivery_id: UUID,
    endpoint_id: UUID,
    event: str,
    status: str,
    attempts: int,
    status_code: int | None,
    channel: str = "http",
    reason: str | None = None,
    payload_ref: str | None = None,
    next_attempt_at: datetime | None = None,
    outbox_message_id: UUID | None = None,
    is_test: bool = False,
) -> None:
    """Forensic log, upserted by delivery id so retries update one row (SEC-COMP §5).

    `payload_ref` is the object-storage key of the body we sent, and it is the only
    personal data this row reaches — the table itself still holds none. It used to hold
    no reference either, on the argument that the body is reconstructible from the
    domain row; it is not. The domain row is what the lead looks like NOW, after the
    mapping, the masking and any later edit, so "you sent us the wrong lead" was
    answerable with a reconstruction rather than with evidence. The object it names
    carries the retention clock and the erasure duty that come with saying so
    (`workers/storage.delivery_body_key`).

    `COALESCE` on the ref, not assignment: a retry whose body could not be stored must
    not WIPE the reference an earlier attempt succeeded in writing. Best-effort storage
    means the reference can only ever be gained by an attempt, never lost by one.

    `channel` is the transport (`http`, `sheets`). It is the only thing that differs
    between the two endpoint kinds here — ONE log, one row per delivery, one vocabulary
    of statuses (`delivered` / `failed` / `skipped`, WEBHOOKS §1.5) — so the delivery
    screen a client reads does not care which box they ticked.

    `reason` is WHY a failed delivery failed, in OUR vocabulary — an authored refusal
    code (`sheet_not_shared`, `no_credential_ref`) or an exception TYPE, never vendor
    prose and never anything off the payload. It exists because `source` cannot carry
    it: for a webhook `source` is `http_404` and says enough, but for a sheet there is
    no status code, so the column read `sheets` and the client-facing queue could only
    say "an error". A failure a client can fix is worth a column.
    """
    source = f"{channel}_{status_code}" if status_code else channel
    params = {
        "id": delivery_id,
        "src": source,
        "event": event,
        "status": status,
        "attempts": attempts,
        "endpoint": endpoint_id,
        "reason": reason,
        "ref": payload_ref,
        "next_at": next_attempt_at,
        "message": outbox_message_id,
        "test": is_test,
    }
    result = await session.execute(
        text(
            "UPDATE webhook_deliveries SET attempts = :attempts, status = :status, "
            "source = :src, reason = :reason, payload_ref = COALESCE(:ref, payload_ref), "
            "next_attempt_at = :next_at, "
            "outbox_message_id = COALESCE(:message, outbox_message_id), "
            "last_at = now() WHERE id = :id"
        ),
        params,
    )
    if rowcount_of(result) == 0:
        await session.execute(
            text(
                "INSERT INTO webhook_deliveries (id, direction, source, event_type, status, "
                "attempts, endpoint_id, reason, payload_ref, next_attempt_at, "
                "outbox_message_id, is_test, first_at, last_at, created_at) "
                "VALUES (:id, 'out', :src, :event, :status, :attempts, :endpoint, :reason, "
                ":ref, :next_at, :message, :test, now(), now(), now())"
            ),
            params,
        )


async def deliver(
    *,
    url: str,
    secret: str,
    previous_secret: str | None = None,
    event: str,
    envelope: dict[str, Any],
    client: httpx.AsyncClient | None = None,
) -> DeliveryResult:
    """One signed POST. Raises nothing — the caller decides what a failure means.

    2xx is success. Everything else (including 3xx: a redirect to an unknown host is
    not a delivery we should follow with a signed body) is a failure the outbox retries.

    `follow_redirects=False` is set on the REQUEST, not only on the client we build:
    a 307 re-sends the body and our signature headers to whatever host the `Location`
    names, and the promise in docs/WEBHOOKS.md §1.5 must not depend on how a caller
    happened to construct the client it passed in.

    **The destination is re-vetted HERE, on every attempt.** `egress_guard` also runs at
    registration, and that check alone is worth little: the endpoint row can be months
    old and the tenant owns the DNS for the name in it, so a record that answered
    publicly when it was registered can answer `127.0.0.1` now (DNS rebinding — the
    time-of-check/time-of-use half that the module docstring argues). This is the last
    line before a lead's name and number go on a socket, so it is where the answer has
    to be current. It runs even when the CALLER supplied the client, because a guard
    with a caller-shaped hole in it is not a guard.

    A refusal is a `DeliveryResult`, never an exception: the worker's contract is that
    this function raises nothing, and the refusal has to land on the client's own
    delivery screen with a reason they can act on. `transient=False` — a destination
    that resolves inside a private network resolves there again in thirty seconds, and
    the retry ladder would only delay the alert.
    """
    try:
        vetted = await assert_public_http_url(url)
    except EgressRefusedError as exc:
        # `exc.code` is one of OUR authored refusal codes (`record_delivery`'s rule for
        # `reason`), never vendor prose and never anything off the payload.
        return DeliveryResult(delivered=False, status_code=None, error=exc.code, transient=False)

    body = json.dumps(envelope, separators=(",", ":"), default=str)
    timestamp = str(int(datetime.now(UTC).timestamp()))
    headers = {
        "Content-Type": "application/json",
        SIGNATURE_HEADER: sign_payload(
            secret, timestamp=timestamp, body=body, previous_secret=previous_secret
        ),
        TIMESTAMP_HEADER: timestamp,
        EVENT_HEADER: event,
        DELIVERY_HEADER: str(envelope["id"]),
        "User-Agent": "Whyb-Webhooks/1",
    }
    for name in (SIGNATURE_HEADER, TIMESTAMP_HEADER, EVENT_HEADER, DELIVERY_HEADER):
        headers[LEGACY_HEADER_PREFIX + name.removeprefix("X-Whyb-")] = headers[name]
    owns_client = client is None
    http = client or egress_client(timeout=DELIVERY_TIMEOUT_S, follow_redirects=False)
    # `vetted.url`, not `url`: the guard parsed and judged the trimmed string, and
    # posting to the untrimmed one would send somewhere it never looked at.
    #
    # `timeout=` ON THE REQUEST, for the same reason `follow_redirects` is: a
    # caller-supplied client carries its own budget, and a delivery's deadline must not
    # depend on how that client happened to be built.
    request = http.build_request(
        "POST", vetted.url, content=body, headers=headers, timeout=DELIVERY_TIMEOUT_S
    )
    try:
        # A WALL-CLOCK DEADLINE OVER THE WHOLE EXCHANGE, because httpx has none.
        # `httpx.Timeout(10.0)` is four separate ten-second budgets and the READ one is
        # the maximum wait for A CHUNK, not for the response — it restarts on every byte
        # that arrives. Measured against a loopback socket: a receiver that answered 200,
        # declared a hundred-megabyte body and then wrote one byte every three seconds
        # held this function for over 45 seconds under a budget the constant above calls
        # ten, and the only thing that would ever have stopped it is arq's 300-second
        # `job_timeout` — which cancels the JOB, so `record_delivery` never runs and the
        # attempt is missing from the client's own delivery screen rather than failed on
        # it. `DELIVERY_TIMEOUT_S`'s comment already promised "slow is normal, hanging is
        # not"; this is the line that makes that true. `tests/
        # outbound_delivery_deadline_test.py` holds the trickling receiver and the
        # refused one side by side, because the refused case answers instantly and
        # passes for both.
        async with asyncio.timeout(DELIVERY_TIMEOUT_S):
            # `stream=True`: the ONLY thing read off this response is its status code, and
            # `.post()` downloads the entire body before returning one. A receiver
            # answering 200 with ten megabytes put ten megabytes into the worker's heap
            # for nothing, and one that DECLARED a large body and went quiet turned a
            # delivered lead into a recorded failure. Closing without reading also means a
            # hostile receiver cannot choose how much memory this worker spends.
            response = await http.send(request, stream=True, follow_redirects=False)
            try:
                status = response.status_code
            finally:
                await response.aclose()
        ok = 200 <= status < 300
        return DeliveryResult(
            delivered=ok,
            status_code=status,
            error=None if ok else f"HTTP {status}",
            sent_body=body,
        )
    except (httpx.HTTPError, TimeoutError) as exc:
        # The URL and the error TYPE are safe to log; the body never is.
        #
        # `sent_body` is reported on the FAILURE path too. "You sent us the wrong lead"
        # and "your POST never arrived" are asked about the same delivery, and a record
        # that only exists when the receiver said 200 is missing on exactly the
        # deliveries anybody investigates. The bytes were composed and handed to the
        # socket either way.
        return DeliveryResult(
            delivered=False, status_code=None, error=type(exc).__name__, sent_body=body
        )
    finally:
        if owns_client:
            await http.aclose()


def lead_payload(row: dict[str, Any], *, include_raw_phone: bool) -> dict[str, Any]:
    """What an event carries once the endpoint's own choice is applied.

    `include_raw_phone` is a per-endpoint opt-in, not a default: hard rule 6 is about
    logs, but the same reasoning applies to anything leaving our boundary. A client who
    needs the number in their CRM says so once, in the config row, and that choice is
    auditable. Everyone else gets `[redacted]`.

    NOT WIDENED BY D-436, and the difference is the reader rather than the data. The
    dashboard now shows this number in full because a session, a role and RLS stand
    between it and anybody; a webhook body lands in a third-party system whose access
    control is not ours to reason about, so the client says once, explicitly, that they
    want it there. Same judgement as `workers/notifications._compose` makes about the
    alert email.

    An event with no `phone` at all (every `call.*` event) comes back unchanged — a
    masking pass must not ADD a field the published payload schema never declared.
    """
    payload = dict(row)
    if "phone" in payload and not include_raw_phone:
        masked = redact_mapping({"phone": payload["phone"]})
        payload["phone"] = masked.get("phone")
    return payload


# --- call.completed recording + transcript opt-ins (docs/WEBHOOKS.md §1.2) ------
#
# The base `call.completed` body is summary-and-outcome only — "the summary — never the
# transcript — is what leaves on a webhook". These three per-endpoint opt-ins widen that,
# each one recorded in the config row and applied HERE at fan-out, the one place that
# still knows which endpoint a body is for. All default off:
#
#   * `include_recording_url`  → a signed, SHORT-TTL link to OUR copy of the recording
#     (never the audio bytes; expires on `storage.PRESIGN_TTL_S`). Omitted, not nulled,
#     when the call has no recording — a copy that aged out, was erased, or was never
#     made — for the reason `apply_mapping` never invents a null.
#   * `include_transcript`     → the REDACTED transcript (`transcript_turns.text_redacted`),
#     the same text a `calls:read` holder sees.
#   * `include_raw_transcript` → the UNREDACTED transcript. Gated at the registration
#     route with the same role control as a raw read (`calls:read_raw`) AND audited on
#     every delivery here (hard rule 5), because this is the most sensitive artefact we
#     hold leaving to a system whose access control is not ours.


async def _transcript_turns(
    session: AsyncSession, call_id: UUID, *, raw: bool
) -> list[dict[str, Any]]:
    """One call's transcript as an ordered list of turns, redacted or raw.

    Mirrors `crm.service.get_call`'s read exactly (same `COALESCE({column}, '')`, same
    `ORDER BY idx`) so the webhook and the dashboard cannot disagree about what a turn
    says. `text` is the raw column, `text_redacted` the masked one — the single switch
    hard rule 5 is built around.

    Each line is timed as the call page times it (`crm.turn_times`): a caller line the
    platform timed only by when it was written down has no start (`start_ms` null), and
    `play_from_ms` is where its recording should be played from.
    """
    column = "text" if raw else "text_redacted"
    rows = (
        await session.execute(
            text(
                f"SELECT idx, speaker, COALESCE({column}, ''), lang, start_ms, "
                "start_approximate FROM transcript_turns WHERE call_id = :cid ORDER BY idx"
            ),
            {"cid": call_id},
        )
    ).all()
    timeline = (
        await session.execute(
            text("SELECT engine_timeline FROM calls WHERE id = :cid"), {"cid": call_id}
        )
    ).scalar()
    times = line_times(
        [TimedLine(r[0], r[1], r[4], approximate=bool(r[5])) for r in rows],
        stored_timeline(timeline),
    )
    return [
        {
            "speaker": r[1],
            "text": r[2],
            "lang": r[3],
            "start_ms": times[r[0]].start_ms,
            "play_from_ms": times[r[0]].play_from_ms,
            "start_approximate": bool(r[5]),
        }
        for r in rows
    ]


async def _recording_url(session: AsyncSession, call_id: UUID) -> str | None:
    """A presigned, short-TTL read URL for OUR copy of the recording, or None.

    `calls.recording_url` holds OUR object key (the pipeline overwrites the vendor's link
    with it), so this presigns the key — it never hands out the audio and never the key
    itself. None when the call has no recording key at all (never recorded, erased, or
    aged out) OR when the presigner could not sign right now; both are "no link this
    time", and a webhook body that simply omits the field is the honest report of either.

    `presigned_url` and `PRESIGN_TTL_S` are imported lazily for the reason
    `crm.routes.get_recording` gives: boto3 lives in the workers package and pulling it
    into every `apps.api` import would slow cold starts for a leg most callers never take.
    """
    row = (
        await session.execute(
            text("SELECT recording_url FROM calls WHERE id = :cid"),
            {"cid": call_id},
        )
    ).first()
    if row is None or not row[0]:
        return None
    from apps.workers.storage import PRESIGN_TTL_S, presigned_url

    return presigned_url(str(row[0]), ttl_s=PRESIGN_TTL_S)


async def call_completed_payload(
    session: AsyncSession,
    *,
    base: dict[str, Any],
    tenant_id: UUID,
    endpoint_id: UUID,
    include_transcript: bool,
    include_raw_transcript: bool,
) -> dict[str, Any]:
    """`base` widened by the transcript opt-ins of this endpoint. Never mutates `base`.

    The fields are ADDED, never blanked: an endpoint that did not opt in gets exactly the
    payload it always got, and one that did gets the extra keys only when there is
    something to put in them. The recording link is not added here — see
    `with_delivery_time_fields`.

    `include_raw_transcript` writes an `audit_log` row with `actor_type='system'` — there
    is no user principal on the post-call pipeline, and the config-time opt-in already
    passed the `calls:read_raw` gate at registration, so the per-delivery record is what
    hard rule 5's audit half asks for: unredacted PII left our boundary for THIS call to
    THIS endpoint, on the record. Written in the caller's transaction (the pipeline's own
    `tenant_session`), so the audit row and the outbox row that carries the raw text
    commit together or not at all.
    """
    call_id_value = base.get("call_id")
    if not call_id_value:
        # Every real `call.completed` carries a `call_id` (pipeline step 8); a body that
        # somehow lacks one has nothing to fetch a transcript FOR, so it is returned
        # unwidened rather than raising on a defensive arm.
        return base
    call_id = UUID(str(call_id_value))

    payload = dict(base)
    if include_transcript:
        payload["transcript"] = await _transcript_turns(session, call_id, raw=False)
    if include_raw_transcript:
        payload["raw_transcript"] = await _transcript_turns(session, call_id, raw=True)
        await write_audit(
            session,
            action=RAW_TRANSCRIPT_INCLUDED_ACTION,
            actor=None,
            actor_type="system",
            tenant_id=tenant_id,
            object_type="call",
            object_id=str(call_id),
            # WHERE the raw transcript went is the fact this row exists to record. The
            # endpoint's URL is deliberately NOT here — it is tenant free text that can
            # carry a credential (hard rule 6, same call `create_endpoint`'s audit makes);
            # the endpoint id names the destination and joins to the row that holds the URL.
            summary={"endpoint_id": str(endpoint_id)},
        )
    return payload


# --- google sheets -------------------------------------------------------------
# The config row is the SAME row a webhook uses (DATA-MODEL §6): `url` names the
# spreadsheet, `secret_ref` is the secrets-manager reference to the service account,
# `mapping` carries the sheet-shaped extras. Nothing here needs a migration.
#
#     {"worksheet": "Leads",
#      "columns":  ["lead_id", "name", "phone", "status"],   <- ORDER LIVES IN A LIST
#      "headers":  {"lead_id": "Lead Ref"},
#      "include_raw_phone": false}

# Google's own id shape: url-safe base64-ish, 44 chars in practice. The floor of 20
# exists so a stray word in the url column cannot be mistaken for a document id.
_SHEET_URL_RE = re.compile(r"/spreadsheets/d/([A-Za-z0-9_-]{20,})")
_SHEET_ID_RE = re.compile(r"^[A-Za-z0-9_-]{20,}$")

DEFAULT_WORKSHEET = "Leads"

# Appended to every row and named in every header. It is the same id as the envelope's
# `id` and the forensic row's, which is what makes a sheet reconcilable against the
# delivery log by a human — and what a future adapter can read back to close the crash
# window described in `apps/workers/sheets_sync.py`.
SHEET_DELIVERY_HEADER = "WHYB Voice Delivery ID"

# Column ORDER per event, for endpoints that did not choose their own. Only the events
# whose payload shape is published (WEBHOOKS §1.2) appear here: an event with no entry
# and no configured `columns` is REFUSED rather than guessed, because inferring the
# order from one row's keys silently shifts every value the first time a field is
# absent — and a spreadsheet has no per-row schema to catch it.
DEFAULT_SHEET_COLUMNS: dict[str, tuple[str, ...]] = {
    "lead.created": ("lead_id", "name", "phone", "source", "status"),
    "lead.updated": ("lead_id", "name", "phone", "source", "status"),
    # `call.completed` keeps the layout it shipped with: a sheet's header row is written
    # only while it is empty, and the delivery id must stay the last column the retry
    # probe reads, so new default columns would land under old headings on every sheet
    # already connected. Its business outcome reaches a sheet through a `columns`
    # mapping; `call.updated` is new, so its default carries the full set.
    CALL_COMPLETED_EVENT: CALL_EVENT_COLUMNS[:7],
    CALL_UPDATED_EVENT: CALL_EVENT_COLUMNS,
    # AGGREGATES AND THE CAMPAIGN'S NAME — the one layout here with no person in it.
    # `name` is the CAMPAIGN's, and it sits second for the reason `lead.*` puts the
    # lead's name second: the id identifies the row, the name is what a human scanning
    # the sheet reads. Produced by `apps.workers.campaign_dispatch.emit_campaign_completed`,
    # which is the only writer of these keys.
    "campaign.completed": (
        "campaign_id",
        "name",
        "contacts_total",
        "contacts_reached",
        "completed_at",
    ),
    # D-1049. The phone column carries the endpoint's own masking choice.
    "call.not_connected": (
        "call_id",
        "lead_id",
        "phone",
        "reason",
        "rule",
        "opens_at",
        "campaign_id",
        "occurred_at",
    ),
    "call.inbound_missed": (
        "call_id",
        "lead_id",
        "phone",
        "inbound_line_id",
        "status",
        "call_back",
        "occurred_at",
    ),
    "campaign.status_changed": ("campaign_id", "name", "status", "change", "reason", "changed_at"),
    "lead.consent_changed": (
        "lead_id",
        "phone",
        "purpose",
        "status",
        "source",
        "call_id",
        "expires_at",
        "recorded_at",
    ),
    "dnc.added": ("phone", "lead_id", "source", "added_at"),
}

# Characters that make a spreadsheet treat a cell as an expression. `=` and `@` are
# Sheets formulas; `+` and `-` are Excel's, which matters the moment the client exports
# to CSV. A lead's name is written by a caller or a web form, so this is untrusted text
# landing in a document a human opens.


def parse_spreadsheet_ref(url: str | None) -> str | None:
    """The spreadsheet id from what the client configured, or None if it is not one.

    Accepts the url they copy out of the browser and a bare id. Refuses everything else:
    appending a client's leads into a document we guessed the identity of is worse than
    not delivering, and the refusal is visible on their delivery screen.
    """
    if not url:
        return None
    candidate = url.strip()
    match = _SHEET_URL_RE.search(candidate)
    if match:
        return match.group(1)
    return candidate if _SHEET_ID_RE.match(candidate) else None


def sheet_worksheet(mapping: dict[str, Any]) -> str:
    """The tab to append to. One default, so an endpoint configured with no worksheet
    lands somewhere predictable rather than wherever the API considers first."""
    worksheet = mapping.get("worksheet")
    if isinstance(worksheet, str) and worksheet.strip():
        return worksheet.strip()
    return DEFAULT_WORKSHEET


def sheet_columns(event: str, mapping: dict[str, Any]) -> tuple[str, ...]:
    """OUR field names, in the order they become columns.

    Read from a JSON **array**, never from object keys: `mapping` is JSONB and Postgres
    stores object keys sorted by length then bytes, so a column order expressed as keys
    comes back scrambled and every row would land under different headings than the
    last. An empty result means "we do not know the order" and the caller must refuse.
    """
    configured = mapping.get("columns")
    if isinstance(configured, list):
        names = tuple(name for name in configured if isinstance(name, str) and name)
        if names:
            return names
    return DEFAULT_SHEET_COLUMNS.get(event, ())


def sheet_header(columns: Sequence[str], mapping: dict[str, Any]) -> list[str]:
    """The header row: the client's own column names where they gave us one.

    Order comes from `columns` (a list); `headers` only renames, so a jsonb object is
    the right shape for it and its key order is irrelevant.

    DISARMED, like every other cell. Both halves of a heading are free strings off the
    endpoint's `mapping` JSONB — `headers` renames, and `columns` supplies the name when
    it does not (`sheet_columns` filters for "a non-empty string", not for a field we
    recognise). Those are operator-configured today rather than client-typed (WEBHOOKS
    §1.2: "ask us to set this up"), which is a smaller blast radius than the data rows
    and not a zero one, and a JSONB column reached by a human editor is precisely the
    one that becomes a self-serve form without anyone re-reading this function.
    `valueInputOption=RAW` on the header write
    (`workers/google_sheets._ensure_header`) already stops Sheets PARSING it, exactly as
    it does for the data rows; `_disarm` is the same belt-and-braces those rows get, and
    it is what survives the client exporting their sheet to CSV and double-clicking it.
    The CSV export states this rule as shared doctrine — "EVERY CELL GOES THROUGH THE
    GUARD, HEADER INCLUDED — the Sheets writer's rule" — and cited this function for it
    while this function was the one exception to it.
    """
    raw = mapping.get("headers")
    headers = raw if isinstance(raw, dict) else {}
    # `SHEET_DELIVERY_HEADER` is ours and cannot lead a formula, but it goes through the
    # same call rather than being appended raw: a renderer applied to "the interesting
    # cells" is how `crm.service.export_leads_csv` left `name` unguarded for a release.
    return [_cell(headers.get(name, name)) for name in columns] + [_cell(SHEET_DELIVERY_HEADER)]


def sheet_row(data: dict[str, Any], columns: Sequence[str], delivery_id: UUID | str) -> list[str]:
    """One row of cells, in column order, ending with the delivery id.

    A field the event did not carry is an EMPTY cell, never `None` — the same reasoning
    as `apply_mapping` not inventing nulls, except that here a missing value would print
    the word "None" into a document a client shows their staff.
    """
    return [_cell(event_value(data, name)) for name in columns] + [str(delivery_id)]


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):  # bool before int — it is a subclass
        return "true" if value else "false"
    if isinstance(value, str):
        rendered = value
    elif isinstance(value, int | float | Decimal):
        rendered = str(value)
    else:
        rendered = json.dumps(value, separators=(",", ":"), default=str)
    return _disarm(rendered)


def _disarm(rendered: str) -> str:
    """Neutralise spreadsheet formula injection for the SHEETS consumer.

    The leader set is shared with the CSV export (`core.spreadsheet_safety`) so a newly
    discovered dangerous character is added in one place; the RENDERING is not shared,
    because Sheets' apostrophe marker is invisible there and visible in a CSV. That
    module carries the argument and the OWASP sources.
    """
    return disarm_for_sheets(rendered)


__all__ = [
    "ALL_EVENTS",
    "BODY_SUBJECT_FIELDS",
    "CALL_COMPLETED_EVENT",
    "CALL_EVENT_COLUMNS",
    "CALL_UPDATED_EVENT",
    "DEFAULT_SHEET_COLUMNS",
    "DEFAULT_WORKSHEET",
    "DELIVERABLE_KINDS",
    "DELIVERY_HEADER",
    "ENDPOINT_OPT_IN_VERB",
    "EVENT_HEADER",
    "EVENT_TYPES",
    "FIELDS_KEY",
    "INBOUND_REFUSAL_ALERTS",
    "LEGACY_HEADER_PREFIX",
    "MAX_ATTEMPTS",
    "ONCE_PER_CALL_EVENTS",
    "RAW_TRANSCRIPT_INCLUDED_ACTION",
    "RECORDING_LINK_EVENTS",
    "RECORDING_READY_EVENT",
    "SHEET_DELIVERY_HEADER",
    "SHEET_KIND",
    "SIGNATURE_HEADER",
    "TIMESTAMP_HEADER",
    "WEBHOOK_KIND",
    "WEBHOOK_ONLY_EVENTS",
    "DeliveryResult",
    "apply_mapping",
    "body_subject",
    "build_envelope",
    "call_completed_payload",
    "deactivate_endpoint",
    "deliver",
    "delivery_body_ref",
    "delivery_status",
    "enqueue_event",
    "enqueue_events",
    "expand_events",
    "lead_payload",
    "load_endpoint",
    "opens_call_content",
    "parse_spreadsheet_ref",
    "record_delivery",
    "recording_ready_dedupe_key",
    "recording_ready_skip_reason",
    "secret_fingerprint",
    "sheet_columns",
    "sheet_header",
    "sheet_row",
    "sheet_worksheet",
    "sign_payload",
    "subscribed_endpoint_sql",
    "verify_signature",
    "with_delivery_time_fields",
]
