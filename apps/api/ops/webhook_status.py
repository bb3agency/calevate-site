"""Every address a vendor calls us on: where it is, whether it is set up, what we last heard.

Set-up is read from the settings the receivers themselves read. "Last heard" is
`reliability/hook_health` for the api's receivers, and the inbox and the refusal alarms for
voice-runtime's, whose ack path writes nothing extra. No secret is in any answer: a missing one
is named, never shown.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Final, Literal

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.config import Settings

from apps.api.billing.payments import SUBSCRIBED_EVENTS, payment_capability
from apps.api.billing.payments import sign_webhook as sign_razorpay
from apps.api.compliance.kyc_providers import available_provider
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.ingest import meta
from apps.api.notifications import svix
from apps.api.notifications.email_events import SUBSCRIBE_TO as RESEND_EVENTS
from apps.api.reliability.call_claims import CARRIER_PATH
from apps.api.reliability.hook_health import SELF_TEST_EVENT, HookNotes, read_notes
from apps.api.whatsapp.webhooks import SUBSCRIBE_TO as WHATSAPP_FIELDS

log = get_logger(__name__)

HookKey = Literal[
    "razorpay", "resend", "whatsapp", "kyc", "plivo", "plivo_ucc", "bolna", "lead_sources"
]
State = Literal["not_set_up", "waiting", "receiving", "refusing", "silent"]
#: Who puts the address in place: we do by ourselves, a press here, or a person at the vendor.
SetBy = Literal["automatic", "press", "vendor"]

_TEST_TIMEOUT_S: Final = 10.0


@dataclass(frozen=True, slots=True)
class HookDefinition:
    key: HookKey
    name: str
    #: What stops working without it.
    purpose: str
    host: Literal["api", "calls"]
    path: str
    set_by: SetBy
    #: Where at the vendor the address is put.
    where: str
    missing: Callable[[Settings], list[str]]
    events: tuple[str, ...] = ()
    #: The credential that proves a delivery, by its name in Credentials and keys.
    secret_key: str | None = None
    testable: bool = False


def _unset(settings: Settings, *keys: str) -> list[str]:
    return [key for key in keys if not getattr(settings, key)]


def _razorpay_missing(settings: Settings) -> list[str]:
    missing = _unset(settings, "payment_provider", "razorpay_key_id", "razorpay_webhook_secret")
    if not missing and not payment_capability().available:
        return ["razorpay_mode"]
    return missing


def _kyc_missing(settings: Settings) -> list[str]:
    if available_provider().available:
        return []
    return _unset(
        settings,
        "kyc_verification_provider",
        "kyc_verification_client_id",
        "kyc_verification_client_secret",
    ) or ["kyc_verification_provider"]


HOOKS: Final[tuple[HookDefinition, ...]] = (
    HookDefinition(
        key="razorpay",
        name="Razorpay payments",
        purpose="Credits a client's top-up the moment it is paid, and tells us of refunds "
        "and disputes.",
        host="api",
        path="/hooks/v1/razorpay",
        set_by="vendor",
        where="Razorpay, Accounts & Settings, Webhooks, Add New Webhook. Use the same secret "
        "there and here.",
        missing=_razorpay_missing,
        events=SUBSCRIBED_EVENTS,
        secret_key="razorpay_webhook_secret",
        testable=True,
    ),
    HookDefinition(
        key="plivo",
        name="Plivo calls",
        purpose="Answers calls and tells us when they end.",
        host="calls",
        path=f"{CARRIER_PATH}/plivo/answer",
        set_by="automatic",
        where="We put it on each number ourselves.",
        missing=lambda s: _unset(s, "plivo_auth_id", "plivo_auth_token"),
        secret_key="plivo_auth_token",
    ),
    HookDefinition(
        key="plivo_ucc",
        name="Plivo complaints",
        purpose="Tells us of a spam complaint while there is still time to answer it.",
        host="calls",
        path=f"{CARRIER_PATH}/plivo/ucc",
        set_by="vendor",
        where="Plivo, Phone Numbers, UCC. The full address carries a key: open Call "
        "complaints and press Show the callback address.",
        missing=lambda s: _unset(s, "plivo_auth_id", "plivo_auth_token"),
        secret_key="plivo_auth_token",
    ),
    HookDefinition(
        key="whatsapp",
        name="Clients' WhatsApp (Meta)",
        purpose="Tells us of template verdicts, account warnings and messages that failed.",
        host="api",
        path="/hooks/v1/meta/whatsapp",
        set_by="vendor",
        where="Meta app dashboard, WhatsApp, Configuration. The verify token there is the one "
        "saved here.",
        missing=lambda s: _unset(
            s, "meta_app_id", "meta_app_secret", "whatsapp_webhook_verify_token"
        ),
        events=WHATSAPP_FIELDS,
        secret_key="meta_app_secret",
        testable=True,
    ),
    HookDefinition(
        key="resend",
        name="Resend email reports",
        purpose="Tells us when an email bounced or was marked as spam.",
        host="api",
        path="/hooks/v1/resend",
        set_by="press",
        where="Resend, Webhooks, Add Webhook, if you would rather do it there.",
        missing=lambda s: _unset(s, "resend_webhook_secret"),
        events=RESEND_EVENTS,
        secret_key="resend_webhook_secret",
        testable=True,
    ),
    HookDefinition(
        key="kyc",
        name="Cashfree identity checks",
        purpose="Finishes a client's DigiLocker check if they close the page early.",
        host="api",
        path="/hooks/v1/kyc/cashfree",
        set_by="vendor",
        where="Cashfree's dashboard, for DigiLocker events.",
        missing=_kyc_missing,
        secret_key="kyc_verification_client_secret",
    ),
    HookDefinition(
        key="bolna",
        name="Bolna calls (backup engine)",
        purpose="Reports calls while Bolna is the engine.",
        host="calls",
        path="/hooks/v1/engine/bolna",
        set_by="automatic",
        where="We put it on each agent ourselves.",
        missing=lambda s: _unset(s, "bolna_api_key"),
        secret_key="bolna_api_key",
    ),
    HookDefinition(
        key="lead_sources",
        name="Clients' lead sources",
        purpose="Brings in leads from forms, portals and Meta lead ads.",
        host="api",
        path="/hooks/v1/ingest/…",
        set_by="vendor",
        where="Each client has an address of their own, on their Lead sources page.",
        missing=lambda _s: [],
    ),
)
BY_KEY: Final[dict[str, HookDefinition]] = {hook.key: hook for hook in HOOKS}

#: What each refusal code means and what to do, for the operator.
REASONS: Final[dict[str, str]] = {
    "no_secret": "The secret was not saved here.",
    "payments_off": "Payments were not fully set up here.",
    "unsigned": "It came without a signature. Give the webhook a secret at the vendor.",
    "bad_signature": "The secret there and here are not the same.",
    "mismatch": "The secret there and here are not the same.",
    "stale": "It was signed more than five minutes from our clock.",
    "malformed": "Its signature headers could not be read.",
}


@dataclass(frozen=True, slots=True)
class HookStatus:
    definition: HookDefinition
    state: State
    missing: list[str]
    notes: HookNotes
    #: False when the place that remembers it could not be read: not the same as "never".
    heard_known: bool = True
    quiet_since: datetime | None = None
    base: str | None = field(default=None)


_HEARD_SQL: Final = """
SELECT max(created_at) FILTER (WHERE provider = 'pipecat' AND event_name NOT LIKE 'ucc:%'),
       max(created_at) FILTER (WHERE provider = 'pipecat' AND event_name LIKE 'ucc:%'),
       max(created_at) FILTER (WHERE provider = 'bolna'),
       max(created_at) FILTER (WHERE provider LIKE 'ingest:%' OR provider LIKE 'meta:%'),
       max(created_at) FILTER (WHERE provider = 'razorpay'),
       max(created_at) FILTER (WHERE provider = 'resend'),
       max(created_at) FILTER (WHERE provider = 'meta_whatsapp')
