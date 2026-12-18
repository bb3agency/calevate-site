"""Phone alerts by Web Push (D-1054).

1. The message encryption reproduces RFC 8291 Appendix A byte for byte, and the VAPID header
   follows RFC 8292 (origin `aud`, `exp` under 24 hours, `k` the served public key).
2. Only HTTPS endpoints at known push services are accepted, at the route and at send time.
3. `push_subscriptions` is tenant data: another account's session reads zero rows.
4. Without a signing key phone alerts are off: the status says so and a device is refused.
5. The device routes add, pause, test and remove only the signed-in person's own devices.
6. The sweep gates a new alert once; the send encrypts the bell's own words to each device,
   with no phone number; a 410 deletes the subscription; a deactivated person hears nothing.
7. A person's Phone cell switched off stops their device; quiet hours hold a hot lead and the
   release sends one message; `alert_release_scan` finds the account that is due.

CONCURRENCY: every test makes its own tenant.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import struct
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID

import httpx
import jwt
import pytest
from apps.api.billing.plans import IST
from apps.api.core.settings import get_settings
from apps.api.crm.attention import AttentionItem
from apps.api.db.session import admin_session, tenant_session, untenanted_session
from apps.api.main import app
from apps.api.notifications import preferences, push, push_routes
from apps.workers import notifications, push_alerts
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from sqlalchemy import text
from tests.api_security_test import _make_tenant

#: RFC 8291 Appendix A.
RFC_PLAINTEXT = "V2hlbiBJIGdyb3cgdXAsIEkgd2FudCB0byBiZSBhIHdhdGVybWVsb24"
RFC_AS_PRIVATE = "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"
RFC_UA_PUBLIC = (
    "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
)
RFC_AUTH = "BTBZMqHH6r4Tts7J_aSIgg"
RFC_SALT = "DGv6ra1nlYgDCS1FRnbzlw"
RFC_BODY = (
    "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS"
    "6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qul"
    "cy4a-fN"
)

ENDPOINT = "https://fcm.googleapis.com/fcm/send/abc123"


def _key(scalar_b64: str) -> ec.EllipticCurvePrivateKey:
    return ec.derive_private_key(
        int.from_bytes(push.b64url_decode(scalar_b64), "big"), ec.SECP256R1()
    )


def test_encryption_reproduces_the_rfc_8291_vector() -> None:
    body = push.encrypt(
        push.b64url_decode(RFC_PLAINTEXT),
        p256dh=RFC_UA_PUBLIC,
        auth=RFC_AUTH,
        sender=_key(RFC_AS_PRIVATE),
        salt=push.b64url_decode(RFC_SALT),
    )
    assert push.b64url(body) == RFC_BODY


def _vapid_settings() -> Any:
    scalar = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value
    return get_settings().model_copy(
        update={
            "vapid_private_key": push.b64url(scalar.to_bytes(32, "big")),
            "vapid_subject": "mailto:alerts@example.com",
        }
    )


def test_the_vapid_header_follows_rfc_8292() -> None:
    vapid = push.vapid_from(_vapid_settings())
    assert vapid is not None
    now = datetime.now(UTC)
    header = push.vapid_authorization(ENDPOINT, vapid, now=now)
    token, key = header.removeprefix("vapid t=").split(", k=")
    assert key == vapid.public_key
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), push.b64url_decode(key))
    claims = jwt.decode(token, public, algorithms=["ES256"], audience="https://fcm.googleapis.com")
    assert claims["sub"] == "mailto:alerts@example.com"
    assert 0 < claims["exp"] - now.timestamp() <= 24 * 3600


def test_a_vapid_token_is_reused_within_the_hour_and_minted_again_later() -> None:
    """FAILS IF: every message signs a fresh token, which Apple's push service asks senders
    not to do more than once an hour."""
    vapid = push.vapid_from(_vapid_settings())
    assert vapid is not None
    now = datetime.now(UTC)
    first = push.vapid_authorization(ENDPOINT, vapid, now=now)
    assert push.vapid_authorization(ENDPOINT, vapid, now=now + timedelta(minutes=59)) == first
    other_service = "https://updates.push.services.mozilla.com/wpush/v2/x"
    assert push.vapid_authorization(other_service, vapid, now=now) != first
    later = now + timedelta(seconds=push.VAPID_REUSE_SECONDS)
    renewed = push.vapid_authorization(ENDPOINT, vapid, now=later)
    assert renewed != first
    claims = jwt.decode(
        renewed.removeprefix("vapid t=").split(", k=")[0],
        options={"verify_signature": False},
    )
    assert claims["exp"] - int(later.timestamp()) == push.VAPID_TOKEN_SECONDS
    assert push.VAPID_TOKEN_SECONDS - push.VAPID_REUSE_SECONDS >= 3600


def test_phone_alerts_are_off_without_a_key_or_a_contact() -> None:
    assert push.vapid_from(get_settings().model_copy(update={"vapid_private_key": None})) is None
    assert push.vapid_from(_vapid_settings().model_copy(update={"vapid_subject": None})) is None


@pytest.mark.parametrize(
    ("endpoint", "allowed"),
    [
        (ENDPOINT, True),
        ("https://updates.push.services.mozilla.com/wpush/v2/x", True),
        ("https://web.push.apple.com/QH4", True),
        ("https://wns2-by3p.notify.windows.com/w/?token=x", True),
        ("http://fcm.googleapis.com/fcm/send/x", False),
        ("https://fcm.googleapis.com:8443/fcm/send/x", False),
        ("https://user:pw@fcm.googleapis.com/x", False),
        ("https://169.254.169.254/latest/meta-data", False),
        ("https://evilpush.apple.com.example.org/x", False),
        ("https://localhost/x", False),
        ("not a url", False),
    ],
)
def test_only_known_push_services_are_accepted(endpoint: str, allowed: bool) -> None:
    assert push.endpoint_allowed(endpoint) is allowed


# --- a browser of our own ----------------------------------------------------------------


class _Browser:
    """A subscription's two halves: what the browser sends us, and the key to read a push."""

    def __init__(self, endpoint: str = ENDPOINT) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.public = self.key.public_key().public_bytes(
            Encoding.X962, PublicFormat.UncompressedPoint
        )
        self.auth = uuid.uuid4().bytes
        self.endpoint = endpoint

    def subscription(self, label: str = "Chrome on Android") -> dict[str, Any]:
        return {
            "endpoint": self.endpoint,
            "keys": {"p256dh": push.b64url(self.public), "auth": push.b64url(self.auth)},
            "label": label,
        }

    def read(self, body: bytes) -> dict[str, Any]:
        def mac(key: bytes, data: bytes) -> bytes:
            return hmac.new(key, data, hashlib.sha256).digest()

        salt = body[:16]
        _rs, idlen = struct.unpack("!IB", body[16:21])
        sender = body[21 : 21 + idlen]
        secret = self.key.exchange(
            ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), sender)
        )
        ikm = mac(mac(self.auth, secret), b"WebPush: info\x00" + self.public + sender + b"\x01")
        prk = mac(salt, ikm)
        cek = mac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
        nonce = mac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
        plain = AESGCM(cek).decrypt(nonce, body[21 + idlen :], None)
        assert plain.endswith(b"\x02")
        return dict(json.loads(plain[:-1]))


