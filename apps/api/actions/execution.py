"""Execute one action — the single place bindings, credentials, SSRF vetting and the
external call meet, for every engine and every trigger.

Callers: the in-call door (`in_call.run_in_call_action`, reached by the engines' in-call
action route), the background job that finishes a slow
in-call write (`workers/client_actions.py`), and the client's Test button. ONE executor, so an
action behaves the same however it was invoked (D-700).

THE BUDGET. A caller is waiting on an in-call action, in silence. Each external request here is
bounded by `REQUEST_TIMEOUT_S` and the whole action by the caller's `budget_s`; a write whose
result the agent does not need to speak (a CRM push, a sheet row) is acknowledged at once and
finished in the background by the caller of this module.

WHAT THE MODEL SEES. Every answer handed back passes `for_model`: clipped to
`MAX_ANSWER_CHARS` and run through the platform's redaction pass, so a client API that
returns a card number, an email or another customer's phone never reaches a prompt (and so
never the caller's ear). A custom API's response body is read to at most
`MAX_RESPONSE_BYTES` before it is parsed, and redirects are never followed (a 3xx is
reported as that status), so a redirect cannot carry a request past the egress guard.

THE CALLER'S NUMBER is `CallFacts.caller_e164`, our record of who is on the line — the voice
platform's `phone` on the call, or the call row. A `lead_var` binding is filled from it and
NOTHING the engine or the model sent can override it.

HARD RULE 6. Nothing here logs a phone number, a message body or an external payload. The
audit summary carries ids, the kind/provider, the outcome and the duration — never a value.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Final
from urllib.parse import urlencode, urlsplit, urlunsplit
from uuid import UUID, uuid4

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.calling_window import IST
from whyb_shared.spoken_style import SpokenDates, spoken_dates

from apps.api.actions import calendar as gcal
from apps.api.actions import crm, oauth
from apps.api.actions import payment_links as rzp
from apps.api.actions import sheets as gsheets
from apps.api.actions import whatsapp as wa
from apps.api.actions.credentials import (
    CredentialUnusableError,
    ResolvedCredential,
    resolve_credential,
    rotate_credential,
)
from apps.api.actions.schema import (
    BOOKING_DAYS,
    CalendarConfig,
    CallerLookupConfig,
    CrmConfig,
    CustomApiConfig,
    ParamSpec,
    PaymentLinkConfig,
    PreparedRequest,
    SheetsConfig,
    WhatsAppConfig,
    lead_field_key,
)
from apps.api.actions.service import LoadedTool
from apps.api.compliance.trial_access import restricting_trial
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import enqueue
from apps.api.core.redis import get_redis, release_lease
from apps.api.integrations.egress_guard import (
    EgressRefusedError,
    assert_public_http_url,
    egress_client,
    read_capped,
)
from apps.workers.redaction import redact

log = get_logger(__name__)

# The ARQ job that appends the audit row. Spelled here (with the enqueuer) rather than
# imported from the worker, following `integrations.service.OUTBOUND_WEBHOOK_JOB`. Asserted
# equal to `apps.workers.action_audit.ACTION_AUDIT_JOB` by a test.
ACTION_AUDIT_JOB = "record_action_invocation"

#: One external request. Inside a call the outer `in_call.IN_CALL_BUDGET_S` (6 s) still caps a
#: request plus a token refresh, so a second slow request is cut short there.
REQUEST_TIMEOUT_S: Final = 4.0
#: The most of an external response we read before parsing it.
MAX_RESPONSE_BYTES: Final = 64 * 1024
#: The most of a Google Sheet. `MAX_RESPONSE_BYTES` cut a sheet of a few hundred rows in half,
#: and half a JSON answer reads as an empty sheet.
MAX_SHEET_BYTES: Final = 4 * 1024 * 1024
#: Wall-clock ceiling on ONE request, connect to last byte. `REQUEST_TIMEOUT_S` is httpx's
#: per-phase timeout, which a server dripping one byte every few seconds never trips; the
#: Test button and the background/after-call runs pass no `budget_s`, so without this a
#: client's endpoint could hold an API request (and its DB session) open for hours.
SEND_DEADLINE_S: Final = 3 * REQUEST_TIMEOUT_S
#: The most answer text handed to the model: what the voice platform reads (~4,000).
MAX_ANSWER_CHARS: Final = 4000
#: How many free slots a calendar check offers.
FREE_SLOTS_OFFERED: Final = 3


#: Outcomes where the request may have left us and no answer came back: the other side may
#: have done it. Saying "nothing was done", or sending it again, would then be wrong.
UNANSWERED: Final = frozenset(
    {"timeout", "ReadTimeout", "WriteTimeout", "ReadError", "WriteError", "RemoteProtocolError"}
)


def may_have_acted(tool: LoadedTool, status: str) -> bool:
    """Did this run end without an answer, on an action a repeat would do a second time: a
    message, a payment link, a booking, a POST to the client's own system? A CRM record and a
    sheet row are keyed on the caller or the call, and a lookup changes nothing."""
    if status not in UNANSWERED:
        return False
    return (
        tool.kind in ("whatsapp", "payment_link")
        or (tool.kind == "calendar" and tool.config.get("operation") == "book")
        or (tool.kind == "custom_api" and tool.config.get("method") == "POST")
    )


@dataclass(frozen=True, slots=True)
class CallFacts:
    """What we know about the call an action runs on, from OUR records — never the model."""

    #: The engine's call id (or our calls.id on a test). Ids only; safe to audit.
    call_ref: str | None
    #: The other party on the line, E.164.
    caller_e164: str | None
    direction: str | None = None
    #: Our `calls.id`, when the call has a row. A spoken WhatsApp opt-in names it
    #: (`consent_ledger.call_id`), so a call without one cannot record a grant.
    call_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class ExecutionResult:
    """What an execution returns. `ok` is for our own accounting; `payload` is the JSON the
    model reads (already redacted and clipped); `status` is the outcome code the audit row
    and the spoken answer key on."""

    ok: bool
    payload: dict[str, Any]
    status: str


def _refused(status: str, **payload: Any) -> ExecutionResult:
    return ExecutionResult(ok=False, payload={"error": status, **payload}, status=status)


def resolve_values(params: list[dict[str, Any]], received: dict[str, Any]) -> dict[str, Any]:
    """The value of every binding by name: static from the spec, ai/lead_var from what was
    received. A missing value resolves to None and the field is dropped downstream rather
    than sent as the string "None"."""
    values: dict[str, Any] = {}
    for raw in params:
        spec = ParamSpec.model_validate(raw)
        if spec.source == "static":
            values[spec.name] = spec.value
        else:
            values[spec.name] = received.get(spec.name)
    return values


def lead_values(params: list[dict[str, Any]], call: CallFacts) -> dict[str, Any]:
    """`lead_var` bindings filled from our record of the call."""
    inbound = call.direction != "outbound"
    facts = {
        "caller_phone": call.caller_e164,
        "from_number": call.caller_e164 if inbound else None,
        "to_number": None if inbound else call.caller_e164,
        "call_sid": call.call_ref,
    }
    out: dict[str, Any] = {}
    for raw in params:
        spec = ParamSpec.model_validate(raw)
        if spec.source == "lead_var" and spec.lead_var in facts:
            out[spec.name] = facts.get(spec.lead_var)
    return out


#: The details this agent captured about this caller on earlier calls. `leads` is unique on
#: (tenant_id, phone_e164, agent_id) and RLS scopes the tenant, so this is one row or none.
_LEAD_DATA_SQL = (
    "SELECT data FROM leads WHERE agent_id = :aid AND phone_e164 = :phone "
    "AND deleted_at IS NULL LIMIT 1"
)


async def captured_values(
    session: AsyncSession, *, tool: LoadedTool, call: CallFacts
) -> dict[str, Any]:
    """`field:<key>` bindings filled from what the agent has already captured about the caller
    (`leads.data`). A caller the agent has never captured anything for, or a detail it did not
    get, resolves to None and the field is dropped downstream. No query when the action binds
    no captured detail, so an ordinary in-call action pays nothing for this."""
    wanted = {
        spec.name: key
        for spec in (ParamSpec.model_validate(raw) for raw in tool.params)
        if spec.source == "lead_var" and (key := lead_field_key(spec.lead_var)) is not None
    }
    if not wanted:
        return {}
    data: Any = None
    if call.caller_e164:
        data = (
            await session.execute(
                text(_LEAD_DATA_SQL), {"aid": tool.agent_id, "phone": call.caller_e164}
            )
        ).scalar_one_or_none()
    stored: dict[str, Any] = data if isinstance(data, dict) else {}
    return {name: stored.get(key) for name, key in wanted.items()}


def _stringify(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def for_model(value: Any) -> Any:
    """Redact every string the model will read (phones, emails, cards, OTPs, …), recursively,
    then bound the whole answer. Names and ordinary words pass untouched."""
    if isinstance(value, str):
        return redact(value).text
    if isinstance(value, dict):
        return {str(k): for_model(v) for k, v in value.items()}
    if isinstance(value, list):
        return [for_model(v) for v in value]
    return value


def _bounded(payload: dict[str, Any]) -> dict[str, Any]:
    redacted = for_model(payload)
    encoded = json.dumps(redacted, ensure_ascii=False, default=str)
    if len(encoded) <= MAX_ANSWER_CHARS:
        return dict(redacted)
    return {"truncated": True, "text": encoded[:MAX_ANSWER_CHARS]}


async def _send(
    request: PreparedRequest, *, client: httpx.AsyncClient, max_bytes: int = MAX_RESPONSE_BYTES
) -> httpx.Response:
    """Put one `PreparedRequest` on the wire after vetting its host, reading at most
    `max_bytes` of the answer. Never follows a redirect."""
    vetted = await assert_public_http_url(request.url, field="url")
    req = client.build_request(
        request.method,
        vetted.url,
        headers=request.headers or None,
        json=request.json_body,
        data=request.form_body,
        timeout=REQUEST_TIMEOUT_S,
    )
    capped = await read_capped(client, req, max_bytes=max_bytes, deadline_s=SEND_DEADLINE_S)
    if capped.response.status_code == 401:
        _forget_access_token(request.headers or {})
    return capped.response


async def send_prepared(request: PreparedRequest, *, client: httpx.AsyncClient) -> httpx.Response:
    """`_send` for a caller outside this module (the leads screen's WhatsApp follow-up,
    `crm/swipe.py`), so there is one way a prepared vendor request reaches the wire."""
    return await _send(request, client=client)


def _with_query(url: str, query: dict[str, str]) -> str:
    """`url` with `query` added to whatever query string the client already put in it."""
    if not query:
        return url
    parts = urlsplit(url)
    joined = "&".join(q for q in (parts.query, urlencode(query)) if q)
    return urlunsplit(parts._replace(query=joined))


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _ok(response: httpx.Response) -> bool:
    return 200 <= response.status_code < 300


async def execute_action(
    session: AsyncSession,
    *,
    tool: LoadedTool,
    received: dict[str, Any],
    source: str,
    client: httpx.AsyncClient | None = None,
    audit: bool = True,
    call: CallFacts | None = None,
    budget_s: float | None = None,
    spoken: wa.SpokenConsent | None = None,
) -> ExecutionResult:
    """Run one action end to end and return the result for the model.

    `received` holds AI-extracted arguments keyed by param name; `call` is our record of the
    call (its `lead_var` values win over anything received). `source` is `in_call` /
    `background` / `after_call` / `test` for the audit trail. Raises nothing for an ordinary
    failure — a refusal is an `ExecutionResult` the agent can relay rather than an exception
    that would surface to the caller as dead air.
    """
    started = time.monotonic()
    facts = call or CallFacts(call_ref=None, caller_e164=None)
    # With a call in hand its values are the only ones a call variable may take; without
    # one (a caller that supplies its own, such as a unit of the executor) `received` is used.
    merged = {**received, **lead_values(tool.params, call)} if call is not None else received
    if call is not None:
        captured = await captured_values(session, tool=tool, call=call)
        if source == "test":
            # The Test button's caller is the business's own number, which usually has no
            # lead: the sample value typed for the detail stands in unless one was captured.
            captured = {k: v for k, v in captured.items() if v is not None}
        merged = {**merged, **captured}
    owns = client is None
    http = client or egress_client(timeout=REQUEST_TIMEOUT_S, follow_redirects=False)
    try:
        if budget_s is None:
            result = await _dispatch(
                session, tool=tool, received=merged, call=facts, client=http, spoken=spoken
            )
        else:
            async with asyncio.timeout(budget_s):
                result = await _dispatch(
                    session, tool=tool, received=merged, call=facts, client=http, spoken=spoken
                )
    except TimeoutError:
        result = _refused("timeout")
    except EgressRefusedError as exc:
        result = _refused(exc.code)
    except CredentialUnusableError:
        result = _refused("credential_unusable")
    except TokenRefreshUnavailableError as exc:
        # Not `auth_failed`: that one asks the client to reconnect. This is retried
        # (`workers/client_actions._transient`) and the connection is left alone.
        result = _refused("auth_unavailable", status_code=exc.status_code)
    except ProblemError as exc:
        # A refusal of ours mid-action (the platform's sign-in app was removed, a builder
        # refused a config): an answer the agent can say, never a 500 on a live call.
        result = _refused(exc.code)
    except httpx.HTTPError as exc:
        # The error TYPE is safe to surface; the URL/body never are (hard rule 6).
        result = ExecutionResult(
            ok=False, payload={"error": "unreachable"}, status=type(exc).__name__
        )
    finally:
        if owns:
            await http.aclose()
    result = ExecutionResult(ok=result.ok, payload=_bounded(result.payload), status=result.status)

    if audit:
        # DEFERRED so this path writes no DB row (hard rule 3). Ids and outcome only.
        await enqueue(
            ACTION_AUDIT_JOB,
            {
                "tenant_id": str(tool.tenant_id),
                "agent_id": str(tool.agent_id),
                "tool_id": str(tool.id),
                "kind": tool.kind,
                "provider": tool.provider or "",
                "status": result.status,
                "source": source,
                "call_ref": facts.call_ref or "",
                "duration_ms": int((time.monotonic() - started) * 1000),
            },
        )
    return result


async def _dispatch(
    session: AsyncSession,
    *,
    tool: LoadedTool,
    received: dict[str, Any],
    call: CallFacts,
    client: httpx.AsyncClient,
    spoken: wa.SpokenConsent | None = None,
) -> ExecutionResult:
    values = resolve_values(tool.params, received)
    if tool.kind == "custom_api":
        return await _run_custom_api(session, tool=tool, values=values, client=client)
    if tool.kind == "whatsapp":
        return await _run_whatsapp(
            session, tool=tool, values=values, client=client, call=call, spoken=spoken
        )
    if tool.kind == "calendar":
        return await _run_calendar(session, tool=tool, values=values, client=client, call=call)
    if tool.kind == "sheets":
        return await _run_sheets(session, tool=tool, values=values, client=client, call=call)
    if tool.kind == "payment_link":
        return await _run_payment_link(
            session, tool=tool, values=values, client=client, call=call, spoken=spoken
        )
    if tool.kind == "crm":
        return await _run_crm(session, tool=tool, values=values, client=client, call=call)
    if tool.kind == "caller_lookup":
        return await _run_caller_lookup(session, tool=tool, client=client, call=call)
    return _refused("misconfigured")


async def _credential(
    session: AsyncSession, tool: LoadedTool, credential_id: UUID | None = None
) -> ResolvedCredential | None:
    cid = credential_id or tool.credential_id
    if cid is None:
        return None
    return await resolve_credential(session, tenant_id=tool.tenant_id, credential_id=cid)


# --- OAuth access tokens ---------------------------------------------------------------

#: Access tokens minted from a stored refresh token, keyed by (credential id, version): a
#: rotation bumps the version and so never reuses a token from the old grant. Process-local
#: and short-lived; the refresh token stays the only durable credential.
_ACCESS: dict[tuple[str, int], tuple[str, float, dict[str, Any]]] = {}
_ACCESS_SKEW_S: Final = 60.0


def reset_access_cache() -> None:
    _ACCESS.clear()


def _forget_access_token(headers: dict[str, str]) -> None:
    """Drop a cached access token the provider has just refused. Without this a token revoked
    before its expiry is sent, and refused, until the cache times it out (up to an hour), and
    no run refreshes to learn whether the connection itself still holds."""
    scheme, _, token = (headers.get("Authorization") or "").partition(" ")
    if not token or scheme not in ("Bearer", "Zoho-oauthtoken"):
        return
    for key in [key for key, held in _ACCESS.items() if held[0] == token]:
        del _ACCESS[key]


#: How long a booking may hold its calendar between reading it free and writing the event:
#: longer than those requests together, short enough that a crashed holder frees it.
CALENDAR_LEASE_S: Final = 15
#: How long a booking waits for another booking on the same calendar: inside the in-call
#: budget, with room left for the requests themselves.
CALENDAR_LEASE_WAIT_S: Final = 2.0
#: How long a sheet save holds the call's row: one save is at most four requests.
SHEET_LEASE_S: Final = 60
_LEASE_POLL_S: Final = 0.2


@asynccontextmanager
async def _lease(name: str, *, ttl_s: int, wait_s: float = 0.0) -> AsyncIterator[bool | None]:
    """Hold `name` across processes while the body runs: True when held, False when another
    holder kept it past `wait_s`, None when Redis could not say, in which case the body runs
    unguarded rather than every action being refused while Redis is down."""
    key = f"actions:lease:{hashlib.sha256(name.encode()).hexdigest()}"
    token = secrets.token_hex(16)
    deadline = time.monotonic() + wait_s
    held: bool | None = False
    while True:
        try:
            if await get_redis().set(key, token, nx=True, ex=ttl_s):
                held = True
                break
        except Exception as exc:
            log.warning("action_lease_unavailable", extra={"error": type(exc).__name__})
            held = None
            break
        if time.monotonic() >= deadline:
            break
        await asyncio.sleep(_LEASE_POLL_S)
    try:
        yield held
    finally:
        if held:
            try:
                await release_lease(get_redis(), key, token)
            except Exception as exc:
                log.warning("action_lease_not_released", extra={"error": type(exc).__name__})


class TokenRefreshUnavailableError(Exception):
    """The OAuth token endpoint answered 429 or 5xx: try again later, not reconnect."""

    def __init__(self, status_code: int) -> None:
        super().__init__(f"token endpoint answered {status_code}")
        self.status_code = status_code


#: The extras key under which `_access_token` hands back a refresh token the vendor replaced
#: ours with. Never cached: the caller that can write the credential keeps it.
ROTATED_REFRESH: Final = "rotated_refresh_token"


async def _access_token(
    cred: ResolvedCredential,
    *,
    credential_id: UUID,
    client: httpx.AsyncClient,
    force: bool = False,
) -> tuple[str, dict[str, Any]] | None:
    """(access token, token response extras such as Zoho's `api_domain`), or None when the
    grant is gone. `force` skips the cache: the vendor refused the cached token."""
    key = (str(credential_id), cred.version)
    now = time.monotonic()
    cached = None if force else _ACCESS.get(key)
    if cached is not None and cached[1] > now:
        return cached[0], cached[2]
    if cred.kind not in oauth.OAUTH_KINDS:
        return None
    kind: oauth.OAuthKind = cred.kind
    accounts = cred.non_secret.get("accounts_server")
    request = oauth.refresh_request(
        kind,
        refresh_token=cred.secret,
        accounts_server=accounts if isinstance(accounts, str) else None,
    )
    response = await _send(request, client=client)
    body = _json(response)
    outcome = oauth.refresh_outcome(response.status_code, body)
    if outcome == "busy":
        # The provider's token endpoint is busy or broken, which says nothing about the
        # grant: telling the client to reconnect would be wrong, so this is a retryable
        # outcome rather than the `None` that means the connection lapsed. A busy answer
        # that came as a 200 is reported as 429 so the retry ladder treats it as one.
        log.info(
            "action_token_refresh_unavailable",
            extra={"kind": kind, "status": response.status_code},
        )
        raise TokenRefreshUnavailableError(
            response.status_code if response.status_code != 200 else 429
        )
    if outcome == "refused" or not isinstance(body, dict):
        _ACCESS.pop(key, None)
        log.info(
            "action_token_refresh_refused", extra={"kind": kind, "status": response.status_code}
        )
        return None
    token = str(body.get("access_token"))
    try:
        ttl = float(body.get("expires_in") or 1800)
    except (TypeError, ValueError):
        ttl = 1800.0
    extras = {"api_domain": body.get("api_domain") or cred.non_secret.get("api_domain")}
    _ACCESS[key] = (token, now + max(ttl - _ACCESS_SKEW_S, 0.0), extras)
    renewed = body.get("refresh_token")
    if isinstance(renewed, str) and renewed and renewed != cred.secret:
        return token, {**extras, ROTATED_REFRESH: renewed}
    return token, extras


async def access_token_for(
    cred: ResolvedCredential,
    *,
    credential_id: UUID,
    client: httpx.AsyncClient,
    raise_unavailable: bool = False,
) -> str | None:
    """A live access token for a stored OAuth connection, or None when there is none.

    None also covers a busy token endpoint, for the callers outside an action (the sheet
    delivery treats None as transient already); actions read `_access_token` directly so
    they can tell the two apart."""
    try:
        access = await _access_token(cred, credential_id=credential_id, client=client)
    except TokenRefreshUnavailableError:
        if raise_unavailable:
            raise
        return None
    return access[0] if access is not None else None


# --------------------------------------------------------------- custom API ----


async def _run_custom_api(
    session: AsyncSession, *, tool: LoadedTool, values: dict[str, Any], client: httpx.AsyncClient
) -> ExecutionResult:
    config = CustomApiConfig.model_validate(tool.config)
    headers = {
        f.key: _stringify(values.get(f.param))
        for f in config.headers
        if values.get(f.param) is not None
    }
    query = {
        f.key: _stringify(values.get(f.param))
        for f in config.query
        if values.get(f.param) is not None
    }
    # Auth from the saved credential — never a static param (see `CustomApiConfig`).
    if tool.credential_id is not None:
        cred = await _credential(session, tool)
        if cred is None:
            return _refused("no_credential")
        headers[config.auth_header] = f"{config.auth_scheme}{cred.secret}"
    body: dict[str, Any] | None = None
    if config.method == "POST":
        body = {f.key: values.get(f.param) for f in config.body if values.get(f.param) is not None}
        headers.setdefault("Content-Type", "application/json")
    url = _with_query(config.url, query)
    response = await _send(
        PreparedRequest(method=config.method, url=url, headers=headers, json_body=body),
        client=client,
    )
    data = _json(response)
    payload: dict[str, Any] = (
        {"status_code": response.status_code, "data": data}
        if data is not None
        else {"status_code": response.status_code, "body": response.text[:MAX_ANSWER_CHARS]}
    )
    return ExecutionResult(ok=_ok(response), payload=payload, status=f"http_{response.status_code}")


# ----------------------------------------------------------------- whatsapp ----


async def _messaging_gate(
    session: AsyncSession,
    *,
    tool: LoadedTool,
    recipient: str,
    test_recipient: bool,
    spoken: wa.SpokenConsent | None,
) -> str | ExecutionResult:
    """The dispatch gate and the caller's consent (or their answer on this call): the
    normalized number, or the refusal the agent relays."""
    try:
        if test_recipient:
            return await wa.assert_business_contact_may_be_messaged(
                session, tenant_id=tool.tenant_id, agent_id=tool.agent_id, recipient_e164=recipient
            )
        return await wa.assert_recipient_may_be_messaged(
            session,
            tenant_id=tool.tenant_id,
            agent_id=tool.agent_id,
            recipient_e164=recipient,
            spoken=spoken,
        )
    except wa.WhatsAppBlockedError as exc:
        return ExecutionResult(ok=False, payload={"error": exc.code}, status="blocked")
    except wa.WhatsAppReaskLockedError as exc:
        return ExecutionResult(ok=False, payload={"error": exc.code}, status="reask_locked")
    except wa.WhatsAppNotOptedInError as exc:
        return ExecutionResult(ok=False, payload={"error": exc.code}, status="not_opted_in")
    except wa.WhatsAppConsentNotAskedError as exc:
        return ExecutionResult(ok=False, payload={"error": exc.code}, status="consent_not_asked")
    except wa.WhatsAppCallerDeclinedError as exc:
        return ExecutionResult(ok=False, payload={"error": exc.code}, status="caller_declined")


#: The detail keys an agent may have captured as the caller's name, in the order tried. The
#: core lead fields name it `name`; older schemas used the other two.
_NAME_KEYS: Final = ("name", "caller_name", "full_name")


async def _recipient_name(
    session: AsyncSession, *, tool: LoadedTool, phone_e164: str
) -> str | None:
    """The caller's name as this agent captured it, letters and spaces only, or None."""
    data = (
        await session.execute(text(_LEAD_DATA_SQL), {"aid": tool.agent_id, "phone": phone_e164})
    ).scalar_one_or_none()
    if not isinstance(data, dict):
        return None
    for key in _NAME_KEYS:
        value = data.get(key)
        if isinstance(value, str):
            cleaned = " ".join("".join(c for c in value if c.isalpha() or c.isspace()).split())
            if cleaned:
                return cleaned[:60]
    return None


async def _note_refused_meta_token(
    session: AsyncSession, *, credential_id: UUID, response: httpx.Response
) -> None:
    """A WhatsApp connected through Meta whose token Meta refused asks its owner to reconnect
    now, rather than at the next set-up step. A key pasted by hand has no account to mark."""
    from apps.api.whatsapp import graph, token_health

    try:
        body: Any = response.json()
    except ValueError:
        body = None
    if graph.token_refused(response.status_code, body):
        await token_health.mark_token_invalid_for_credential(
            session, credential_id=credential_id, cause="send"
        )


async def _send_template(
    session: AsyncSession,
    *,
    tool: LoadedTool,
    provider: str | None,
    credential_id: UUID | None,
    config: WhatsAppConfig,
    recipient: str,
    header_value: str | None,
    body_values: list[str],
    client: httpx.AsyncClient,
    test_recipient: bool = False,
    spoken: wa.SpokenConsent | None = None,
) -> ExecutionResult:
    """The one WhatsApp send: the dispatch gate and the caller's messaging consent, then the
    provider's template request. Used by WhatsApp actions and by payment links."""
    gate = await _messaging_gate(
        session, tool=tool, recipient=recipient, test_recipient=test_recipient, spoken=spoken
    )
    if isinstance(gate, ExecutionResult):
        return gate
    normalized = gate
    if provider == "custom":
        return _refused("misconfigured")
    cred = await _credential(session, tool, credential_id)
    if cred is None:
        return _refused("no_credential")
    if provider == "aisensy":
        request = wa.build_aisensy(
            config,
            api_key=cred.secret,
            recipient_e164=normalized,
            body_values=body_values,
            recipient_name=await _recipient_name(session, tool=tool, phone_e164=normalized),
        )
    elif provider == "meta_cloud":
        connected = cred.non_secret.get("phone_number_id")
        request = wa.build_meta_cloud(
            config,
            access_token=cred.secret,
            recipient_e164=normalized,
            header_value=header_value,
            body_values=body_values,
            connected_number_id=connected if isinstance(connected, str) else None,
        )
    elif provider == "interakt":
        request = wa.build_interakt(
            config,
            api_key=cred.secret,
            recipient_e164=normalized,
            header_value=header_value,
            body_values=body_values,
        )
    else:
        return _refused("misconfigured")
    response = await _send(request, client=client)
    if _ok(response):
        return ExecutionResult(ok=True, payload={"status": "sent"}, status="delivered")
    if provider == "meta_cloud" and credential_id is not None:
        await _note_refused_meta_token(session, credential_id=credential_id, response=response)
    return ExecutionResult(
        ok=False,
        payload={"error": "send_failed", "status_code": response.status_code},
        status=f"http_{response.status_code}",
    )


async def _run_whatsapp(
    session: AsyncSession,
    *,
    tool: LoadedTool,
    values: dict[str, Any],
    client: httpx.AsyncClient,
    call: CallFacts,
    spoken: wa.SpokenConsent | None = None,
) -> ExecutionResult:
    config = WhatsAppConfig.model_validate(tool.config)
    recipient = values.get(config.recipient_param)
    if not recipient:
        return _refused("no_recipient")
    # Template variables are positional ({{1}}, {{2}}...): sending without one would move
    # every later value into its slot. Refused with the names, so the model can ask for them.
    template_bindings = ([config.header_param] if config.header_param else []) + list(
        config.body_params
    )
    # A blank counts as missing: a template sent with an empty variable is refused by the
    # provider for good, where a refusal here lets the model ask the caller.
    missing = [
        name
        for name in template_bindings
        if values.get(name) is None or not wa.template_text(_stringify(values[name]))
    ]
    if missing:
        return _refused("missing_template_value", missing=missing)
    return await _send_template(
        session,
        tool=tool,
        provider=tool.provider,
        credential_id=tool.credential_id,
        config=config,
        recipient=_stringify(recipient),
        header_value=_stringify(values[config.header_param]) if config.header_param else None,
        body_values=[_stringify(values[name]) for name in config.body_params],
        client=client,
        test_recipient=call.direction == "test",
        spoken=spoken,
    )


# ----------------------------------------------------------------- calendar ----


def _rfc3339(value: Any) -> datetime | None:
    """A model-supplied time as an aware instant, or None when it is not an ISO 8601 time.

    RFC 3339 §5.6 requires an offset and a model often omits it. A time with none is read
    as IST — the caller's own clock in this India-only product — rather than sent bare for
    Google to guess at or refuse.
    """
    try:
        parsed = datetime.fromisoformat(_stringify(value).strip())
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=IST)