FROM webhook_inbox_events
"""
_HEARD_ORDER: Final = (
    "plivo",
    "plivo_ucc",
    "bolna",
    "lead_sources",
    "razorpay",
    "resend",
    "whatsapp",
)
_REFUSED_CALLS_SQL: Final = """
SELECT last_seen_at, detail FROM platform_alerts
WHERE code = 'webhook_source_rejected' AND detail LIKE 'a plivo request%'
ORDER BY last_seen_at DESC LIMIT 1
"""


def _later(a: datetime | None, b: datetime | None) -> datetime | None:
    return max((x for x in (a, b) if x is not None), default=None)


def _state(
    *, missing: list[str], notes: HookNotes, settings: Settings, quiet_since: datetime | None
) -> State:
    if missing:
        return "not_set_up"
    if notes.refused_in_a_row >= settings.webhook_refusals_alarm_count:
        return "refusing"
    if quiet_since is not None:
        return "silent"
    return "receiving" if notes.received_at is not None else "waiting"


def quiet_since(notes: HookNotes, settings: Settings, *, now: datetime) -> datetime | None:
    """When a silence that means something began: we did a thing this vendor reports back on,
    longer ago than the console's figure, and it has said nothing since."""
    since = notes.expected_since
    if since is None or now - since < timedelta(hours=settings.webhook_silence_alarm_hours):
        return None
    return since