class _PushService:
    def __init__(self, status: int = 201) -> None:
        self.status = status
        self.requests: list[httpx.Request] = []

    def client(self) -> httpx.AsyncClient:
        def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return httpx.Response(self.status)

        return httpx.AsyncClient(transport=httpx.MockTransport(handle))


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api")


def _configure(monkeypatch: pytest.MonkeyPatch) -> Any:
    settings = _vapid_settings()
    for module in (push_routes, push_alerts):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
    return settings


async def _owner(tenant_id: UUID) -> UUID:
    async with tenant_session(tenant_id) as session:
        value = (
            await session.execute(text("SELECT user_id FROM memberships WHERE role = 'owner'"))
        ).scalar_one()
    return UUID(str(value))


async def _subscribe(tenant_id: UUID, browser: _Browser) -> push.PushDeviceOut:
    user = await _owner(tenant_id)
    async with tenant_session(tenant_id) as session:
        return await push.save_device(
            session,
            tenant_id=tenant_id,
            user_id=user,
            payload=push.PushDeviceIn.model_validate(browser.subscription()),
        )


async def test_subscriptions_read_zero_rows_from_another_account() -> None:
    tenant_id, _slug, _token = await _make_tenant()
    other_id, _other_slug, _other_token = await _make_tenant()
    await _subscribe(tenant_id, _Browser())
    async with tenant_session(other_id) as session:
        assert (
            await session.execute(text("SELECT count(*) FROM push_subscriptions"))
        ).scalar() == 0
    async with tenant_session(tenant_id) as session:
        assert (
            await session.execute(text("SELECT count(*) FROM push_subscriptions"))
        ).scalar() == 1