def _busy(body: Any, calendar_id: str) -> list[tuple[datetime, datetime]] | None:
    """The busy intervals freeBusy answered, or None when it answered an error for the
    calendar (a calendar we cannot read is not a free one)."""
    entry = body.get("calendars", {}).get(calendar_id, {}) if isinstance(body, dict) else {}
    if not isinstance(entry, dict) or entry.get("errors"):
        return None
    out: list[tuple[datetime, datetime]] = []
    for row in entry.get("busy") or []:
        start, end = _rfc3339(row.get("start")), _rfc3339(row.get("end"))
        if start is not None and end is not None:
            out.append((start, end))
    return out


def _day_windows(config: CalendarConfig, day: date) -> list[tuple[datetime, datetime]]:
    """The per-day booking windows that cover any of `day`, as IST instants: the window that
    starts on `day` and the one from the day before that runs past midnight into it. A window
    closing at or before it opens ends the next day (`agents/business_hours`)."""
    assert config.hours is not None
    windows: list[tuple[datetime, datetime]] = []
    for starts_on in (day - timedelta(days=1), day):
        window = config.hours.get(BOOKING_DAYS[starts_on.weekday()])
        if window is None:
            continue
        opens = datetime.combine(starts_on, clock.fromisoformat(window.opens), IST)
        closes = datetime.combine(starts_on, clock.fromisoformat(window.closes), IST)
        if closes <= opens:
            closes += timedelta(days=1)
        windows.append((opens, closes))
    return windows