async def statuses(session: AsyncSession, *, now: datetime | None = None) -> list[HookStatus]:
    at = now or datetime.now(UTC)
    settings = get_settings()
    heard_row = (await session.execute(text(_HEARD_SQL))).one()
    heard: dict[str, datetime | None] = dict(zip(_HEARD_ORDER, heard_row, strict=True))
    refused_call = (await session.execute(text(_REFUSED_CALLS_SQL))).first()
    out: list[HookStatus] = []
    for hook in HOOKS:
        known = True
        notes = HookNotes()
        if hook.host == "api" and hook.key != "lead_sources":
            try:
                notes = await read_notes(hook.key)
            except Exception as exc:
                known = False
                log.warning(
                    "hook_notes_unread", extra={"hook": hook.key, "error": type(exc).__name__}
                )
        refused_at, reason = notes.refused_at, notes.refused_reason
        if hook.key == "plivo" and refused_call is not None:
            refused_at = refused_call.last_seen_at
            reason = str(refused_call.detail)
        notes = HookNotes(
            received_at=_later(notes.received_at, heard.get(hook.key)),
            refused_at=refused_at,
            refused_reason=reason,
            refused_in_a_row=notes.refused_in_a_row,
            expected_since=notes.expected_since,
        )
        missing = hook.missing(settings)
        quiet = None if missing else quiet_since(notes, settings, now=at)
        out.append(
            HookStatus(
                definition=hook,
                state=_state(missing=missing, notes=notes, settings=settings, quiet_since=quiet),
                missing=missing,
                notes=notes,
                heard_known=known,
                quiet_since=quiet,
                base=api_base() if hook.host == "api" else settings.webhook_base_url,
            )
        )
    return out


def api_base() -> str | None:
    """The public origin of this api. It is the address an engine's in-call tools are given,
    so it is set wherever calls work; the console falls back to the origin it calls."""
    base = get_settings().engine_actions_base_url
    return base.rstrip("/") if base else None


# --- the test -------------------------------------------------------------------------------

TestOutcome = Literal["ok", "blocked", "refused", "unreachable"]


@dataclass(frozen=True, slots=True)
class TestResult:
    outcome: TestOutcome
    status: int | None
    detail: str


def _razorpay_request(secret: str) -> tuple[bytes, dict[str, str]]:
    body = json.dumps({"entity": "event", "event": SELF_TEST_EVENT}).encode()
    return body, {"X-Razorpay-Signature": sign_razorpay(secret=secret, body=body)}


def _resend_request(secret: str) -> tuple[bytes, dict[str, str]]:
    body = json.dumps({"type": SELF_TEST_EVENT, "data": {}}).encode()
    msg_id, at = f"msg_{uuid7().hex}", int(time.time())
    signature = svix.sign(secret=secret, msg_id=msg_id, timestamp=at, body=body)
    return body, {
        "svix-id": msg_id,
        "svix-timestamp": str(at),
        "svix-signature": signature,
    }


def _whatsapp_request(secret: str) -> tuple[bytes, dict[str, str]]:
    body = json.dumps({"object": SELF_TEST_EVENT, "entry": []}).encode()
    return body, {meta.SIGNATURE_HEADER: meta.sign(app_secret=secret, body=body)}


_REQUESTS: Final[dict[str, Callable[[str], tuple[bytes, dict[str, str]]]]] = {
    "razorpay": _razorpay_request,
    "resend": _resend_request,
    "whatsapp": _whatsapp_request,
}


async def self_test(key: str) -> TestResult:
    """Send ourselves one signed, empty report at the public address, as the vendor would.

    It proves the name, Cloudflare, nginx, the route and the saved secret. It cannot prove the
    vendor holds the same address or secret; only the vendor's own test can.
    """
    hook = BY_KEY[key]
    settings = get_settings()
    if key not in _REQUESTS or hook.secret_key is None:
        raise ProblemError.business_rule(
            "webhook_not_testable",
            "This one cannot be tested from here.",
            remediation="Use the vendor's own test, then look at when we last heard from it.",
        )
    if hook.missing(settings):
        raise ProblemError.business_rule(
            "webhook_not_set_up",
            "This webhook is not set up yet, so there is nothing to test.",
            remediation="Save what is missing first.",
        )
    base = api_base()
    if base is None:
        raise ProblemError.business_rule(
            "webhook_address_unset",
            "The platform does not know its own public address.",
            remediation="Fill in 'In-call actions base URL' in Platform configuration.",
        )
    try:
        body, headers = _REQUESTS[key](str(getattr(settings, hook.secret_key)))
    except ValueError:
        return TestResult("refused", None, "The saved secret is not one this vendor issues.")
    try:
        async with httpx.AsyncClient(timeout=_TEST_TIMEOUT_S, follow_redirects=False) as client:
            response = await client.post(
                f"{base}{hook.path}",
                content=body,
                headers={
                    **headers,
                    "content-type": "application/json",
                    "user-agent": "Whyb-SelfTest/1",
                },
            )
    except httpx.HTTPError as exc:
        log.warning("webhook_self_test_failed", extra={"hook": key, "error": type(exc).__name__})
        return TestResult("unreachable", None, "The address did not answer.")
    status = response.status_code
    if status == 200:
        return TestResult("ok", status, "The address answers and the saved secret works.")
    if "json" not in response.headers.get("content-type", ""):
        return TestResult(
            "blocked",
            status,
            f"Something in front of the app answered {status}. Check Cloudflare's rules for "
            "this address.",
        )
    return TestResult("refused", status, f"Our own receiver answered {status}.")


__all__ = [
    "BY_KEY",
    "HOOKS",
    "REASONS",
    "HookDefinition",
    "HookStatus",
    "TestResult",
    "api_base",
    "quiet_since",
    "self_test",
    "statuses",
]