async def test_without_a_key_the_status_says_off_and_a_device_is_refused() -> None:
    _tenant_id, _slug, token = await _make_tenant()
    headers = {"Authorization": f"Bearer {token}"}
    async with _client() as http:
        shown = await http.get("/v1/notifications/push", headers=headers)
        assert shown.status_code == 200, shown.text
        assert shown.json() == {"available": False, "public_key": None, "devices": []}
        refused = await http.put(
            "/v1/notifications/push/devices", headers=headers, json=_Browser().subscription()
        )
        assert refused.status_code == 422, refused.text
        assert refused.json()["type"].endswith("/push_unavailable")


async def test_the_device_routes_work_on_my_own_devices(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _configure(monkeypatch)
    _tenant_id, _slug, token = await _make_tenant()
    headers = {"Authorization": f"Bearer {token}"}
    async with _client() as http:
        shown = (await http.get("/v1/notifications/push", headers=headers)).json()
        assert shown["available"] is True
        assert shown["public_key"] == push.vapid_from(settings).public_key  # type: ignore[union-attr]

        bad = _Browser("https://169.254.169.254/latest/meta-data").subscription()
        refused = await http.put("/v1/notifications/push/devices", headers=headers, json=bad)
        assert refused.status_code == 422
        assert refused.json()["type"].endswith("/push_endpoint_refused")

        added = await http.put(
            "/v1/notifications/push/devices", headers=headers, json=_Browser().subscription()
        )
        assert added.status_code == 200, added.text
        device = added.json()["id"]
        assert added.json()["label"] == "Chrome on Android"

        paused = await http.patch(
            f"/v1/notifications/push/devices/{device}", headers=headers, json={"pause": "today"}
        )
        assert paused.status_code == 200, paused.text
        until = datetime.fromisoformat(paused.json()["paused_until"]).astimezone(IST)
        assert (until.hour, until.minute) == (0, 0)

        first = await http.post(f"/v1/notifications/push/devices/{device}/test", headers=headers)
        again = await http.post(f"/v1/notifications/push/devices/{device}/test", headers=headers)
        assert first.json() == {"queued": True}
        assert again.json() == {"queued": False}

        stranger = await http.patch(
            f"/v1/notifications/push/devices/{uuid.uuid4()}", headers=headers, json={"pause": "off"}
        )
        assert stranger.status_code == 404

        removed = await http.delete(f"/v1/notifications/push/devices/{device}", headers=headers)
        assert removed.status_code == 204
        assert (await http.get("/v1/notifications/push", headers=headers)).json()["devices"] == []


def _item(kind: str = "lead_hot", *, at: datetime | None = None) -> AttentionItem:
    return AttentionItem(
        kind=kind,  # type: ignore[arg-type]
        id=str(uuid.uuid4()),
        title="Ravi reached your goal",
        detail="Call them back while it matters.",
        rule=None,
        occurred_at=at or datetime.now(UTC),
        href="/leads/x",
    )


async def _queued_sends(tenant_id: UUID) -> list[dict[str, Any]]:
    async with untenanted_session() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT payload FROM outbox_messages WHERE job = 'send_push' "
                    "AND payload ->> 'tenant_id' = :t ORDER BY created_at"
                ),
                {"t": str(tenant_id)},
            )
        ).scalars()
        return [dict(r) for r in rows]