def within_booking_hours(config: CalendarConfig, start: datetime, end: datetime) -> bool:
    """Does `start` to `end` sit inside the business's booking hours and days, in India time?
    Under one window for every day (`opens`/`closes`), a booking that runs past midnight is
    never inside them; under per-day hours it must sit inside one day's window, which may."""
    local_start, local_end = start.astimezone(IST), end.astimezone(IST)
    if config.hours is not None:
        return any(
            opens <= local_start and local_end <= closes
            for opens, closes in _day_windows(config, local_start.date())
        )
    if config.open_days is not None and local_start.isoweekday() not in config.open_days:
        return False
    if config.opens is None or config.closes is None:
        return True
    if local_end.date() != local_start.date():
        return False
    return (
        local_start.strftime("%H:%M") >= config.opens
        and local_end.strftime("%H:%M") <= config.closes
    )


def _per_day_text(config: CalendarConfig, words: SpokenDates) -> str:
    """Per-day hours, days that share a window said together in week order."""
    assert config.hours is not None
    groups: dict[tuple[str, str], list[str]] = {}
    for index, key in enumerate(BOOKING_DAYS):
        window = config.hours.get(key)
        if window is not None:
            groups.setdefault((window.opens, window.closes), []).append(words.weekdays[index])
    parts = [
        words.say("day_all_day", days=words.list_separator.join(days))
        if opens == closes
        else words.say(
            "day_hours", days=words.list_separator.join(days), opens=opens, closes=closes
        )
        for (opens, closes), days in groups.items()
    ]
    return words.say("week_hours", list=words.group_separator.join(parts))


