"""Every address a vendor calls: what may alarm, how often it may mail, and the money behind it.

The operator's view of the same webhooks is `webhook_console_test.py`."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from apps.api.billing import payment_admin_routes, payment_routes, payments, reconciliation
from apps.api.billing.razorpay_api import ProviderPayment
from apps.api.compliance import kyc_routes
from apps.api.core import alerting, errors
from apps.api.core.errors import ProblemError
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.ingest import meta
from apps.api.ingest import routes as ingest_routes
from apps.api.main import app
from apps.api.notifications import resend_hook_routes, svix
from apps.api.ops import secret_service
from apps.api.reliability import hook_health
from apps.api.whatsapp import hook_routes
from apps.workers import alerts as alert_sweep
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist
from tests.platform_secrets_test import _purge as _purge_secrets

RAZORPAY = payment_admin_routes.WEBHOOK_PATH
RESEND = resend_hook_routes.PATH
WHATSAPP = "/hooks/v1/meta/whatsapp"
KYC = "/hooks/v1/kyc/cashfree"
RAZORPAY_SECRET = "current-razorpay-secret"
RESEND_SECRET = "whsec_c2VjcmV0LWZvci10ZXN0cy1vbmx5"
HOOK_KEYS = [hook_health.note_key(k) for k in ("razorpay", "resend", "whatsapp", "kyc")]

#: Nothing saved anywhere: the live state on 19 Dec 2026.
UNSET = (
    "payment_provider",
    "razorpay_key_id",
    "razorpay_webhook_secret",
    "resend_webhook_secret",
    "meta_app_id",
    "meta_app_secret",
    "whatsapp_webhook_verify_token",
    "kyc_verification_provider",
)
SAVED: dict[str, Any] = {
    "payment_provider": "razorpay",
    "razorpay_key_id": "rzp_test_hooks",
    "razorpay_key_secret": "key-secret",
    "razorpay_mode": None,
    "razorpay_webhook_secret": RAZORPAY_SECRET,
    "resend_webhook_secret": RESEND_SECRET,
    "meta_app_id": "1234567890",
    "meta_app_secret": "meta-app-secret",
    "whatsapp_webhook_verify_token": "verify-me",
    "engine_actions_base_url": "https://api.hooks.test",
}


@pytest.fixture(autouse=True)
async def _clean() -> AsyncIterator[None]:
    await get_redis().delete(*HOOK_KEYS)
    payment_routes._replaced_cache = None
    yield
    await get_redis().delete(*HOOK_KEYS)
    payment_routes._replaced_cache = None


@pytest.fixture
def raised(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []

    def record(_stage: str, code: str, *, detail: str | None = None, **_kw: Any) -> None:
        found.append((code, detail or ""))

    for module in (
        payment_routes,
        resend_hook_routes,
        hook_routes,
        kyc_routes,
        ingest_routes,
        errors,
    ):
        monkeypatch.setattr(module, "alert", record)
    return found


@pytest.fixture
def nothing_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in UNSET:
        monkeypatch.setattr(get_settings(), key, None)


@pytest.fixture
def all_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in SAVED.items():
        monkeypatch.setattr(get_settings(), key, value)


def _http() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="https://api.hooks.test")


def _razorpay(body: dict[str, Any], secret: str) -> tuple[bytes, dict[str, str]]:
    raw = json.dumps(body).encode()
    return raw, {
        payments.SIGNATURE_HEADER: hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest(),
        payments.EVENT_ID_HEADER: f"evt_{uuid.uuid4().hex[:14]}",
    }


def _svix(body: bytes) -> dict[str, str]:
    msg, at = f"msg_{uuid.uuid4().hex}", int(time.time())
    signature = svix.sign(secret=RESEND_SECRET, msg_id=msg, timestamp=at, body=body)
    return {"svix-id": msg, "svix-timestamp": str(at), "svix-signature": signature}


async def _tenant() -> uuid.UUID:
    created = await create_org_with_receptionist(
        name="Hooks Clinic",
        slug=f"hooks-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email="owner@example.com",
        language="te-IN",
        created_by=None,
    )
    return uuid.UUID(str(created["id"]))


# --- what may alarm --------------------------------------------------------------------------


@pytest.mark.parametrize("path", [RAZORPAY, RESEND, WHATSAPP, KYC])
async def test_a_request_with_no_vendor_signature_is_refused_and_raises_nothing(
    path: str, raised: list[tuple[str, str]], nothing_saved: None
) -> None:
    async with _http() as http:
        for body in (b"", b"{}"):
            answer = await http.post(path, content=body)
            assert answer.status_code == 401, answer.text
    assert raised == []


async def test_an_unsigned_lead_is_refused_and_raises_nothing(
    raised: list[tuple[str, str]],
) -> None:
    tenant_id = await _tenant()
    sources = {"meta_lead_ads": uuid.uuid4(), "indiamart": uuid.uuid4()}
    async with tenant_session(tenant_id) as session:
        for source, source_id in sources.items():
            await session.execute(
                text(
                    "INSERT INTO inbound_webhooks (id, tenant_id, source, secret_ref, mapping, "
                    "active) VALUES (:id, :t, :s, 'its-secret', '{}', true)"
                ),
                {"id": source_id, "t": tenant_id, "s": source},
            )
    async with _http() as http:
        lead = await http.post(f"/hooks/v1/ingest/meta/{sources['meta_lead_ads']}", json={})
        push = await http.post(f"/hooks/v1/ingest/push/{sources['indiamart']}", json={})
    assert (lead.status_code, push.status_code) == (401, 401)
    assert raised == []


async def test_a_signed_delivery_with_no_secret_saved_alarms_and_says_where_to_save_it(
    raised: list[tuple[str, str]], nothing_saved: None
) -> None:
    body = b'{"event": "payment.captured"}'
    forged = {
        RAZORPAY: {payments.SIGNATURE_HEADER: "0" * 64},
        RESEND: _svix(body),
        WHATSAPP: {meta.SIGNATURE_HEADER: "sha256=" + "0" * 64},
    }
    async with _http() as http:
        for path, headers in forged.items():
            answer = await http.post(path, content=body, headers=headers)
            # 5xx, so the vendor keeps it and sends it again once the secret is saved.
            assert answer.status_code >= 500, path
    said = dict(raised)
    assert "its webhook secret is not saved" in said["razorpay_webhook_unconfigured"]
    assert "Credentials and keys" in said["razorpay_webhook_unconfigured"]
    assert "resend_webhook_not_configured" in said
    assert "its app secret is not saved" in said["whatsapp_webhook_not_configured"]
    for hook in ("razorpay", "resend", "whatsapp"):
        notes = await hook_health.read_notes(hook)
        assert (notes.refused_reason, notes.refused_in_a_row) == ("no_secret", 1)


async def test_razorpay_calling_without_a_signature_is_a_webhook_with_no_secret(
    raised: list[tuple[str, str]], all_saved: None
) -> None:
    async with _http() as http:
        answer = await http.post(RAZORPAY, json={}, headers={payments.EVENT_ID_HEADER: "evt_1"})
    assert answer.status_code == 401
    assert [code for code, _ in raised] == ["razorpay_webhook_no_secret_at_vendor"]


async def test_payments_half_set_up_names_what_is_wrong(
    raised: list[tuple[str, str]], all_saved: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "razorpay_mode", "live")
    raw, headers = _razorpay({"event": "payment.captured"}, RAZORPAY_SECRET)
    async with _http() as http:
        answer = await http.post(RAZORPAY, content=raw, headers=headers)
    assert answer.status_code >= 500
    assert "payment_mode_mismatch" in dict(raised)["razorpay_webhook_unconfigured"]


# --- how often it may mail -------------------------------------------------------------------


class _Mailbox:
    name = "recording"

    def __init__(self) -> None:
        self.sent: list[str] = []

    def send(self, *, to: str, subject: str, body: str, html: str | None = None) -> bool:
        self.sent.append(subject)
        return True


@pytest.fixture
def mailbox(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Mailbox]:
    from apps.api.core import transport

    alerting.reset_alerts()
    box = _Mailbox()
    monkeypatch.setattr(transport, "get_transport", lambda _purpose=None: box)
    monkeypatch.setattr(get_settings(), "alerts_email", "ops@example.com")
    yield box
    alerting.reset_alerts()


async def _end_the_episode(code: str, *, mailed_ago: timedelta) -> None:
    """The sweep closed it, the in-process window lapsed, and its mail is this old."""
    async with untenanted_session() as session:
        await session.execute(
            text(
                "UPDATE platform_alerts SET cleared_at = now(), emailed_at = now() - "
                "make_interval(secs => :ago) WHERE code = :c AND emailed"
            ),
            {"c": code, "ago": mailed_ago.total_seconds()},
        )
        await session.execute(
            text("UPDATE platform_alerts SET cleared_at = now() WHERE code = :c"), {"c": code}
        )
    alerting._forget(f"ROUTE_HANDLER:{code}")


async def test_a_missing_secret_is_mailed_once_a_day_however_often_it_is_raised(
    mailbox: _Mailbox,
) -> None:
    code = "razorpay_webhook_unconfigured"
    alerting.alert("ROUTE_HANDLER", code, detail="Razorpay is sending us payment reports")
    assert alerting.flush_alerts()
    assert len(mailbox.sent) == 1
    # Razorpay backs off past the hour that closes an episode, so its next try opens another.
    await _end_the_episode(code, mailed_ago=timedelta(hours=3))
    alerting.alert("ROUTE_HANDLER", code)
    assert alerting.flush_alerts()
    assert len(mailbox.sent) == 1
    async with untenanted_session() as session:
        episodes = (
            await session.execute(
                text("SELECT count(*) FROM platform_alerts WHERE code = :c"), {"c": code}
            )
        ).scalar_one()
    assert episodes == 2, "the board still records every episode"
    await _end_the_episode(code, mailed_ago=timedelta(hours=25))
    alerting.alert("ROUTE_HANDLER", code)
    assert alerting.flush_alerts()
    assert len(mailbox.sent) == 2


async def test_a_capped_alarm_going_quiet_is_not_announced_as_fixed(mailbox: _Mailbox) -> None:
    alerting.alert("ROUTE_HANDLER", "resend_webhook_not_configured")
    assert alerting.flush_alerts()
    async with untenanted_session() as session:
        await session.execute(
            text("UPDATE platform_alerts SET last_seen_at = now() - interval '2 hours'")
        )
    totals = json.loads(await alert_sweep.sweep_alert_clears({}))
    assert (totals["cleared"], totals["announced"]) == (1, 0)
    assert len(mailbox.sent) == 1


def test_the_cap_mails_when_the_record_cannot_say(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.api.core import alert_records

    with monkeypatch.context() as patch:
        patch.setattr(alert_records, "sync_dsn", lambda: None)
        assert alert_records.last_mailed_age_s("ROUTE_HANDLER:x") is None
    monkeypatch.setattr(alert_records, "sync_dsn", lambda: "postgresql://nobody@localhost:1/x")
    assert alert_records.last_mailed_age_s("ROUTE_HANDLER:x") is None


# --- the money -------------------------------------------------------------------------------


def _captured(tenant_id: uuid.UUID, payment_id: str) -> dict[str, Any]:
    """`payment.captured` (razorpay.com/docs/webhooks/payments)."""
    entity = {
        "id": payment_id,
        "entity": "payment",
        "amount": 50000,
        "currency": "INR",
        "status": "captured",
        "order_id": None,
        "international": False,
        "notes": {payments.NOTES_TENANT_KEY: str(tenant_id)},
    }
    return {
        "entity": "event",
        "event": "payment.captured",
        "contains": ["payment"],
        "payload": {"payment": {"entity": entity}},
    }


class _RazorpayHolding:
    def __init__(self, tenant_id: uuid.UUID, payment_id: str) -> None:
        self.payment = ProviderPayment(
            payment_id=payment_id,
            status="captured",
            amount_paise=50000,
            currency="INR",
            order_id=None,
            method="upi",
            international=False,
            token_id=None,
            customer_id=None,
            notes={payments.NOTES_TENANT_KEY: str(tenant_id)},
            error_code=None,
            created_at=int(time.time()),
        )

    async def list_payments(self, **_: Any) -> list[ProviderPayment]:
        return [self.payment]

    async def _none(self, **_: Any) -> list[Any]:
        return []

    list_refunds = list_settlements = list_disputes = _none


async def _topups(tenant_id: uuid.UUID) -> list[Decimal]:
    async with tenant_session(tenant_id) as session:
        rows = await session.execute(text("SELECT delta FROM credit_ledger WHERE reason='topup'"))
        return [Decimal(str(row[0])) for row in rows]


async def test_a_real_capture_with_no_secret_saved_alarms_and_the_daily_check_credits_it(
    raised: list[tuple[str, str]], all_saved: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant_id, payment_id = await _tenant(), f"pay_{uuid.uuid4().hex[:14]}"
    monkeypatch.setattr(get_settings(), "razorpay_webhook_secret", None)
    raw, headers = _razorpay(_captured(tenant_id, payment_id), "what-razorpay-holds")
    async with _http() as http:
        answer = await http.post(RAZORPAY, content=raw, headers=headers)
    assert answer.status_code >= 500
    assert "razorpay_webhook_unconfigured" in dict(raised)
    assert await _topups(tenant_id) == []

    found: list[str] = []
    monkeypatch.setattr(reconciliation, "alert", lambda _s, code, **_k: found.append(code))
    monkeypatch.setattr(
        reconciliation, "razorpay_api", lambda: _RazorpayHolding(tenant_id, payment_id)
    )
    report = await reconciliation.reconcile()
    assert report.credited_late == [payment_id]
    assert await _topups(tenant_id) == [Decimal("500")]
    assert "razorpay_reconciliation_credited" in found


@pytest.fixture
async def purged_secrets() -> AsyncIterator[None]:
    await _purge_secrets("razorpay_webhook_secret")
    yield
    await _purge_secrets("razorpay_webhook_secret")


async def _save(*values: str) -> None:
    actor = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Hooks', 'superadmin', now(), now())"
            ),
            {"id": actor},
        )
    for value in values:
        async with untenanted_session() as session:
            await secret_service.set_secret(
                session, key="razorpay_webhook_secret", value=value, actor_id=actor
            )


async def test_a_retry_signed_with_the_replaced_secret_is_asked_about_never_believed(
    raised: list[tuple[str, str]],
    all_saved: None,
    purged_secrets: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _save("the-old-secret", RAZORPAY_SECRET)
    queued: list[str] = []

    async def capture(job: str, _payload: dict[str, Any], *, job_id: str | None = None) -> str:
        assert job_id is not None
        queued.append(job)
        return job_id

    monkeypatch.setattr(payment_routes, "enqueue", capture)
    tenant_id = await _tenant()
    body = _captured(tenant_id, f"pay_{uuid.uuid4().hex[:14]}")
    raw, headers = _razorpay(body, "the-old-secret")
    async with _http() as http:
        answer = await http.post(RAZORPAY, content=raw, headers=headers)
        again = await http.post(RAZORPAY, content=raw, headers=headers)
    assert answer.status_code == 200 and answer.json()["status"] == "reconciling"
    assert again.json()["status"] == "reconciling"
    assert queued == [payment_routes.RECONCILE_JOB] * 2
    assert await _topups(tenant_id) == [], "the old secret may have leaked"
    assert raised == []

    # Past Razorpay's 24 hours of retries the old secret explains nothing.
    payment_routes._replaced_cache = None
    monkeypatch.setattr(payment_routes, "REPLACED_SECRET_WINDOW", timedelta(0))
    async with _http() as http:
        late = await http.post(RAZORPAY, content=raw, headers=headers)
    assert late.status_code == 401
    assert [code for code, _ in raised] == ["razorpay_webhook_bad_signature"]
    assert (await hook_health.read_notes("razorpay")).refused_reason == "bad_signature"


async def test_only_a_replaced_secret_that_was_in_force_and_opens_is_offered(
    purged_secrets: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _save("first-secret", "second-secret")

    async def held() -> tuple[str, ...]:
        async with untenanted_session() as session:
            return await secret_service.replaced_values(
                session, key="razorpay_webhook_secret", within=timedelta(hours=1)
            )

    assert await held() == ("first-secret",)
    with monkeypatch.context() as patch:
        patch.setattr(secret_service, "env_declares", lambda _key: True)
        assert await held() == ()

    def refuse(*_a: Any, **_k: Any) -> str:
        raise ProblemError(kind="dependency", code="x", title="x", detail="x")

    monkeypatch.setattr(secret_service, "unseal", refuse)
    assert await held() == ()