async def test_accounts_past_the_per_tick_cap_are_reached_on_the_next_sweep(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FAILS IF: every sweep takes the same first `PUSH_TENANTS_PER_TICK` accounts in id
    order, so an account past the cap never hears a phone alert."""
    from contextlib import asynccontextmanager

    from apps.api.core.redis import get_redis
    from apps.workers.fleet_walk import FLEET_CURSOR_KEY

    _configure(monkeypatch)
    accounts = sorted(uuid.uuid4() for _ in range(3))
    first = datetime.now(UTC) - timedelta(hours=1)

    class _Directory:
        async def execute(self, _sql: Any, params: dict[str, Any] | None = None) -> Any:
            # Honours a LIMIT the scan may pass, as the database would.
            rows = [(a, first) for a in accounts][: (params or {}).get("lim")]

            class _Rows:
                def all(self) -> list[tuple[UUID, datetime]]:
                    return rows

            return _Rows()

    @asynccontextmanager
    async def directory() -> Any:
        yield _Directory()

    reached: list[UUID] = []

    async def sweep(tenant_id: UUID, **_: Any) -> int:
        reached.append(tenant_id)
        return 0

    monkeypatch.setattr(push_alerts, "admin_session", directory)
    monkeypatch.setattr(push_alerts, "sweep_one", sweep)
    monkeypatch.setattr(push_alerts, "PUSH_TENANTS_PER_TICK", 2)
    await get_redis().delete(FLEET_CURSOR_KEY.format(walk=push_alerts.WALK))

    await push_alerts.sweep_phone_alerts({})
    await push_alerts.sweep_phone_alerts({})

    assert reached[:2] == accounts[:2]
    assert reached[2] == accounts[2]


async def test_a_new_alert_is_gated_once_and_sent_in_the_bells_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch)
    tenant_id, slug, _token = await _make_tenant()
    browser = _Browser()
    await _subscribe(tenant_id, browser)
    item = _item()

    async def found(_session: Any, *, since: datetime) -> list[AttentionItem]:
        return [item] if item.occurred_at >= since else []

    monkeypatch.setattr(push_alerts, "candidates", found)
    now = datetime.now(UTC)
    assert (
        await push_alerts.sweep_one(
            tenant_id, first_subscribed_at=now - timedelta(minutes=1), now=now
        )
        == 1
    )
    assert (
        await push_alerts.sweep_one(
            tenant_id, first_subscribed_at=now - timedelta(minutes=1), now=now
        )
        == 0
    )
    sends = await _queued_sends(tenant_id)
    assert len(sends) == 1

    service = _PushService()
    monkeypatch.setattr(push, "push_client", service.client)
    assert await push_alerts.send_push({"job_try": 1}, sends[0]) == "sent=1"
    request = service.requests[0]
    assert str(request.url) == ENDPOINT
    assert request.headers["Content-Encoding"] == "aes128gcm"
    assert request.headers["Authorization"].startswith("vapid t=")
    assert request.headers["Urgency"] == "high"
    message = browser.read(request.content)
    assert message == {
        "title": "Ravi reached your goal",
        "body": "Call them back while it matters.",
        "url": f"/c/{slug}/leads/x",
        "tag": f"phone:lead_hot:{item.id}",
    }
    assert "+91" not in json.dumps(message)


async def test_a_gone_subscription_is_deleted_and_a_removed_person_hears_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch)
    tenant_id, _slug, _token = await _make_tenant()
    device = await _subscribe(tenant_id, _Browser())
    service = _PushService(status=410)
    monkeypatch.setattr(push, "push_client", service.client)
    test = {"tenant_id": str(tenant_id), "test_device_id": str(device.id)}
    assert await push_alerts.send_push({"job_try": 1}, test) == "gone=1"
    async with tenant_session(tenant_id) as session:
        assert (
            await session.execute(text("SELECT count(*) FROM push_subscriptions"))
        ).scalar() == 0

    second = await _subscribe(tenant_id, _Browser())
    async with untenanted_session() as session:
        await session.execute(
            text("UPDATE users SET deactivated_at = now() WHERE id = :u"),
            {"u": await _owner(tenant_id)},
        )
    assert (
        await push_alerts.send_push(
            {"job_try": 1}, {"tenant_id": str(tenant_id), "test_device_id": str(second.id)}
        )
        == "no_device"
    )


async def test_a_switched_off_phone_cell_stops_that_persons_device(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch)
    tenant_id, _slug, _token = await _make_tenant()
    await _subscribe(tenant_id, _Browser())
    owner = await _owner(tenant_id)
    async with tenant_session(tenant_id) as session:
        shown = await preferences.save(
            session,
            tenant_id=tenant_id,
            user_id=owner,
            may_manage=True,
            payload=preferences.AlertPreferencesIn(off=["hot_lead:phone"]),
        )
    hot = next(k for k in shown.kinds if k.key == "hot_lead")
    assert hot.cells["phone"] == "off"
    credit = next(k for k in shown.kinds if k.key == "credit_low")
    assert credit.cells["phone"] == "always"

    item = _item()

    async def found(_session: Any, *, since: datetime) -> list[AttentionItem]:
        return [item]

    monkeypatch.setattr(push_alerts, "candidates", found)
    now = datetime.now(UTC)
    await push_alerts.sweep_one(tenant_id, first_subscribed_at=now - timedelta(hours=1), now=now)
    service = _PushService()
    monkeypatch.setattr(push, "push_client", service.client)
    assert await push_alerts.send_push({"job_try": 1}, (await _queued_sends(tenant_id))[0]) == (
        "no_device"
    )
    assert service.requests == []


def _ist(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=IST).astimezone(UTC)


async def test_quiet_hours_hold_a_hot_lead_and_the_release_sends_one_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch)
    tenant_id, _slug, _token = await _make_tenant()
    browser = _Browser()
    owner = await _owner(tenant_id)
    async with tenant_session(tenant_id) as session:
        await preferences.save(
            session,
            tenant_id=tenant_id,
            user_id=owner,
            may_manage=True,
            payload=preferences.AlertPreferencesIn(quiet_enabled=True),
        )
    night = _ist(date(2026, 11, 20), 23)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO push_subscriptions (id, tenant_id, user_id, endpoint, p256dh, auth, "
                "created_at, updated_at) VALUES (:id, :t, :u, :e, :p, :a, :at, :at)"
            ),
            {
                "id": uuid.uuid4(),
                "t": tenant_id,
                "u": owner,
                "e": browser.endpoint,
                "p": push.b64url(browser.public),
                "a": push.b64url(browser.auth),
                "at": night - timedelta(hours=1),
            },
        )
    items = [_item(at=night), _item(at=night + timedelta(minutes=5))]

    async def found(_session: Any, *, since: datetime) -> list[AttentionItem]:
        return items

    monkeypatch.setattr(push_alerts, "candidates", found)
    assert (
        await push_alerts.sweep_one(
            tenant_id,
            first_subscribed_at=night - timedelta(hours=1),
            now=night + timedelta(minutes=6),
        )
        == 0
    )
    assert await _queued_sends(tenant_id) == []

    morning = _ist(date(2026, 11, 21), 8, 1)
    async with admin_session() as directory:
        due = (
            await directory.execute(
                notifications._DUE_TENANTS, {"now": morning, "after": None, "lim": 500}
            )
        ).scalars()
        assert tenant_id in {UUID(str(t)) for t in due}
    assert await notifications.release_one(tenant_id, now=morning) == "released"
    sends = await _queued_sends(tenant_id)
    assert len(sends) == 1 and len(sends[0]["delivery_ids"]) == 2

    service = _PushService()
    monkeypatch.setattr(push, "push_client", service.client)
    assert await push_alerts.send_push({"job_try": 1}, sends[0]) == "sent=1"
    message = browser.read(service.requests[0].content)
    assert message["title"] == "2 alerts waited for you"
    assert message["body"] == "Ravi reached your goal, and 1 more."


async def test_the_phone_sweep_reaches_every_account_when_more_than_a_tick_holds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With more subscribed accounts than one tick reaches, consecutive ticks rotate through
    all of them rather than serving the same first accounts by id every minute."""
    _configure(monkeypatch)
    mine = []
    for _ in range(2):
        tenant_id, _slug, _token = await _make_tenant()
        await _subscribe(tenant_id, _Browser())
        mine.append(tenant_id)
    reached: list[UUID] = []

    async def sweep_one(tenant_id: UUID, **_kw: Any) -> int:
        reached.append(tenant_id)
        return 0

    monkeypatch.setattr(push_alerts, "sweep_one", sweep_one)
    monkeypatch.setattr(push_alerts, "PUSH_TENANTS_PER_TICK", 1)
    async with admin_session() as directory:
        subscribed = len(
            (await directory.execute(text("SELECT 1 FROM push_subscription_scan()"))).all()
        )
    for _ in range(subscribed + 1):
        await push_alerts.sweep_phone_alerts({})
    assert set(mine) <= set(reached)