def booking_hours_text(config: CalendarConfig, language: str | None = None) -> str:
    """The hours as the agent should say them, in the call's language where its words are
    written (`spoken_style.spoken_dates`), else English: `from 09:00 to 18:00 India time, on
    Monday, ...`, or per day when the action keeps per-day hours."""
    words = spoken_dates(language)
    if config.hours is not None:
        return _per_day_text(config, words)
    hours = (
        words.say("window", opens=config.opens, closes=config.closes)
        if config.opens and config.closes
        else words.say("any_time")
    )
    if config.open_days is None or len(config.open_days) == 7:
        return words.say("every_day", hours=hours)
    days = words.list_separator.join(words.weekdays[d - 1] for d in sorted(config.open_days))
    return words.say("on_days", hours=hours, days=days)


def free_slots(
    *,
    window_start: datetime,
    window_end: datetime,
    minutes: int,
    busy: list[tuple[datetime, datetime]],
    allowed: Callable[[datetime, datetime], bool] | None = None,
) -> list[datetime]:
    """Slot starts of `minutes` inside the window that overlap no busy interval (busy end is
    exclusive, as freeBusy says) and that `allowed` accepts, stepping by the slot length."""
    step = timedelta(minutes=minutes)
    slots: list[datetime] = []
    at = window_start
    while at + step <= window_end and len(slots) < FREE_SLOTS_OFFERED:
        free = all(not (at < end and at + step > start) for start, end in busy)
        if free and (allowed is None or allowed(at, at + step)):
            slots.append(at)
        at += step
    return slots


