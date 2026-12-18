"""Integration endpoints — the client's own outbound config (D-23, SURFACES §2b).

`org:manage` on the writes: pointing our events at a URL or a spreadsheet is an
account-level decision, not a lead-handling one, and staff explicitly do not get org
settings (SEC-COMP §5). The reads take `org:read`, because D-22 refuses every mutating
permission to read-only impersonation and a support person must be able to see the
screen the client is looking at.

The signing secret is returned EXACTLY ONCE, at creation. After that the API answers
with a fingerprint and never the value — a config screen that re-displays a shared
secret turns every screenshot and every support session into a key disclosure.

**Creating an endpoint is an egress decision, and it is treated as one.** A webhook URL
is vetted by `egress_guard.assert_public_http_url` before the row exists — and again in
`service.deliver`, because the tenant owns that name's DNS — and BOTH create routes
write an `audit_log` row naming who did it. Registration is the act that starts a
client's lead PII leaving their tenant; it used to be the one mutating route here with
no record of it, while the DELETE that stops the flow had one.

**Both D-23 kinds are configurable here, and one of them is gated.** See
`create_sheets_endpoint` for the argument; the short version is that a checkbox for a
transport that cannot deliver is the defect the sheets work exists to remove, so the
route refuses rather than offering it where Google Sheets delivery does not exist.
The gate is also PUBLISHED, on `EndpointOptionsOut.sheets_delivery_available`, so a
console does not have to discover the refusal by attempting the create — but publishing
it changes nothing about who decides: the route still refuses on its own.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Annotated, Any, Final, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import AfterValidator, Field, HttpUrl
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.actions import credentials as creds
from apps.api.compliance.audit import write_audit
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import db
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import permission_meta
from apps.api.core.schemas import Strict
from apps.api.core.stepup import ClientActionCode, client_confirmation
from apps.api.crm.attention import delivery_why
from apps.api.db.base import uuid7
from apps.api.integrations import breaker, service
from apps.api.integrations import events as integration_events
from apps.api.integrations import leadsquared as lsq
from apps.api.integrations.service import (
    ENDPOINT_OPT_IN_VERB,
    EVENT_TYPES,
    opens_call_content,
)

# The API asking the delivery path whether it can deliver. Imported rather than
# re-derived from settings so there is ONE answer: a config surface that decided for
# itself would eventually disagree with the worker, and the disagreement reads as
# "the screen says configured and the spreadsheet stays empty".
from apps.workers.sheets_sync import sheets_delivery_available

router = APIRouter(prefix="/v1/integrations", tags=["integrations"])

Session = Annotated[AsyncSession, Depends(db)]
#: Where a client's lead data is sent is the client's own decision, so endpoint writes are
#: declared on the CLIENT realm: a view-as session meets `impersonation_not_available_here`
#: before anything is read (D-730), as a top-up does.
EndpointOwner = Annotated[Principal, Depends(requires("org:manage", realm="client"))]
ConfirmAction = Annotated[str | None, Header(alias="X-Confirm-Action")]

EventName = Literal[
    "lead.created",
    "lead.updated",
    "call.completed",
    "call.updated",
    "call.recording_ready",
    "campaign.completed",
    "call.not_connected",
    "call.inbound_missed",
    "campaign.status_changed",
    "lead.consent_changed",
    "dnc.added",
]
#: A webhook subscription: named events, or `*` for every event there is now (D-1049).
EventChoice = EventName | Literal["*"]
#: `webhook_deliveries.status` for an outbound delivery (WEBHOOKS §1.5).
DeliveryStatus = Literal["delivered", "retrying", "failed", "skipped", "held"]

# The two audit actions this module writes. NAMED rather than typed twice: the disable
# action was a bare literal here and a second bare literal in the test that asserts it,
# which is one string away from a ledger that records an action nothing searches for.
ENDPOINT_CREATED = "integration_endpoint.created"
ENDPOINT_DISABLED = "integration_endpoint.disabled"
ENDPOINT_UPDATED = "integration_endpoint.updated"
ENDPOINT_SECRET_ROTATED = "integration_endpoint.secret_rotated"
DELIVERY_RESENT = "webhook_delivery.resent"


def assert_may_opt_into_raw_transcript(payload: CreateEndpointIn, principal: Principal) -> None:
    """The create body's raw-transcript opt-in, judged by
    `service.assert_raw_transcript_opt_in` — one rule for the create, the edit and Pip."""
    service.assert_raw_transcript_opt_in(
        include_transcript=payload.include_transcript,
        include_raw_transcript=payload.include_raw_transcript,
        role=principal.role,
    )


def assert_recording_ready_has_its_opt_in(payload: CreateEndpointIn) -> None:
    """The create body's `call.recording_ready` opt-in, judged by
    `service.assert_recording_ready_opt_in`."""
    service.assert_recording_ready_opt_in(
        events=list(payload.events), include_recording_url=payload.include_recording_url
    )


class EndpointOptionsOut(Strict):
    """What an endpoint may subscribe to, and what this deployment can deliver on.

    A DECLARED model rather than the `dict[str, list[str]]` this route used to return.
    An undeclared response is one `openapi-typescript` can only describe as an index
    signature, so `events` was not a NAMED field and the console's single read of it was
    the one read `tsc` could not check — the same defect, and the same fix, as
    `SubjectExportOut` replacing a free-form dict, and the reason `MetaSetupOut` one
    module over says "declared rather than a bare dict". It also puts the response back
    inside `scripts/check_redaction_exposure.py`'s walk, which inspects response MODELS:
    a route with no model is a route that guardrail cannot inspect at all.

    `events` stays `list[str]` rather than `list[EventName]`, and that is deliberate.
    `EventName` is what THIS BUILD can put in a request body; `EVENT_TYPES` is what the
    RUNNING deployment offers. A console generated from an older snapshot has to be able
    to see a name outside its own union in order to SAY SO, rather than render a checkbox
    whose only possible outcome is a 422 — narrowing this to the literal would make that
    gap unrepresentable, and would turn a deployment that adds an event into a 500 out of
    response validation.
    """

    events: list[str]
    # Whether THIS DEPLOYMENT can append to a Google Sheet at all — the same selector
    # `create_sheets_endpoint` asks, so this response cannot offer a transport that route
    # refuses. It rides here rather than on an endpoint of its own for the reason
    # `KycRecordOut.number_purchase_available` does: it is half of "which of these forms
    # can I use", the event list is the other half, and a screen holding one without the
    # other would render a form built from something it does not have.
    #
    # A HINT FOR RENDERING, never the check. The route still refuses on its own, because
    # nothing obliges a client to have read this first — and because this value is a
    # deployment constant a console may legitimately have cached for half an hour while
    # an operator turned Sheets off.
    #
    # NOT a statement about any particular endpoint: whether a row has a Google
    # credential attached is `EndpointOut.secret_fingerprint`, checked per row by
    # `append_event`. False on every deployment today (no `GOOGLE_SHEETS_PROVIDER`),
    # which is a FOUNDER/OPS decision rather than a fault.
    sheets_delivery_available: bool


class CreateEndpointIn(Strict):
    # HttpUrl rejects a bare hostname and anything that is not http(s) — we sign and
    # POST to whatever lands here, so "looks like a URL" is not good enough.
    #
    # AND IT IS NOWHERE NEAR ENOUGH ON ITS OWN. `http://169.254.169.254/latest/meta-data/`
    # is a perfectly good `HttpUrl`, and this value ends up in `service.deliver`, which
    # POSTs a signed body carrying a lead's name and phone number to it. The address the
    # name RESOLVES to is the check that matters, and it is made by
    # `egress_guard.assert_public_http_url` in the handler — not in this model — because
    # it needs a DNS lookup and because the same call has to be repeated at delivery
    # time, where there is no request body to validate.
    url: HttpUrl
    #: `["*"]` is every event there is now; add `auto_subscribe_new_events` for later ones.
    events: list[EventChoice] = Field(min_length=1)
    auto_subscribe_new_events: bool = False
    # `call.completed` opt-ins (docs/WEBHOOKS.md §1.2). All default OFF, so a request that
    # names none behaves exactly as before. Independent booleans rather than one enum
    # because a client can want the redacted transcript without the recording, or either
    # without the raw text — and because `include_raw_transcript` is gated harder than the
    # other two (`calls:read_raw` + audit) and an enum would hide that step behind a value.
    include_recording_url: bool = False
    include_transcript: bool = False
    # The SECOND opt-in: the unredacted transcript. Requires `include_transcript` as well
    # (validated in the handler) so "raw" is always a deliberate widening of a transcript
    # the client already asked for, never a lone switch — and the handler additionally
    # refuses it to a caller who does not hold `calls:read_raw`.
    include_raw_transcript: bool = False


class CreateEndpointOut(Strict):
    id: UUID
    url: str
    events: list[str]
    # Echoed so the client (and the console form) can confirm what this endpoint will
    # receive. Not secrets — just the three opt-ins as stored.
    include_recording_url: bool
    include_transcript: bool
    include_raw_transcript: bool
    auto_subscribe_new_events: bool = False
    # Shown once, never again.
    secret: str


class CreateSheetEndpointIn(Strict):
    # NOT `HttpUrl`: a bare document id is a legitimate answer here, and "looks like a
    # URL" is not the check that matters — `service.parse_spreadsheet_ref` is, and it
    # is the same parser the delivery worker runs against the stored value.
    spreadsheet: str = Field(min_length=1, max_length=512)
    #: The account's own Google Sheets connection (D-703) that writes the rows. Checked to
    #: belong to this account and to be a Google Sheets connection before it is stored.
    credential_id: UUID
    events: list[EventName] = Field(min_length=1)
    worksheet: str | None = Field(default=None, min_length=1, max_length=100)


class SheetEndpointOut(Strict):
    id: UUID
    kind: str
    # The document id we resolved, echoed so the client can confirm we read the right
    # sheet out of whatever they pasted.
    spreadsheet_id: str
    worksheet: str
    events: list[str]
    active: bool
    # Whether a Google Sheets connection is attached — never its id's secret.
    credential_attached: bool


class EndpointOut(Strict):
    id: UUID
    # D-23's `outbound_webhooks.kind`: `webhook` or `google_sheets`. This list used to
    # filter to webhooks, which meant a provisioned sheets endpoint fanned out, failed
    # and alerted while the screen the client opens to understand their integrations
    # showed nothing at all — they could not see the thing producing the failures, let
    # alone deactivate it.
    kind: str
    url: str | None
    events: list[str]
    active: bool
    # For a webhook: which signing secret this is. For a sheet: `secret_ref` holds a
    # secrets-manager REFERENCE rather than a signing secret, so the fingerprint
    # answers exactly one question — is a credential attached yet — and the reference
    # itself never leaves the database.
    secret_fingerprint: str | None
    # The `call.completed` opt-ins as stored, so the console can show what each endpoint
    # is set to receive and pre-fill the form. False on every endpoint created before the
    # opt-ins existed (the column default), and on every sheets endpoint.
    include_recording_url: bool
    include_transcript: bool
    include_raw_transcript: bool
    # Whether this destination is sent callers' full phone numbers rather than
    # "[redacted]" (docs/WEBHOOKS.md §1.2). Switched on with our team; the owner can switch
    # it off with the edit.
    include_raw_phone: bool
    created_at: datetime
    # Until when the secret a rotation replaced still signs alongside the current one;
    # None outside a rotation window (and on every sheets endpoint).
    previous_secret_expires_at: datetime | None = None
    # Also sent the event types we add later (registered with `*`, D-1049).
    auto_subscribe_new_events: bool = False
    # Paused by the breaker after three days of failures; deliveries are held until Resume.
    paused_at: datetime | None = None
    # When the failing streak began; Resume also re-sends what failed since then.
    failing_since: datetime | None = None
    # Created by an API key through `/api/v1` rather than by a person.
    managed_by_api_key: bool = False


class DeliveryOut(Strict):
    id: UUID
    event_type: str | None
    status: str | None
    attempts: int
    first_at: datetime
    last_at: datetime
    # Whether a copy of what we sent is still retained for this delivery. A BOOLEAN, not
    # the key: the object-storage key names the subject's row id, and a client-facing
    # list is not the place for it. False is a real answer with several honest causes —
    # the body aged out on the tenant's own retention policy, an erasure destroyed it,
    # object storage was down when the delivery ran, or the event carries no subject we
    # could file it under (`service.body_subject`). The screen offers the link only when
    # this is true, so nobody clicks through to a refusal.
    payload_stored: bool
    # When a `retrying` delivery is tried next: the webhook retry schedule, or for a sheet or
    # LeadSquared the sweep's backstop behind arq's own retry. None otherwise.
    next_attempt_at: datetime | None = None
    # Whether "Send again" can work: a `failed` delivery to an active endpoint whose body
    # the outbox still holds (`service.resend_delivery` refuses the rest, each with a reason).
    resendable: bool = False
    # A test delivery (`POST …/endpoints/{id}/test`): made-up data, tried once.
    is_test: bool = False
    # Which destination it was for, so a screen can group or filter by it.
    endpoint_id: UUID | None = None
    # Why a failed, skipped or held delivery did not arrive, in a sentence the owner can act
    # on. None for one that arrived or is still being tried.
    why: str | None = None


class DeliveryResendOut(Strict):
    """A resend accepted: the delivery is queued again and the retry sweep sends it."""

    id: UUID
    status: Literal["retrying"]


class DeliveryPayloadOut(Strict):
    """What we actually sent, byte for byte — the raw-PII surface of this module.

    Same class of data as a raw transcript and gated the same way (hard rule 5):
    `calls:read_raw` AND an `audit_log` row, never one of the two. `body` is the exact
    string that went on the wire, so it carries the lead's name and their number in
    whatever form the endpoint's own `include_raw_phone` choice produced — which is the
    entire point, since "you sent us the wrong lead" cannot be answered with a redaction.
    """

    delivery_id: UUID
    event_type: str | None
    # The client's own field names when they configured a mapping, because that is what
    # we sent them.
    body: str
    # Declared by the stored object, never inferred by comparing `len(body)` to today's
    # cap: a reader has to be able to tell "this is all of it" from "this is the first
    # 64 KiB of it", including for objects written when the cap was different.
    truncated: bool
    original_bytes: int
    stored_at: str | None


@router.get(
    "/events",
    response_model=EndpointOptionsOut,
    openapi_extra=permission_meta("org:read"),
    summary="What an endpoint may subscribe to, and which transports this account can use",
    description=(
        "The events an endpoint may subscribe to, and whether this account can deliver "
        "to a Google Sheet. `sheets_delivery_available: false` means "
        "`POST /v1/integrations/endpoints/sheets` will be refused with "
        "`sheets_delivery_unavailable`, so a form for it should not be offered — but the "
        "refusal remains the authority, and this field is only how you learn about it "
        "without attempting the create."
    ),
)
async def endpoint_options(_: Principal = Depends(requires("org:read"))) -> EndpointOptionsOut:
    """Both facts the two create forms need, in ONE read.

    Two reads would let a screen hold the events without the capability (or the reverse)
    and render half a decision; one read cannot. The path stays `/events` because
    renaming it churns every generated client for no contract gain — what moved is the
    response, not the resource.
    """
    return EndpointOptionsOut(
        events=list(EVENT_TYPES),
        # Asked per request rather than captured at import: enabling Sheets is a config
        # change, and an operator who makes one must not need an API restart before the
        # form appears.
        sheets_delivery_available=sheets_delivery_available(),
    )


@router.get(
    "/endpoints",
    response_model=list[EndpointOut],
    openapi_extra=permission_meta("org:read"),
)
async def list_endpoints(
    session: Session,
    # A READ permission on a read. `org:manage` is in MUTATING_PERMISSIONS, which
    # D-22 refuses while impersonating — so gating this view on it made a client's
    # own integration config invisible to the support person looking at their
    # screen, for no security gain: nothing here is written, and secrets are shown
    # as fingerprints only.
    # Bounded (D-302). An endpoint is a row the CLIENT creates, and `deactivate_endpoint`
    # is a soft disable — deactivated rows stay on this list — so its length is
    # caller-controlled and only ever grows.
    limit: int = Query(200, ge=1, le=200),
    _: Principal = Depends(requires("org:read")),
) -> list[EndpointOut]:
    # Every kind, not just `webhook`. The old filter made a `google_sheets` row — the
    # only way to have one until `create_sheets_endpoint` below existed was for an
    # operator to write it — invisible to the tenant it belonged to, while it fanned
    # out and produced failed deliveries on the screen next door. RLS is the tenant
    # scoping here; the WHERE clause was never doing that job.
    return await _endpoint_rows(session, "ORDER BY created_at DESC LIMIT :limit", {"limit": limit})


async def _endpoint_rows(
    session: AsyncSession, tail: str, params: dict[str, Any]
) -> list[EndpointOut]:
    """The endpoint list's one read, so the list and the edit's answer cannot disagree.
    `tail` is a fixed clause from this module, never caller text."""
    rows = (
        await session.execute(
            text(
                "SELECT id, url, events, active, secret_ref, created_at, kind, "
                "include_recording_url, include_transcript, include_raw_transcript, "
                "CASE WHEN previous_secret_expires_at > now() THEN previous_secret_expires_at END, "
                "mapping, auto_subscribe_new_events, paused_at, failing_since, "
                "managed_by_key_id IS NOT NULL FROM outbound_webhooks " + tail
            ),
            params,
        )
    ).all()
    return [
        EndpointOut(
            id=r[0],
            kind=str(r[6]),
            url=r[1],
            events=list(r[2] or []),
            active=bool(r[3]),
            secret_fingerprint=service.secret_fingerprint(r[4]) if r[4] else None,
            include_recording_url=bool(r[7]),
            include_transcript=bool(r[8]),
            include_raw_transcript=bool(r[9]),
            include_raw_phone=service.raw_phone_opted_in(r[11]),
            created_at=r[5],
            previous_secret_expires_at=r[10],
            auto_subscribe_new_events=bool(r[12]),
            paused_at=r[13],
            failing_since=r[14],
            managed_by_api_key=bool(r[15]),
        )
        for r in rows
    ]


@router.post(
    "/endpoints",
    response_model=CreateEndpointOut,
    status_code=201,
    openapi_extra=permission_meta("org:manage"),
    summary="Register a webhook endpoint — the signing secret is shown once",
)
async def create_endpoint(
    payload: CreateEndpointIn,
    session: Session,
    request: Request,
    principal: EndpointOwner,
    code: ClientActionCode,
    x_confirm_action: ConfirmAction = None,
) -> CreateEndpointOut:
    """Register a webhook endpoint. Two things happen here that did not used to.

    **The destination is vetted before the row exists.** `assert_public_http_url` resolves
    the host and refuses loopback, link-local, private, multicast, reserved and
    unroutable addresses, and any port but 80/443 — see `egress_guard` for the bypass
    classes and the evidence. It is checked AGAIN in `service.deliver`, because the name
    is one the tenant controls the DNS for and this row outlives the lookup.

    **And the registration is audited.** Deactivating an endpoint wrote an `audit_log`
    row while CREATING one wrote nothing, which had it exactly backwards: registration
    is the act that starts a client's lead PII leaving their tenant, and it was the act
    with no record of who performed it. Written in the SAME transaction as the INSERT,
    so an endpoint cannot exist without the row naming who made it.

    The summary records the HOST, never the URL. A webhook URL's path and query are
    tenant-authored free text and routinely carry a bearer credential (`?apikey=…`); an
    audit trail that quoted the whole thing would leak the secret it exists to attest
    (hard rule 6). The host is the fact an investigator needs — where the leads went.
    """
    # A code typed for this act (D-730): an endpoint starts this account's lead data
    # leaving it, so a session left open must not be enough to point it somewhere.
    await code.require(x_confirm_action, client_confirmation(request, "create_endpoint"))
    assert principal.tenant_id is not None
    created = await service.create_webhook_endpoint(
        session,
        tenant_id=principal.tenant_id,
        url=str(payload.url),
        events=list(payload.events),
        include_recording_url=payload.include_recording_url,
        include_transcript=payload.include_transcript,
        include_raw_transcript=payload.include_raw_transcript,
        role=principal.role,
        auto_subscribe_new_events=payload.auto_subscribe_new_events,
    )
    endpoint_id = created.id
    # AFTER the INSERT, deliberately: `write_audit` takes the chain's advisory lock and
    # holds it to COMMIT (BACKEND-PATTERNS §7), so it belongs late in the transaction.
    await write_audit(
        session,
        action=ENDPOINT_CREATED,
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="outbound_webhook",
        object_id=str(endpoint_id),
        ip=client_request_ip(request),
        summary={
            "kind": service.WEBHOOK_KIND,
            "host": created.host,
            "port": created.port,
            # JOINED, not a list, and for the reason `core.health` joins its missing-key
            # names: `logging.redact_mapping` renders ANY list extra as "[N items]", so
            # this field reached the audit stream as the COUNT of the events subscribed
            # and never one of their names. "Who pointed our leads outward, and where" is
            # the question this row exists to answer, and half of "where" is which events
            # start flowing. Sorted so two identical registrations record identically.
            "events": ",".join(sorted(created.events)),
            "auto_subscribe_new_events": payload.auto_subscribe_new_events,
            # What this endpoint will be sent beyond the base body — part of "who pointed
            # our leads outward, and what did they arrange to send". The raw-transcript
            # switch especially, since it is the one this route gates on `calls:read_raw`.
            "include_recording_url": payload.include_recording_url,
            "include_transcript": payload.include_transcript,
            "include_raw_transcript": payload.include_raw_transcript,
        },
    )
    return CreateEndpointOut(
        id=endpoint_id,
        url=str(payload.url),
        events=list(created.events),
        include_recording_url=payload.include_recording_url,
        include_transcript=payload.include_transcript,
        include_raw_transcript=payload.include_raw_transcript,
        auto_subscribe_new_events=payload.auto_subscribe_new_events,
        secret=created.secret,
    )


class UpdateEndpointIn(Strict):
    """The whole set of choices an endpoint can change after it exists. The destination is
    not one of them: pointing lead data somewhere new is a new endpoint, behind its code."""

    events: list[EventChoice] = Field(min_length=1)
    include_recording_url: bool = False
    include_transcript: bool = False
    include_raw_transcript: bool = False
    # Left out (null) keeps the raw-phone opt-in as it is; false switches it off. It is
    # switched on with our team only, so true is accepted only where it is already on.
    include_raw_phone: bool | None = None
    # Left out (null): kept while `events` is still `["*"]`, dropped otherwise.
    auto_subscribe_new_events: bool | None = None


@router.patch(
    "/endpoints/{endpoint_id}",
    response_model=EndpointOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Change which events an endpoint receives and what each carries",
    description=(
        "Replace an active endpoint's events and its recording-link and transcript "
        "opt-ins, and switch its full-phone-number opt-in off (`include_raw_phone: false`; "
        "left out, it stays as it is). The address is not changeable: add a new destination "
        "to send somewhere else. Switching on the recording link or a transcript asks for "
        "the emailed code (`X-Confirm-Action: endpoint_opt_in:<org>`). "
        "Refused with `endpoint_inactive` for a switched-off endpoint, "
        "`sheets_endpoint_events_only` when a Google Sheets destination is asked to carry "
        "a recording or transcript, `raw_phone_opt_in_with_us` when full numbers are asked "
        "for where they are off, and with the create route's opt-in refusals."
    ),
)
async def update_endpoint(
    endpoint_id: UUID,
    payload: UpdateEndpointIn,
    session: Session,
    request: Request,
    principal: EndpointOwner,
    code: ClientActionCode,
    x_confirm_action: ConfirmAction = None,
) -> EndpointOut:
    """Events and switching an opt-in off need no code: the destination was approved with one
    and stays the same. Switching the recording link or a transcript ON starts call content
    leaving the account, so it asks for the emailed code as the create does (founder, 27 Oct
    2026). The check runs after the update, inside the same transaction, because only the
    locked row says what was off; a refusal rolls the update back."""
    assert principal.tenant_id is not None
    before = await service.update_endpoint(
        session,
        endpoint_id=endpoint_id,
        events=list(payload.events),
        include_recording_url=payload.include_recording_url,
        include_transcript=payload.include_transcript,
        include_raw_transcript=payload.include_raw_transcript,
        role=principal.role,
        include_raw_phone=payload.include_raw_phone,
        auto_subscribe_new_events=payload.auto_subscribe_new_events,
    )
    if opens_call_content(
        before,
        include_recording_url=payload.include_recording_url,
        include_transcript=payload.include_transcript,
        include_raw_transcript=payload.include_raw_transcript,
    ):
        await code.require(x_confirm_action, client_confirmation(request, ENDPOINT_OPT_IN_VERB))
    await write_audit(
        session,
        action=ENDPOINT_UPDATED,
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="outbound_webhook",
        object_id=str(endpoint_id),
        ip=client_request_ip(request),
        summary={
            "events": ",".join(sorted(payload.events)),
            "was_events": ",".join(sorted(before.events)),
            "include_recording_url": payload.include_recording_url,
            "include_transcript": payload.include_transcript,
            "include_raw_transcript": payload.include_raw_transcript,
            "include_raw_phone": (
                before.include_raw_phone
                if payload.include_raw_phone is None
                else payload.include_raw_phone
            ),
            "was_include_raw_phone": before.include_raw_phone,
        },
    )
    rows = await _endpoint_rows(session, "WHERE id = :id", {"id": endpoint_id})
    return rows[0]


@router.post(
    "/endpoints/sheets",
    response_model=SheetEndpointOut,
    status_code=201,
    openapi_extra=permission_meta("org:manage"),
    summary="Register a Google Sheets endpoint — refused where Sheets delivery does not exist",
    # Stated rather than inherited from the docstring below. FastAPI publishes a
    # handler's docstring as the operation `description`, and `/docs` is in
    # PUBLIC_PREFIXES — so the argument for this route's shape, which necessarily names
    # config keys, column names and internal call sites, would be served to anyone who
    # asks. What a client needs is the contract; the reasoning stays in the code.
    description=(
        "Deliver events to a Google Sheet, written by the account's own Google Sheets "
        "connection. Accepts the spreadsheet picked in Google's file picker (its id or "
        "URL), the connection, and the events to subscribe to. Refused with "
        "`sheets_delivery_unavailable` where Google Sheets delivery is not enabled."
    ),
)
async def create_sheets_endpoint(
    payload: CreateSheetEndpointIn,
    session: Session,
    request: Request,
    principal: EndpointOwner,
    code: ClientActionCode,
    x_confirm_action: ConfirmAction = None,
) -> SheetEndpointOut:
    """Configure the OTHER D-23 kind. Ships behind a gate, and the gate is the argument.

    **Why this route did not exist, and why it does now.** The wave that built the
    sheets delivery path deliberately shipped no way to create one, on the grounds that
    offering the checkbox before a credential path exists recreates the exact "silently
    never delivers" defect the work was fixing. That was right, and it turned on
    something the codebase could not then say: transport selection keyed off
    `app_env == "local"`, and "are we on a laptop" is not a statement about Google
    Sheets. There was nothing to gate on, so the only safe gate was the absence of the
    route — a decision recorded in a docstring, which no deployment can read.

    `GOOGLE_SHEETS_PROVIDER` is that missing statement, so the refusal becomes
    executable. Where the deployment has no Sheets transport, this route refuses in
    problem+json and writes nothing; where it has one, the endpoint it creates is on
    exactly the same footing as a webhook — same fan-out, same delivery id, same
    forensic row, same retry ladder, same delivery screen. The checkbox is offered only
    where it is true.

    **Whose Google account writes the rows (D-703).** The account's own Google Sheets
    connection, `drive.file` scope, reaching only the spreadsheet picked in Google's
    Picker. The connection must belong to this account and be of that kind; its id is
    stored in `secret_ref` and resolved inside this tenant at delivery time.

    **Created ACTIVE, deliberately.** There is no route to activate an endpoint (only
    `DELETE`, which deactivates), so an endpoint created inactive would be a dead row
    with no way forward — a checkbox that lies in the other direction. Active means the
    first lead either lands in the sheet or produces a visible refusal, and both of
    those are answers.

    Two refusals happen here rather than at delivery time, because the client can still
    fix them at this point: a `spreadsheet` we cannot resolve to a document id (we
    refuse to guess which document to append a client's leads into), and an event whose
    column ORDER we do not know — `sheet_columns` refuses to infer one from a single
    row's keys, so a subscription we could never write is refused once here instead of
    once per lead forever.
    """
    await code.require(x_confirm_action, client_confirmation(request, "create_endpoint"))
    assert principal.tenant_id is not None
    if not sheets_delivery_available():
        raise ProblemError(
            kind="business_rule",
            code="sheets_delivery_unavailable",
            title="Google Sheets delivery is not available",
            detail="This account cannot deliver leads to Google Sheets yet.",
            remediation=(
                "Register a webhook endpoint instead, or contact support to have "
                "Google Sheets enabled for your account."
            ),
        )

    # The same parser the delivery worker runs against the stored value, so a sheet
    # that configures cannot be a sheet that fails to resolve two minutes later.
    spreadsheet_id = service.parse_spreadsheet_ref(payload.spreadsheet)
    if spreadsheet_id is None:
        raise ProblemError(
            kind="validation",
            code="invalid_spreadsheet_ref",
            title="Not a Google Sheets document",
            detail="That is not a Google Sheets link or document id.",
            remediation="Paste the URL from your browser's address bar while the sheet is open.",
            fields=[{"field": "spreadsheet", "rule": "spreadsheet_ref", "message": "Unrecognised"}],
        )

    # Only a worksheet we would actually use gets stored. A whitespace-only tab name is
    # the same as not naming one, and writing it down would leave a config row whose
    # `mapping` disagrees with the tab the worker appends to.
    mapping: dict[str, Any] = {}
    worksheet = (payload.worksheet or "").strip()
    if worksheet:
        mapping["worksheet"] = worksheet

    unwritable = [event for event in payload.events if not service.sheet_columns(event, mapping)]
    if unwritable:
        raise ProblemError(
            kind="business_rule",
            code="sheet_column_order_unknown",
            title="That event cannot be written to a sheet",
            detail=(
                "These events have no defined column layout yet, so they cannot be "
                f"written to a spreadsheet: {', '.join(unwritable)}."
            ),
            remediation="Remove them from the subscription, or send them to a webhook instead.",
            fields=[
                {"field": "events", "rule": "column_order", "message": event}
                for event in unwritable
            ],
        )

    try:
        connection = await creds.resolve_credential(
            session, tenant_id=principal.tenant_id, credential_id=payload.credential_id
        )
    except creds.CredentialUnusableError:
        # Not this account's connection, or one no key opens: either way, not usable here.
        connection = None
    if connection is None or connection.kind != "google_sheets":
        raise ProblemError(
            kind="validation",
            code="sheets_connection_required",
            title="Connect Google Sheets first",
            detail="Leads are written by your own Google account, which is not connected.",
            remediation="Connect Google Sheets on the Integrations page, then pick the sheet.",
            fields=[{"field": "credential_id", "rule": "connection", "message": "Not connected"}],
        )
    endpoint_id = uuid7()
    credential_ref: str | None = str(payload.credential_id)
    await session.execute(
        text(
            "INSERT INTO outbound_webhooks (id, tenant_id, kind, url, secret_ref, events, "
            "mapping, active, created_at, updated_at) VALUES (:id, :tid, 'google_sheets', "
            ":url, :secret, :events, CAST(:mapping AS jsonb), true, now(), now())"
        ),
        {
            "id": endpoint_id,
            # Written from the principal, but the INSERT runs under the session's RLS
            # context — a tenant the session does not hold is refused by the policy,
            # not by this line (hard rule 1).
            "tid": principal.tenant_id,
            # The canonical id, not the pasted URL: a stored `#gid=0` fragment would
            # read as a tab selection, and the tab is `mapping.worksheet`.
            "url": spreadsheet_id,
            "secret": credential_ref,
            "events": list(payload.events),
            "mapping": json.dumps(mapping) if mapping else None,
        },
    )
    # The SAME audit action as a webhook, in the same transaction, for the same reason:
    # this is the other way a tenant starts their lead PII leaving the tenant, and an
    # investigator asking "who pointed our leads outward, and where" must not have to
    # know which of the two forms was used to get an answer. There is no `host` to
    # record — the destination is Google's API and the document id is what identifies
    # it — so the id takes its place. NO SSRF check on this path, deliberately: nothing
    # here is ever fetched. `parse_spreadsheet_ref` has already reduced whatever was
    # pasted to a document id, the delivery goes to `sheets.googleapis.com`, and a URL
    # the client typed never reaches a socket.
    await write_audit(
        session,
        action=ENDPOINT_CREATED,
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="outbound_webhook",
        object_id=str(endpoint_id),
        ip=client_request_ip(request),
        summary={
            "kind": service.SHEET_KIND,
            # Left as-is deliberately. `redact_mapping` masks any run of nine or more
            # digits as `[phone]`, which a Drive id could in principle trip — measured at
            # roughly one registration in a million, since these are 44 characters from a
            # 64-symbol alphabet. Re-judged rather than inherited: it is acceptable
            # because this row is not the only copy. `object_id` names the endpoint,
            # `outbound_webhooks.url` holds the id in full, and no route updates that
            # column — so an investigator who reads `[phone]` here is one join away from
            # the answer. Loosening the shared masker to protect a field that is already
            # recoverable would trade a certainty (no phone number in a log) for a
            # convenience.
            "spreadsheet_id": spreadsheet_id,
            # Joined for the reason the webhook route's is — see there.
            "events": ",".join(sorted(payload.events)),
        },
    )
    return SheetEndpointOut(
        id=endpoint_id,
        kind=service.SHEET_KIND,
        spreadsheet_id=spreadsheet_id,
        # Reported through the worker's own resolver, so "Leads" is never a default
        # this file happens to agree with.
        worksheet=service.sheet_worksheet(mapping),
        events=list(payload.events),
        active=True,
        credential_attached=credential_ref is not None,
    )


#: Our fixed event fields a LeadSquared attribute may be filled from.
LEADSQUARED_EVENT_FIELDS: Final = frozenset(
    {
        "name",
        "source",
        "status",
        "outcome",
        "summary",
        "duration_s",
        "sentiment",
        "business_outcome_label",
    }
)
#: A detail an agent captured, named by its own key (`integrations.payload.event_value`).
_CAPTURED_FIELD_RE: Final = re.compile(r"^fields\.[a-z][a-z0-9_]{0,39}$")


def _leadsquared_source(value: str) -> str:
    if value in LEADSQUARED_EVENT_FIELDS or _CAPTURED_FIELD_RE.fullmatch(value):
        return value
    raise ValueError(
        f"one of {', '.join(sorted(LEADSQUARED_EVENT_FIELDS))}, or fields.<detail key>"
    )


#: What fills a LeadSquared attribute: a fixed event field, or `fields.<key>` for a detail
#: the business's agents capture, so the choice follows the business rather than a list.
LeadSquaredSourceField = Annotated[str, Field(max_length=48), AfterValidator(_leadsquared_source)]
LeadSquaredEvent = Literal["lead.created", "lead.updated", "call.completed", "call.updated"]


class CreateLeadSquaredEndpointIn(Strict):
    #: The API host from LeadSquared → Settings → API and Webhooks, URL or bare host.
    api_host: str = Field(min_length=1, max_length=200)
    access_key: str = Field(min_length=4, max_length=200)
    secret_key: str = Field(min_length=4, max_length=200)
    events: list[LeadSquaredEvent] = Field(min_length=1)
    #: LeadSquared attribute → our field, e.g. `{"mx_Call_Outcome": "outcome"}`. Empty
    #: writes the name on a lead event and nothing extra on a call event.
    fields: dict[str, LeadSquaredSourceField] = Field(default_factory=dict, max_length=20)


class LeadSquaredEndpointOut(Strict):
    id: UUID
    kind: str
    api_host: str
    events: list[str]
    fields: dict[str, str]
    active: bool


async def _checked_leadsquared_fields(
    *, host: str, keys: lsq.Keys, fields: dict[str, str]
) -> dict[str, str]:
    """Read the account's field list before anything is saved, so wrong keys or a field
    LeadSquared does not have are refused at Connect rather than on every lead after it.
    Returns `fields` with each name spelled as LeadSquared spells it."""
    check = await lsq.check_connection(host=host, keys=keys)
    if check.verdict == "keys_refused":
        raise ProblemError(
            kind="validation",
            code="leadsquared_keys_refused",
            title="LeadSquared did not accept these keys",
            detail="Nothing was saved. Check the access key, the secret key and the API host.",
            remediation="In LeadSquared: My Profile → Settings → API and Webhooks.",
            fields=[{"field": "access_key", "rule": "leadsquared_keys", "message": "Refused"}],
        )
    if check.verdict == "unreachable":
        raise ProblemError(
            kind="dependency",
            code="integration_unreachable",
            title="LeadSquared did not answer",
            detail="We couldn't check your keys with LeadSquared just now. Nothing was saved.",
            remediation="Try again in a minute.",
        )
    if check.schema_names is None:
        return fields
    unknown = [name for name in fields if name.lower() not in check.schema_names]
    if unknown:
        raise ProblemError(
            kind="validation",
            code="leadsquared_field_unknown",
            title="Your LeadSquared has no field by that name",
            detail="Use the field's schema name, like mx_Call_Outcome: " + ", ".join(unknown),
            fields=[
                {"field": "fields", "rule": "leadsquared_field", "message": n} for n in unknown
            ],
        )
    return {check.schema_names[name.lower()]: ours for name, ours in fields.items()}


@router.post(
    "/endpoints/leadsquared",
    response_model=LeadSquaredEndpointOut,
    status_code=201,
    openapi_extra=permission_meta("org:manage"),
    summary="Write leads and call results into your LeadSquared (D-942)",
    description=(
        "Connects your LeadSquared account with its API host, access key and secret key "
        "(sealed, never shown again) and sends the chosen events to it: a new lead becomes "
        "or updates a LeadSquared lead matched on the phone number, and a call's result "
        "fills the LeadSquared fields you name. Refused with `leadsquared_host_unknown` for "
        "a host LeadSquared does not publish, `leadsquared_call_needs_a_field` when a "
        "call event is chosen with no field to write it to, `leadsquared_field_reserved` for "
        "Phone, SearchBy or ProspectID (the lead is matched on them), "
        "`leadsquared_keys_refused` when LeadSquared does not accept the keys, "
        "`leadsquared_field_unknown` for a field the account does not have, and 503 "
        "`integration_unreachable` when LeadSquared did not answer. Nothing is saved on a "
        "refusal."
    ),
)
async def create_leadsquared_endpoint(
    payload: CreateLeadSquaredEndpointIn,
    session: Session,
    request: Request,
    principal: EndpointOwner,
    code: ClientActionCode,
    x_confirm_action: ConfirmAction = None,
) -> LeadSquaredEndpointOut:
    """One act, one code: the keys are sealed as an `integration_credentials` row and the
    endpoint points at it, in the same transaction, so a half-connected LeadSquared (keys
    with no destination, or a destination with no keys) cannot exist."""
    await code.require(x_confirm_action, client_confirmation(request, "create_endpoint"))
    assert principal.tenant_id is not None
    host = lsq.host_of(payload.api_host)
    if host is None:
        raise ProblemError(
            kind="validation",
            code="leadsquared_host_unknown",
            title="That is not a LeadSquared API host",
            detail=(
                "Use the host LeadSquared shows for your account, like api-in21.leadsquared.com."
            ),
            remediation="In LeadSquared: My Profile → Settings → API and Webhooks.",
            fields=[{"field": "api_host", "rule": "leadsquared_host", "message": "Unknown host"}],
        )
    bad = [name for name in payload.fields if not lsq.valid_attribute(name)]
    if bad:
        raise ProblemError(
            kind="validation",
            code="leadsquared_field_name_invalid",
            title="That is not a LeadSquared field name",
            detail="Field names are letters, digits and underscores, like mx_Call_Outcome.",
            fields=[{"field": "fields", "rule": "attribute", "message": name} for name in bad],
        )
    matched_on = [name for name in payload.fields if lsq.match_attribute(name)]
    if matched_on:
        raise ProblemError(
            kind="validation",
            code="leadsquared_field_reserved",
            title="We match leads on that field",
            detail=(
                "Phone, SearchBy and ProspectID pick which lead is updated. Choose another field."
            ),
            fields=[
                {"field": "fields", "rule": "match_attribute", "message": name}
                for name in matched_on
            ],
        )
    call_events = [event for event in payload.events if event.startswith("call.")]
    if call_events and not payload.fields:
        raise ProblemError(
            kind="validation",
            code="leadsquared_call_needs_a_field",
            title="Choose where call results go",
            detail="A call result needs a LeadSquared field to be written into.",
            remediation="Name a field such as mx_Call_Outcome, or send new leads only.",
            fields=[{"field": "fields", "rule": "required_for_calls", "message": "none"}],
        )
    service.assert_leadsquared_events(list(payload.events))
    fields = await _checked_leadsquared_fields(
        host=host,
        keys=lsq.Keys(access_key=payload.access_key.strip(), secret_key=payload.secret_key.strip()),
        fields=dict(payload.fields),
    )

    credential = await creds.create_credential(
        session,
        tenant_id=principal.tenant_id,
        kind=lsq.KIND,
        label=f"LeadSquared ({host})",
        secret=lsq.seal_keys(payload.access_key, payload.secret_key),
        non_secret={"api_host": host},
    )
    endpoint_id = uuid7()
    mapping = {"api_host": host, "fields": fields}
    await session.execute(
        text(
            "INSERT INTO outbound_webhooks (id, tenant_id, kind, url, secret_ref, events, "
            "mapping, active, created_at, updated_at) VALUES (:id, :tid, 'leadsquared', "
            ":url, :secret, :events, CAST(:mapping AS jsonb), true, now(), now())"
        ),
        {
            "id": endpoint_id,
            "tid": principal.tenant_id,
            "url": f"https://{host}",
            # The credential's id, resolved inside this tenant at delivery time, as a
            # sheet's connection is.
            "secret": str(credential.id),
            "events": list(payload.events),
            "mapping": json.dumps(mapping),
        },
    )
    await write_audit(
        session,
        action=ENDPOINT_CREATED,
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="outbound_webhook",
        object_id=str(endpoint_id),
        ip=client_request_ip(request),
        summary={
            "kind": lsq.KIND,
            "host": host,
            "credential_id": str(credential.id),
            "events": ",".join(sorted(payload.events)),
        },
    )
    return LeadSquaredEndpointOut(
        id=endpoint_id,
        kind=lsq.KIND,
        api_host=host,
        events=list(payload.events),
        fields=fields,
        active=True,
    )


@router.delete(
    "/endpoints/{endpoint_id}",
    status_code=204,
    openapi_extra=permission_meta("org:manage"),
    summary="Deactivate — kept, not deleted, so the delivery history stays readable",
    # Stated rather than inherited from the docstring, for the reason
    # `create_sheets_endpoint` gives: `/docs` is public, and the reasoning below names
    # internal call sites. What a client needs is the CONTRACT, and the contract here
    # has a part they can only learn from us — that a repeat is a success.
    description=(
        "Deactivate an endpoint. The endpoint and its delivery history are kept, so "
        "past attempts stay readable. Idempotent: deactivating an endpoint that is "
        "already inactive returns 204, so retrying after a lost response is safe. 404 "
        "means only that no endpoint of yours has that id."
    ),
)
async def deactivate_endpoint(
    endpoint_id: UUID,
    session: Session,
    request: Request,
    principal: EndpointOwner,
) -> None:
    """Deactivate the endpoint; the row and its delivery history stay.

    Idempotent: disabling an already-disabled endpoint is 204, not 404 — the second
    click, and the retry of a request whose response was lost, are the same request as
    the first (RFC 9110 §9.2.2). A genuinely absent id — including another tenant's,
    which RLS makes indistinguishable on purpose — is still 404. `service.
    deactivate_endpoint` carries the argument and the CAS; this route only decides what
    to write down.

    The audit row follows the inbound twin: written ONLY for a real transition, so the
    ledger records changes rather than button presses. An audit trail that logs actions
    nobody took is worse than one that logs fewer (`tenancy.members.set_role` makes the
    same call for the same reason).
    """
    assert principal.tenant_id is not None
    if await service.deactivate_endpoint(session, endpoint_id=endpoint_id):
        await write_audit(
            session,
            action=ENDPOINT_DISABLED,
            actor=principal,
            tenant_id=principal.tenant_id,
            object_type="outbound_webhook",
            object_id=str(endpoint_id),
            ip=client_request_ip(request),
        )


class RotateEndpointSecretIn(Strict):
    #: How long the replaced secret keeps signing beside the new one. 0 retires it at once,
    #: which is what a leaked secret needs.
    grace_minutes: int = Field(
        default=service.ROTATION_GRACE_MINUTES, ge=0, le=service.ROTATION_GRACE_MINUTES
    )


class RotateEndpointSecretOut(Strict):
    id: UUID
    #: The new signing secret, returned this once and never again.
    secret: str
    secret_fingerprint: str
    #: Until when the replaced secret also signs every delivery; None when it was retired
    #: at once.
    previous_secret_expires_at: datetime | None


@router.post(
    "/endpoints/{endpoint_id}/rotate-secret",
    response_model=RotateEndpointSecretOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Issue a new signing secret, with the old one still signing for a stated window",
    description=(
        "Replace a webhook endpoint's signing secret in place. The new secret is returned "
        "once. Until `previous_secret_expires_at` every delivery carries two `v1` "
        "signatures, one per secret, so your receiver keeps verifying while you deploy the "
        "new one (`grace_minutes`, default and maximum 1440). Send `grace_minutes: 0` to "
        "stop the old secret signing immediately. 409 for a Google Sheets destination or a "
        "deactivated endpoint."
    ),
)
async def rotate_endpoint_secret(
    endpoint_id: UUID,
    payload: RotateEndpointSecretIn,
    session: Session,
    request: Request,
    principal: EndpointOwner,
) -> RotateEndpointSecretOut:
    assert principal.tenant_id is not None
    rotation = await service.rotate_endpoint_secret(
        session, endpoint_id=endpoint_id, grace_minutes=payload.grace_minutes
    )
    await write_audit(
        session,
        action=ENDPOINT_SECRET_ROTATED,
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="outbound_webhook",
        object_id=str(endpoint_id),
        ip=client_request_ip(request),
        # The grace, as for a lead source: "rotated with a day's overlap" and "retired on
        # the spot" are different answers to an incident review. Never the secret.
        summary={"grace_minutes": payload.grace_minutes},
    )
    return RotateEndpointSecretOut(
        id=endpoint_id,
        secret=rotation.secret,
        secret_fingerprint=service.secret_fingerprint(rotation.secret),
        previous_secret_expires_at=rotation.previous_secret_expires_at,
    )


class EndpointTestIn(Strict):
    #: Which event's shape to send; left out, the endpoint's first subscription.
    event: EventName | None = None


class EndpointTestOut(Strict):
    """A test delivery accepted: it shows in the delivery log as a test within seconds."""

    delivery_id: UUID
    event: str


@router.post(
    "/endpoints/{endpoint_id}/test",
    status_code=202,
    response_model=EndpointTestOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Send a signed test delivery with made-up data",
    description=(
        "Queue one signed delivery to a webhook endpoint, in the shape of `event` (or the "
        'endpoint\'s first subscription), with made-up data and `"test": true` in the body. '
        "It is tried once and shows in `GET /v1/integrations/deliveries` with "
        "`is_test: true`. Works while the endpoint is paused, so a fix can be checked "
        "before Resume. 422 `endpoint_test_webhook_only` for a Google Sheet or LeadSquared, "
        "`endpoint_inactive` for a deactivated endpoint."
    ),
)
async def send_test_delivery(
    endpoint_id: UUID,
    payload: EndpointTestIn,
    session: Session,
    principal: EndpointOwner,
) -> EndpointTestOut:
    """Made-up data, so no code and no audit row: nothing of the account leaves it."""
    assert principal.tenant_id is not None
    delivery_id, event = await integration_events.queue_test_delivery(
        session, tenant_id=principal.tenant_id, endpoint_id=endpoint_id, event=payload.event
    )
    return EndpointTestOut(delivery_id=delivery_id, event=event)


class EndpointResumeOut(Strict):
    id: UUID
    #: False when it was not paused: nothing changed.
    resumed: bool
    #: Deliveries put back in the queue, oldest first.
    replayed: int


@router.post(
    "/endpoints/{endpoint_id}/resume",
    response_model=EndpointResumeOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Resume a paused endpoint and send what it missed, oldest first",
    description=(
        "An endpoint whose every delivery failed for three days is paused, not deactivated: "
        "what it would have been sent is kept (`status: held`). Resume sends every held "
        "delivery and every delivery that failed since the failures began, oldest first, "
        "each under its own envelope `id`. Idempotent: an endpoint that is not paused "
        "answers `resumed: false`. 422 `endpoint_inactive` for a deactivated endpoint."
    ),
)
async def resume_endpoint(
    endpoint_id: UUID,
    session: Session,
    request: Request,
    principal: EndpointOwner,
) -> EndpointResumeOut:
    assert principal.tenant_id is not None
    result = await breaker.resume_endpoint(session, endpoint_id=endpoint_id)
    if result.resumed:
        await write_audit(
            session,
            action=breaker.ENDPOINT_RESUMED,
            actor=principal,
            tenant_id=principal.tenant_id,
            object_type="outbound_webhook",
            object_id=str(endpoint_id),
            ip=client_request_ip(request),
            summary={"replayed": result.replayed},
        )
    return EndpointResumeOut(id=endpoint_id, resumed=result.resumed, replayed=result.replayed)


@router.post(
    "/deliveries/{delivery_id}/resend",
    status_code=202,
    response_model=DeliveryResendOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Send a failed delivery again — same delivery id, same body",
    description=(
        "Queue one more attempt of a delivery whose retries ran out or that your endpoint "
        "refused. It goes out under the SAME envelope `id` and with the same body, so a "
        "receiver that already processed it deduplicates it. 409 `delivery_not_failed` "
        "when it is not failed; 422 when its destination was deactivated or its body is "
        "no longer held."
    ),
)
async def resend_delivery(
    delivery_id: UUID,
    session: Session,
    request: Request,
    principal: EndpointOwner,
) -> DeliveryResendOut:
    assert principal.tenant_id is not None
    await service.resend_delivery(session, delivery_id=delivery_id)
    await write_audit(
        session,
        action=DELIVERY_RESENT,
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="webhook_delivery",
        object_id=str(delivery_id),
        ip=client_request_ip(request),
    )
    return DeliveryResendOut(id=delivery_id, status="retrying")


@router.get(
    "/deliveries",
    response_model=list[DeliveryOut],
    openapi_extra=permission_meta("org:read"),
    summary="Recent delivery attempts — 'did it reach my CRM?' answered without support",
)
async def list_deliveries(
    session: Session,
    # Range-checked at the boundary: `min(limit, 200)` passed a negative value straight
    # into the SQL LIMIT, where Postgres refuses it and the client sees a 500.
    limit: int = Query(50, ge=1, le=200),
    # Read permission on a read — see `list_endpoints`. This one matters most:
    # "did it reach my CRM?" is the question support is asked, and it was the one
    # view support could not open.
    _: Principal = Depends(requires("org:read")),
    # Filters (D-1049). Each narrows; left out, the last deliveries of every kind.
    endpoint_id: Annotated[UUID | None, Query()] = None,
    status: Annotated[DeliveryStatus | None, Query()] = None,
    event: Annotated[EventName | None, Query()] = None,
) -> list[DeliveryOut]:
    # `webhook_deliveries` is not tenant-RLS'd (engine webhooks arrive before tenant
    # resolution — see its model docstring), so this query is scoped by the tenant's
    # OWN endpoint ids rather than by RLS. That is the whole reason it is a subquery
    # against `outbound_webhooks`, which IS tenant-scoped, instead of a plain select.
    rows = (
        await session.execute(
            text(
                "SELECT d.id, d.event_type, d.status, d.attempts, d.first_at, d.last_at, "
                # The presence of the key, never the key. `payload_ref` contains the
                # subject's row id, and this endpoint is `org:read` — the raw body is
                # two permissions further up.
                "d.payload_ref IS NOT NULL, d.next_attempt_at, "
                "(d.status = 'failed' AND w.active AND NOT d.is_test "
                "  AND EXISTS (SELECT 1 FROM outbox_messages m "
                "  WHERE m.id = d.outbox_message_id AND m.payload <> '{}'::jsonb)), "
                "d.is_test, d.endpoint_id, w.kind, d.source, d.reason "
                "FROM webhook_deliveries d JOIN outbound_webhooks w ON w.id = d.endpoint_id "
                "WHERE d.direction = 'out' "
                "AND d.endpoint_id IN (SELECT id FROM outbound_webhooks) "
                "AND (CAST(:endpoint AS uuid) IS NULL OR d.endpoint_id = CAST(:endpoint AS uuid)) "
                "AND (CAST(:status AS text) IS NULL OR d.status = CAST(:status AS text)) "
                "AND (CAST(:event AS text) IS NULL OR d.event_type = CAST(:event AS text)) "
                "ORDER BY d.last_at DESC LIMIT :limit"
            ),
            {
                "limit": min(limit, 200),
                "endpoint": str(endpoint_id) if endpoint_id else None,
                "status": status,
                "event": event,
            },
        )
    ).all()
    return [
        DeliveryOut(
            id=r[0],
            event_type=r[1],
            status=r[2],
            attempts=int(r[3] or 0),
            first_at=r[4],
            last_at=r[5],
            payload_stored=bool(r[6]),
            next_attempt_at=r[7],
            resendable=bool(r[8]),
            is_test=bool(r[9]),
            endpoint_id=r[10],
            why=delivery_why(
                status=r[2], kind=str(r[11]), source=r[12], reason=r[13], attempts=int(r[3] or 0)
            ),
        )
        for r in rows
    ]


@router.get(
    "/deliveries/{delivery_id}/payload",
    response_model=DeliveryPayloadOut,
    openapi_extra=permission_meta("calls:read_raw"),
    summary="What we actually sent — role-checked AND audit-logged on every read",
    description=(
        "The exact body we POSTed for one delivery, as your endpoint received it. This "
        "is your customer's personal data in unredacted form, so it requires the same "
        "permission as an unredacted transcript and every read is written to your audit "
        "log. Bodies are kept for as long as your lead-retention policy allows and are "
        "destroyed by an erasure request; `404 delivery_body_not_retained` means there "
        "is no longer one to show."
    ),
)
async def get_delivery_payload(
    delivery_id: UUID,
    session: Session,
    request: Request,
    # `calls:read_raw`, NOT `org:read` — the permission follows the DATA, not the screen
    # it happens to be on. This body carries the lead's name and their number in exactly
    # the form the endpoint's `include_raw_phone` choice produced, which is the same
    # class of thing as `text` versus `text_redacted`, and hard rule 5 puts that behind
    # a role check AND an audit row. `crm.routes.get_lead_contact` makes the identical
    # call for the identical reason.
    #
    # WHAT D-22 LEAVES STANDING HERE, now that BOTH admin tiers hold `calls:read_raw`
    # (the founder's correction to D-457): the delivery LIST is `org:read` and the
    # payload is not, so an impersonating support user still has to ask for the body
    # deliberately — and asking for it writes the `audit_log` row this handler writes
    # before the object is fetched, inside a view-as session whose start is audited too.
    # It used to be refused outright, because `operator` held no raw permission at all;
    # what replaces "they cannot" is "they can, once, attributably", which is the same
    # control a client `owner` reading their own payload is under.
    principal: Principal = Depends(requires("calls:read_raw")),
) -> DeliveryPayloadOut:
    """One retained delivery body. Absent, expired and unreachable are three answers.

    A NULL `payload_ref` is 404 `delivery_body_not_retained`: the body aged out, an
    erasure destroyed it, or none was ever kept. An object the store cannot produce is
    503 `delivery_body_unavailable` — a fact about today, not about our retention — and
    collapsing the two would tell a client their evidence is gone during an outage.
    """
    payload_ref, event_type = await service.delivery_body_ref(session, delivery_id)
    if payload_ref is None:
        raise ProblemError(
            # `not_found` (404), not `business_rule` (422): the client asked for a thing
            # and it is not there. 422 would say their REQUEST was wrong, which it was
            # not — and the same code answers a delivery that never had a body, one that
            # aged out and one an erasure destroyed, because those are one fact to them.
            kind="not_found",
            code="delivery_body_not_retained",
            title="No copy of this delivery is kept",
            detail=(
                "We no longer hold a copy of what was sent for this delivery. Bodies are "
                "kept for as long as your lead-retention policy allows, and an erasure "
                "request destroys them."
            ),
            remediation=(
                "The delivery record itself — event, result and attempts — is still on "
                "your integrations screen."
            ),
        )

    # The audit row is written in the SAME transaction as the read, so there is no window
    # in which someone saw raw PII without it being recorded (hard rule 5). Written
    # BEFORE the object is fetched for the same reason: a read that failed on our side
    # was still an attempt to see this person's data.
    await write_audit(
        session,
        action="webhook_delivery.read_payload",
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="webhook_delivery",
        object_id=str(delivery_id),
        ip=client_request_ip(request),
    )

    # Imported here, not at module scope, for the reason `crm.routes.get_recording`
    # gives: boto3 belongs to the workers package and pulling it into every API import
    # would slow cold starts for one route.
    from apps.workers.storage import StorageUnavailableError, read_delivery_body

    try:
        document = await read_delivery_body(payload_ref)
    except StorageUnavailableError as exc:
        raise ProblemError(
            kind="dependency",
            code="delivery_body_unavailable",
            title="The stored copy could not be retrieved",
            detail="The delivery body could not be read right now. It has not been deleted.",
            remediation="Try again in a few minutes.",
        ) from exc
    if document is None:
        # The reference outlived the object — an erasure or a sweep that cleared the
        # bytes and lost the row update, which the next sweep tidies. Says the same
        # thing to the client as a NULL ref, because it means the same thing to them.
        raise ProblemError(
            # `not_found` (404), not `business_rule` (422): the client asked for a thing
            # and it is not there. 422 would say their REQUEST was wrong, which it was
            # not — and the same code answers a delivery that never had a body, one that
            # aged out and one an erasure destroyed, because those are one fact to them.
            kind="not_found",
            code="delivery_body_not_retained",
            title="No copy of this delivery is kept",
            detail="We no longer hold a copy of what was sent for this delivery.",
            remediation=(
                "The delivery record itself — event, result and attempts — is still on "
                "your integrations screen."
            ),
        )

    return DeliveryPayloadOut(
        delivery_id=delivery_id,
        event_type=event_type or None,
        body=str(document.get("body") or ""),
        truncated=bool(document.get("truncated")),
        original_bytes=int(document.get("original_bytes") or 0),
        stored_at=str(document["stored_at"]) if document.get("stored_at") else None,
    )


__all__ = ["router"]