def spoken_time(at: datetime, language: str | None = None) -> str:
    """`Tuesday 14 October, 4:00 PM` in India time, in the call's language where its words
    are written (`spoken_style.spoken_dates`), else English — read aloud exactly as written.
    Names come from the data, not `strftime`, whose words are the process locale's."""
    local = at.astimezone(IST)
    words = spoken_dates(language)
    return words.say(
        "moment",
        weekday=words.weekdays[local.weekday()],
        day=local.day,
        month=words.months[local.month - 1],
        hour=local.hour % 12 or 12,
        minute=f"{local.minute:02d}",
        meridiem=words.meridiem[local.hour >= 12],
    )


async def _agent_language(session: AsyncSession, agent_id: UUID) -> str | None:
    """The agent's primary language: the language its calls are answered in."""
    found = (
        await session.execute(
            text("SELECT language_primary FROM agents WHERE id = :id"), {"id": agent_id}
        )
    ).scalar()
    return str(found) if found else None


async def _run_calendar(
    session: AsyncSession,
    *,
    tool: LoadedTool,
    values: dict[str, Any],
    client: httpx.AsyncClient,
    call: CallFacts,
) -> ExecutionResult:
    config = CalendarConfig.model_validate(tool.config)
    raw_start = values.get(config.start_param) if config.start_param else None
    if not raw_start:
        return _refused("no_start_time")
    raw_end = values.get(config.end_param) if config.end_param else None
    if config.operation == "check" and not raw_end:
        # Not defaulted to the start: a window from a time to itself contains nothing, so
        # no calendar is busy in it and the answer would be "available" for a taken slot.
        return _refused("no_end_time")
    minutes = config.duration_min or 30
    start_at = _rfc3339(raw_start)
    end_at = (
        _rfc3339(raw_end)
        if raw_end
        else (start_at + timedelta(minutes=minutes) if start_at else None)
    )
    if start_at is None or end_at is None or end_at <= start_at:
        return _refused("unreadable_time")
    if start_at < datetime.now(UTC) - timedelta(minutes=5):
        return _refused("time_in_past")
    # Refused before the calendar is asked: a time the business does not take bookings at
    # is not bookable however free the diary is.
    language = await _agent_language(session, tool.agent_id)
    if config.operation == "book" and not within_booking_hours(config, start_at, end_at):
        return _refused("outside_hours", hours=booking_hours_text(config, language))

    cred = await _credential(session, tool)
    if cred is None:
        return _refused("no_credential")
    access = await _access_token(cred, credential_id=tool.credential_id, client=client)  # type: ignore[arg-type]
    if access is None:
        return _refused("auth_failed")
    token = access[0]

    if config.operation == "book":
        # One booking of a calendar at a time, across every call: two callers asking for the
        # same slot at once would otherwise both read it free and both be booked into it.
        async with _lease(
            f"calendar:{tool.tenant_id}:{config.calendar_id}",
            ttl_s=CALENDAR_LEASE_S,
            wait_s=CALENDAR_LEASE_WAIT_S,
        ) as held:
            if held is False:
                return _refused("calendar_busy")
            return await _book(
                config,
                tool=tool,
                values=values,
                client=client,
                call=call,
                token=token,
                start_at=start_at,
                end_at=end_at,
                language=language,
            )

    busy = await _read_busy(config, client=client, token=token, start_at=start_at, end_at=end_at)
    if isinstance(busy, ExecutionResult):
        return busy
    slots = free_slots(
        window_start=start_at,
        window_end=end_at,
        minutes=minutes,
        busy=busy,
        allowed=lambda start, end: within_booking_hours(config, start, end),
    )
    return ExecutionResult(
        ok=True,
        payload={
            "available": bool(slots) and slots[0] == start_at,
            "booking_hours": booking_hours_text(config, language),
            "free_slots": [
                {"start": s.astimezone(IST).isoformat(), "say": spoken_time(s, language)}
                for s in slots
            ],
        },
        status="checked",
    )


async def _read_busy(
    config: CalendarConfig,
    *,
    client: httpx.AsyncClient,
    token: str,
    start_at: datetime,
    end_at: datetime,
) -> list[tuple[datetime, datetime]] | ExecutionResult:
    response = await _send(
        gcal.build_freebusy(
            calendar_id=config.calendar_id,
            time_min=start_at.isoformat(),
            time_max=end_at.isoformat(),
            access_token=token,
        ),
        client=client,
    )
    busy = _busy(_json(response), config.calendar_id) if response.status_code == 200 else None
    if busy is None:
        return _refused("calendar_error", status_code=response.status_code)
    return busy


async def _booked_already(
    config: CalendarConfig, *, event_id: str, client: httpx.AsyncClient, token: str
) -> bool:
    """Is the event this call's booking is created under already in the calendar?"""
    response = await _send(
        gcal.build_get_event(calendar_id=config.calendar_id, event_id=event_id, access_token=token),
        client=client,
    )
    body = _json(response) if response.status_code == 200 else None
    return isinstance(body, dict) and body.get("status") != "cancelled"


async def _book(
    config: CalendarConfig,
    *,
    tool: LoadedTool,
    values: dict[str, Any],
    client: httpx.AsyncClient,
    call: CallFacts,
    token: str,
    start_at: datetime,
    end_at: datetime,
    language: str | None,
) -> ExecutionResult:
    """Book the slot if the diary has it free at this moment, not when the caller asked.

    Without a call (the Test button off a call) Google names the event; on a call it is named
    by `gcal.booking_event_id`, so asking again finds the booking already made."""
    event_id = (
        gcal.booking_event_id(tool.id, call.call_ref, start_at, end_at) if call.call_ref else None
    )
    booked = ExecutionResult(
        ok=True,
        payload={
            "status": "booked",
            "event_id": event_id or "",
            "say": spoken_time(start_at, language),
        },
        status="booked",
    )
    busy = await _read_busy(config, client=client, token=token, start_at=start_at, end_at=end_at)
    if isinstance(busy, ExecutionResult):
        return busy
    if any(start_at < end and end_at > start for start, end in busy):
        # The slot may be busy with this very booking, made by an earlier ask on this call.
        if event_id and await _booked_already(
            config, event_id=event_id, client=client, token=token
        ):
            return booked
        return ExecutionResult(
            ok=False, payload={"error": "slot_taken", "available": False}, status="slot_taken"
        )
    summary = (
        _stringify(values.get(config.summary_param))
        if config.summary_param and values.get(config.summary_param)
        else "Booking"
    )
    description = "Booked on a phone call by your WHYB Voice agent."
    if call.caller_e164:
        description += f" Caller: {call.caller_e164}"
    response = await _send(
        gcal.build_book(
            calendar_id=config.calendar_id,
            start=start_at.isoformat(),
            end=end_at.isoformat(),
            summary=summary[:200],
            description=description,
            access_token=token,
            event_id=event_id,
        ),
        client=client,
    )
    if response.status_code == 409 and event_id:
        # Our id is taken: the event exists unless it was made and then deleted.
        if await _booked_already(config, event_id=event_id, client=client, token=token):
            return booked
        return _refused("booking_failed", status_code=response.status_code)
    if not _ok(response):
        return _refused("booking_failed", status_code=response.status_code)
    body = _json(response)
    made = str(body.get("id") or "") if isinstance(body, dict) else ""
    return ExecutionResult(
        ok=True, payload={**booked.payload, "event_id": made or event_id or ""}, status="booked"
    )


# ------------------------------------------------------------------- sheets ----


def _header_index(headers: list[str], name: str) -> int | None:
    wanted = name.strip().casefold()
    for index, header in enumerate(headers):
        if header.strip().casefold() == wanted:
            return index
    return None


async def _sheets_token(
    session: AsyncSession, tool: LoadedTool, client: httpx.AsyncClient
) -> str | ExecutionResult:
    """The client's own Google Sheets access token, or the refusal the agent speaks."""
    cred = await _credential(session, tool)
    if cred is None or cred.kind != "google_sheets":
        return _refused("no_credential")
    access = await _access_token(cred, credential_id=tool.credential_id, client=client)  # type: ignore[arg-type]
    return access[0] if access is not None else _refused("auth_failed")


async def _run_sheets(
    session: AsyncSession,
    *,
    tool: LoadedTool,
    values: dict[str, Any],
    client: httpx.AsyncClient,
    call: CallFacts,
) -> ExecutionResult:
    config = SheetsConfig.model_validate(tool.config)
    token = await _sheets_token(session, tool, client)
    if not isinstance(token, str):
        return token
    if config.operation == "lookup":
        return await _sheet_lookup(
            spreadsheet_id=config.spreadsheet_id,
            worksheet=config.worksheet,
            match_header=config.match_header or "",
            return_headers=config.return_headers,
            token=token,
            client=client,
            call=call,
        )
    if not call.call_ref:
        return _refused("no_call")
    # One save of a call's row at a time: two at once (an in-call save and a repeat of it, or
    # the after-call save) would each find no row and each append one.
    async with _lease(
        f"sheet:{config.spreadsheet_id}:{config.worksheet}:{call.call_ref}", ttl_s=SHEET_LEASE_S
    ) as held:
        if held is False:
            return _refused("sheet_busy")
        return await _sheet_record(config, values=values, token=token, client=client, call=call)


def _sheet_failure(response: httpx.Response) -> ExecutionResult:
    if response.status_code in (403, 404):
        return _refused("sheet_not_shared", status_code=response.status_code)
    return _refused("sheet_error", status_code=response.status_code)


async def _sheet_record(
    config: SheetsConfig,
    *,
    values: dict[str, Any],
    token: str,
    client: httpx.AsyncClient,
    call: CallFacts,
) -> ExecutionResult:
    """One row per call: the headers we need are added to row 1 if missing, the call's row
    is found by our call column, and only our cells are written."""
    sheet_id, ws = config.spreadsheet_id, config.worksheet
    response = await _send(
        gsheets.read_range(spreadsheet_id=sheet_id, a1=f"{gsheets.a1_sheet(ws)}!1:1", token=token),
        client=client,
    )
    if response.status_code != 200:
        return _sheet_failure(response)
    rows = gsheets.rows_of(_json(response))
    headers = rows[0] if rows else []
    key_header = (
        gsheets.LEGACY_CALL_COLUMN_HEADER
        if _header_index(headers, gsheets.LEGACY_CALL_COLUMN_HEADER) is not None
        else gsheets.CALL_COLUMN_HEADER
    )
    wanted = [key_header, *(c.header for c in config.columns)]
    added = [h for h in wanted if _header_index(headers, h) is None]
    if added:
        start = len(headers)
        response = await _send(
            gsheets.write_cells(
                spreadsheet_id=sheet_id,
                cells=[(gsheets.cell(ws, start + i, 1), h) for i, h in enumerate(added)],
                token=token,
            ),
            client=client,
        )
        if not _ok(response):
            return _sheet_failure(response)
        headers = [*headers, *added]
    key_col = _header_index(headers, key_header)
    assert key_col is not None
    letter = gsheets.column_letter(key_col)
    response = await _send(
        gsheets.read_range(
            spreadsheet_id=sheet_id, a1=f"{gsheets.a1_sheet(ws)}!{letter}:{letter}", token=token
        ),
        client=client,
        max_bytes=MAX_SHEET_BYTES,
    )
    if response.status_code != 200:
        return _sheet_failure(response)
    body = _json(response)
    if body is None:
        # Past the cap the column is unreadable, and reading it as empty would append a
        # second row for a call that already has one.
        return _refused("sheet_too_large")
    keys = [row[0] if row else "" for row in gsheets.rows_of(body)]
    cells: dict[int, str] = {key_col: call.call_ref or ""}
    for column in config.columns:
        value = values.get(column.param)
        index = _header_index(headers, column.header)
        if value is not None and index is not None:
            cells[index] = _stringify(value)[:1000]
    if (call.call_ref or "") in keys:
        row_number = keys.index(call.call_ref or "") + 1
        response = await _send(
            gsheets.write_cells(
                spreadsheet_id=sheet_id,
                cells=[(gsheets.cell(ws, col, row_number), v) for col, v in cells.items()],
                token=token,
            ),
            client=client,
        )
        status = "row_updated"
    else:
        row = [""] * len(headers)
        for col, v in cells.items():
            row[col] = v
        response = await _send(
            gsheets.append_row(spreadsheet_id=sheet_id, worksheet=ws, row=row, token=token),
            client=client,
        )
        status = "row_added"
    if not _ok(response):
        return _sheet_failure(response)
    return ExecutionResult(ok=True, payload={"status": "saved"}, status=status)


async def _sheet_lookup(
    *,
    spreadsheet_id: str,
    worksheet: str,
    match_header: str,
    return_headers: list[str],
    token: str,
    client: httpx.AsyncClient,
    call: CallFacts,
) -> ExecutionResult:
    if not call.caller_e164:
        return _refused("no_caller_number")
    response = await _send(
        gsheets.read_range(
            spreadsheet_id=spreadsheet_id,
            a1=f"{gsheets.a1_sheet(worksheet)}!A1:ZZ{gsheets.LOOKUP_MAX_ROWS}",
            token=token,
        ),
        client=client,
        max_bytes=MAX_SHEET_BYTES,
    )
    if response.status_code != 200:
        return _sheet_failure(response)
    body = _json(response)
    if body is None:
        return _refused("sheet_too_large")
    rows = gsheets.rows_of(body)
    headers = rows[0] if rows else []
    column = _header_index(headers, match_header)
    if column is None:
        return _refused("sheet_column_missing")
    index = gsheets.find_row(rows, column=column, phone_e164=call.caller_e164)
    if index is None:
        return ExecutionResult(ok=True, payload={"found": False}, status="not_found")
    row = rows[index]
    details: dict[str, str] = {}
    for header in return_headers:
        at = _header_index(headers, header)
        if at is not None and at < len(row) and row[at].strip():
            details[header] = row[at][:500]
    return ExecutionResult(ok=True, payload={"found": True, "details": details}, status="found")


# ------------------------------------------------------------- payment link ----


def _amount(raw: Any) -> Decimal | None:
    if raw is None:
        return None
    cleaned = _stringify(raw).replace(",", "").replace("₹", "").replace("Rs.", "").replace("Rs", "")
    try:
        amount = Decimal(cleaned.strip())
    except InvalidOperation:
        return None
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if amount.is_finite() else None


async def _run_payment_link(
    session: AsyncSession,
    *,
    tool: LoadedTool,
    values: dict[str, Any],
    client: httpx.AsyncClient,
    call: CallFacts,
    spoken: wa.SpokenConsent | None = None,
) -> ExecutionResult:
    """Create the link on the client's Razorpay and send it to the caller on WhatsApp.

    The messaging gate runs BEFORE the link is created: a caller who said no, or was never
    asked, gets no link on the client's Razorpay either. The send below asks it again, and
    by then a yes given on this call is on file.
    """
    if await restricting_trial(session, tenant_id=tool.tenant_id) is not None:
        # D-700 with D-697: no money moves on a trial test call, not even a client's.
        return _refused("trial_payment_links")
    config = PaymentLinkConfig.model_validate(tool.config)
    if not call.caller_e164:
        return _refused("no_caller_number")
    gate = await _messaging_gate(
        session,
        tool=tool,
        recipient=call.caller_e164,
        test_recipient=call.direction == "test",
        spoken=spoken,
    )
    if isinstance(gate, ExecutionResult):
        return gate
    amount = config.fixed_amount_inr or _amount(values.get(config.amount_param or ""))
    if amount is None:
        return _refused("no_amount")
    if (
        not (config.min_amount_inr <= amount <= config.max_amount_inr)
        or rzp.paise(amount) < rzp.MIN_AMOUNT_PAISE
    ):
        return _refused(
            "amount_outside_rules",
            min_inr=str(config.min_amount_inr),
            max_inr=str(config.max_amount_inr),
        )
    cred = await _credential(session, tool)
    if cred is None:
        return _refused("no_credential")
    key_id = cred.non_secret.get("key_id")
    if not isinstance(key_id, str) or not key_id:
        return _refused("credential_unusable")
    # Unique per link on the client's Razorpay, also for two callers asking in one second.
    reference = f"cv-{uuid4().hex}"
    response = await _send(
        rzp.create_link(
            key_id=key_id,
            key_secret=cred.secret,
            amount_inr=amount,
            description=config.description,
            reference_id=reference,
            contact_e164=call.caller_e164,
            expire_minutes=config.expire_minutes,
        ),
        client=client,
    )
    body = _json(response)
    link = body.get("short_url") if isinstance(body, dict) else None
    if not _ok(response) or not isinstance(link, str) or not link.startswith("https://"):
        return _refused("link_not_created", status_code=response.status_code)
    message = config.message
    fills = {"link": link, "amount": f"{amount:.2f}", "description": config.description}
    sent = await _send_template(
        session,
        tool=tool,
        provider=message.provider,
        credential_id=message.credential_id,
        config=WhatsAppConfig(
            recipient_param="caller",
            template=message.template,
            language=message.language,
            phone_number_id=message.phone_number_id,
            country_code=message.country_code,
        ),
        recipient=call.caller_e164,
        header_value=None,
        body_values=[fills[name] for name in message.body_values],
        client=client,
        test_recipient=call.direction == "test",
    )
    if not sent.ok:
        # The link exists on the client's Razorpay and expires on its own; the caller was
        # not sent it, and the agent must not say they were.
        return ExecutionResult(
            ok=False,
            payload={"error": "link_not_sent", "reason": sent.status},
            status="link_not_sent",
        )
    return ExecutionResult(
        ok=True, payload={"status": "sent", "amount_inr": f"{amount:.2f}"}, status="link_sent"
    )


# ---------------------------------------------------------------------- crm ----


class _CrmLink:
    """One action's session with a client's CRM: the access token, and ONE renewal of it
    when the CRM refuses it mid-action (it expired early, or was revoked and re-granted
    since we cached it). A second refusal is the connection's, and is reported as one."""

    def __init__(
        self,
        cred: ResolvedCredential,
        *,
        credential_id: UUID,
        client: httpx.AsyncClient,
        token: str,
        extras: dict[str, Any],
    ) -> None:
        self.cred = cred
        self.credential_id = credential_id
        self.client = client
        self.token = token
        self.extras = extras
        self.renewed = False

    async def send(self, build: Callable[[str], PreparedRequest]) -> httpx.Response:
        response = await _send(build(self.token), client=self.client)
        if response.status_code != 401 or self.renewed:
            return response
        self.renewed = True
        access = await _access_token(
            self.cred, credential_id=self.credential_id, client=self.client, force=True
        )
        if access is None:
            return response
        self.token, self.extras = access
        return await _send(build(self.token), client=self.client)


async def _crm_access(
    session: AsyncSession, tool: LoadedTool, client: httpx.AsyncClient
) -> _CrmLink | ExecutionResult:
    if tool.credential_id is None:
        return _refused("no_credential")
    cred = await _credential(session, tool)
    if cred is None:
        return _refused("no_credential")
    access = await _access_token(cred, credential_id=tool.credential_id, client=client)
    if access is None:
        return _refused("auth_failed")
    token, extras = access
    rotated = extras.pop(ROTATED_REFRESH, None)
    if isinstance(rotated, str):
        await _keep_rotated_refresh(session, tool=tool, cred=cred, secret=rotated)
    return _CrmLink(
        cred, credential_id=tool.credential_id, client=client, token=token, extras=extras
    )


async def _keep_rotated_refresh(
    session: AsyncSession, *, tool: LoadedTool, cred: ResolvedCredential, secret: str
) -> None:
    """Keep the refresh token the vendor replaced ours with (RFC 6749 §6: the client MUST
    discard the old one). A concurrent run that already kept it wins the CAS, and this
    one's copy is the same grant, so a conflict is not an error."""
    assert tool.credential_id is not None
    try:
        await rotate_credential(
            session,
            tenant_id=tool.tenant_id,
            credential_id=tool.credential_id,
            secret=secret,
            expected_version=cred.version,
        )
    except ProblemError as exc:
        log.info(
            "action_refresh_token_not_kept",
            extra={"credential_id": str(tool.credential_id), "code": exc.code},
        )


def _crm_failure(response: httpx.Response, code: str) -> ExecutionResult:
    """A CRM answer that is not a success, as the outcome the client and the retry ladder
    read: a refused token or scope is the connection's (`auth_failed`, reconnect); a busy
    CRM is a 429 whatever status carried it, so the background job retries it."""
    if response.status_code in (401, 403):
        return _refused("auth_failed", status_code=response.status_code)
    if crm.zoho_busy(_json(response)):
        return _refused(code, status_code=429)
    return _refused(code, status_code=response.status_code)


async def _call_note(session: AsyncSession, call: CallFacts) -> tuple[str, datetime] | None:
    """The note an after-call push leaves on the record: when the call was and its summary,
    through the redaction every other surface carrying `calls.summary` uses. None during a
    call (no summary yet) or for a call without one."""
    if call.call_id is None:
        return None
    from apps.api.crm.service import redacted_summary

    row = (
        await session.execute(
            text("SELECT summary, COALESCE(started_at, created_at) FROM calls WHERE id = :id"),
            {"id": call.call_id},
        )
    ).first()
    summary = redacted_summary(row[0]) if row is not None else None
    if row is None or not summary or not summary.strip():
        return None
    at: datetime = row[1]
    heard = "Outgoing call" if call.direction == "outbound" else "Incoming call"
    when = at.astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")
    return f"{heard}, {when}\n\n{summary.strip()}", at


def _saved(action: str, note: str | None) -> ExecutionResult:
    payload: dict[str, Any] = {"status": "saved", "record": action}
    if note is not None:
        payload["note"] = note
    return ExecutionResult(ok=True, payload=payload, status="crm_saved")


async def _run_crm(
    session: AsyncSession,
    *,
    tool: LoadedTool,
    values: dict[str, Any],
    client: httpx.AsyncClient,
    call: CallFacts,
) -> ExecutionResult:
    """Find the caller by number, update the record found or add one, then note the call
    on it. A note that does not go on leaves the record saved: the outcome says so rather
    than failing a write the CRM already took."""
    config = CrmConfig.model_validate(tool.config)
    if not call.caller_e164:
        return _refused("no_caller_number")
    link = await _crm_access(session, tool, client)
    if isinstance(link, ExecutionResult):
        return link
    fields = {
        f.crm_field: _stringify(values[f.param])[:500]
        for f in config.fields
        if values.get(f.param) is not None
    }
    note = await _call_note(session, call)
    phone = call.caller_e164
    if tool.provider == "zoho":
        return await _zoho_push(link, module=config.module, phone=phone, fields=fields, note=note)
    return await _hubspot_push(link, phone=phone, fields=fields, note=note)


async def _zoho_push(
    link: _CrmLink,
    *,
    module: str,
    phone: str,
    fields: dict[str, str],
    note: tuple[str, datetime] | None,
) -> ExecutionResult:
    domain = crm.zoho_api_domain(link.extras.get("api_domain"))
    if domain is None:
        return _refused("credential_unusable")
    response = await link.send(
        lambda t: crm.zoho_search(api_domain=domain, token=t, module=module, phone_e164=phone)
    )
    if response.status_code not in (200, 204):
        return _crm_failure(response, "crm_error")
    records = crm.zoho_records(_json(response)) if response.status_code == 200 else []
    found = crm.zoho_latest(records)
    target = str(found.get("id") or "") if found is not None else ""
    written: str | None = target or None
    if target and fields:
        response = await link.send(
            lambda t: crm.zoho_update(
                api_domain=domain, token=t, module=module, record_id=target, record=fields
            )
        )
        written = crm.zoho_written_id(_json(response)) if _ok(response) else None
    elif not target:
        record = {"Last_Name": crm.UNNAMED_CALLER, **fields, "Phone": phone}
        response = await link.send(
            lambda t: crm.zoho_insert(api_domain=domain, token=t, module=module, record=record)
        )
        written = crm.zoho_written_id(_json(response)) if _ok(response) else None
    if written is None:
        return _crm_failure(response, "crm_error")
    action = "updated" if target else "created"
    if note is None:
        return _saved(action, None)
    record_id, (said, _at) = written, note
    response = await link.send(
        lambda t: crm.zoho_note(
            api_domain=domain, token=t, module=module, record_id=record_id, text=said
        )
    )
    added = _ok(response) and crm.zoho_written_id(_json(response)) is not None
    if not added:
        log.info("crm_note_not_added", extra={"provider": "zoho", "status": response.status_code})
    return _saved(action, "added" if added else "not_added")


async def _hubspot_push(
    link: _CrmLink, *, phone: str, fields: dict[str, str], note: tuple[str, datetime] | None
) -> ExecutionResult:
    response = await link.send(lambda t: crm.hubspot_search(token=t, phone_e164=phone))
    if response.status_code != 200:
        return _crm_failure(response, "crm_error")
    found = crm.hubspot_first_result(_json(response))
    target = str(found["id"]) if found is not None else ""
    written: str | None = target or None
    if target and fields:
        response = await link.send(
            lambda t: crm.hubspot_update(token=t, record_id=target, properties=fields)
        )
        written = crm.hubspot_written_id(_json(response)) if _ok(response) else None
    elif not target:
        properties = {**fields, "phone": phone}
        response = await link.send(lambda t: crm.hubspot_create(token=t, properties=properties))
        written = crm.hubspot_written_id(_json(response)) if _ok(response) else None
    if written is None:
        return _crm_failure(response, "crm_error")
    action = "updated" if target else "created"
    if note is None:
        return _saved(action, None)
    record_id, (said, at) = written, note
    response = await link.send(
        lambda t: crm.hubspot_note(token=t, record_id=record_id, text=said, at=at)
    )
    added = _ok(response)
    if not added:
        log.info(
            "crm_note_not_added", extra={"provider": "hubspot", "status": response.status_code}
        )
    return _saved(action, "added" if added else "not_added")


# ------------------------------------------------------------ caller lookup ----


async def _run_caller_lookup(
    session: AsyncSession, *, tool: LoadedTool, client: httpx.AsyncClient, call: CallFacts
) -> ExecutionResult:
    config = CallerLookupConfig.model_validate(tool.config)
    if not call.caller_e164:
        return _refused("no_caller_number")
    if tool.provider == "sheet":
        token = await _sheets_token(session, tool, client)
        if not isinstance(token, str):
            return token
        return await _sheet_lookup(
            spreadsheet_id=config.spreadsheet_id or "",
            worksheet=config.worksheet or "",
            match_header=config.match_header or "",
            return_headers=config.return_headers,
            token=token,
            client=client,
            call=call,
        )
    if tool.provider == "api":
        headers: dict[str, str] = {}
        if tool.credential_id is not None:
            cred = await _credential(session, tool)
            if cred is None:
                return _refused("no_credential")
            headers[config.auth_header] = f"{config.auth_scheme}{cred.secret}"
        url = _with_query(config.url or "", {config.phone_query_key: call.caller_e164})
        response = await _send(
            PreparedRequest(method="GET", url=url, headers=headers), client=client
        )
        if not _ok(response):
            return _refused("lookup_failed", status_code=response.status_code)
        return ExecutionResult(
            ok=True, payload={"found": True, "data": _json(response)}, status="found"
        )
    link = await _crm_access(session, tool, client)
    if isinstance(link, ExecutionResult):
        return link
    phone = call.caller_e164
    if tool.provider == "zoho":
        domain = crm.zoho_api_domain(link.extras.get("api_domain"))
        if domain is None:
            return _refused("credential_unusable")
        response = await link.send(
            lambda t: crm.zoho_search(
                api_domain=domain, token=t, module=config.module, phone_e164=phone
            )
        )
        if response.status_code == 204:
            return ExecutionResult(ok=True, payload={"found": False}, status="not_found")
        records = crm.zoho_records(_json(response)) if response.status_code == 200 else []
        if not records:
            return _crm_failure(response, "lookup_failed")
        return _found(crm.zoho_lookup_details(records), len(records))
    response = await link.send(lambda t: crm.hubspot_search(token=t, phone_e164=phone))
    if response.status_code != 200:
        return _crm_failure(response, "lookup_failed")
    results = crm.hubspot_results(_json(response))
    if not results:
        return ExecutionResult(ok=True, payload={"found": False}, status="not_found")
    return _found(crm.hubspot_lookup_details(results), len(results))


def _found(details: dict[str, str], matches: int) -> ExecutionResult:
    """A caller found in a CRM. Several records naming different people come back with no
    details, so the agent greets nobody by a name that may not be theirs."""
    payload: dict[str, Any] = {"found": True, "details": details}
    if matches > 1:
        payload["matches"] = matches
    return ExecutionResult(ok=True, payload=payload, status="found")


async def caller_of_call(session: AsyncSession, *, engine_call_id: str) -> CallFacts | None:
    """Our record of a call by the engine's id: the background job's way back to the caller's
    number, so the number never travels in a queue payload. No number on a forwarded call that
    showed the business's own (D-746): writing under it would file every such caller as the
    business itself. The pipeline marks the row only after the call, so a live one is
    classified here, as `worker/engine_actions._tool_call` does."""
    from apps.api.forwarding.service import published_numbers
    from apps.api.forwarding.testing import classify_caller

    row = (
        await session.execute(
            text(
                "SELECT c.direction, c.from_e164, c.to_e164, c.caller_id_hidden, l.phone_e164 "
                "FROM calls c LEFT JOIN leads l ON l.id = c.lead_id "
                "WHERE c.engine_call_id = :ecid"
            ),
            {"ecid": engine_call_id},
        )
    ).first()
    if row is None:
        return None
    direction, shown, dialled, hidden, filed_under = row
    if direction == "inbound" and shown and not hidden:
        published = await published_numbers(session)
        hidden = classify_caller(str(shown), published=published) == "business_number_shown"
    caller = dialled if direction == "outbound" else filed_under if hidden else shown
    return CallFacts(call_ref=engine_call_id, caller_e164=caller, direction=str(direction))


__all__ = [
    "ACTION_AUDIT_JOB",
    "MAX_ANSWER_CHARS",
    "MAX_RESPONSE_BYTES",
    "REQUEST_TIMEOUT_S",
    "CallFacts",
    "ExecutionResult",
    "caller_of_call",
    "execute_action",
    "for_model",
    "free_slots",
    "lead_values",
    "reset_access_cache",
    "resolve_values",
    "spoken_time",
]
