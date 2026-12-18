"""Phone alerts by Web Push (D-1054): the protocol, the device rows, and what one alert says.

THE PROTOCOL, written against the standards rather than through a library:

* **Message encryption, RFC 8291** (`encrypt`): ECDH between a fresh P-256 key and the
  browser's `p256dh` key, HKDF with the browser's `auth` secret, then one `aes128gcm` record
  (RFC 8188) with the 0x02 delimiter. `tests/push_notifications_test.py` reproduces the RFC's
  Appendix A vector byte for byte.
* **Server identification, RFC 8292 VAPID** (`vapid_authorization`): an ES256 JWT whose `aud`
  is the push service's origin, `exp` under 24 hours and `sub` our contact, sent as
  `Authorization: vapid t=<jwt>, k=<public key>`.
* **Delivery, RFC 8030** (`send`): a POST with `TTL`, `Urgency` and a `Topic` that lets the
  push service replace a message still waiting with its newer copy.

Why no `pywebpush`: it requires `aiohttp` and `requests` (seven packages new to this tree) for
what is two HTTP headers and forty lines on `cryptography`, which is already here; and its
encryption dependency, `http-ece`, publishes only a source distribution, so installing it runs
a build. The RFC vector test is the proof the hand-written half is right.

WHERE A MESSAGE MAY GO (`validated_endpoint`). The endpoint is a URL the browser hands us and
the worker then POSTs to, so it is a server-side request a signed-in person chooses. Only HTTPS
on the default port at a known push service is accepted (the hosts every current browser uses,
as listed by pushpad/known-push-services and used the same way by ntfy's server): anything else
is refused at the route, and the worker checks again before sending.

WHAT A MESSAGE SAYS. The bell's own title and detail for the same item, which name a person by
their captured name and never by number (`crm/attention.hot_leads` says why), plus the console
link. No phone number and no transcript, ever (hard rule 6).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import struct
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any, Final, Literal
from urllib.parse import urlsplit
from uuid import UUID

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.config import Settings

from apps.api.billing.plans import IST
from apps.api.core.errors import ProblemError
from apps.api.core.schemas import Instant
from apps.api.db.base import uuid7

#: The attention kinds that reach a phone, as rows of the alert table. The three that are
#: always on, plus the one a person may switch off.
PUSH_ATTENTION_KINDS: Final[dict[str, str]] = {
    "lead_hot": "hot_lead",
    "credit_low": "credit_low",
    "inbound_stopped": "inbound_stopped",
    "call_failed": "call_failed",
}

#: Devices one person may hold on one account. A new one past this replaces their oldest, so
#: a person who reinstalls the app on a new phone never meets a refusal.
MAX_DEVICES_PER_PERSON: Final = 10
#: How long a push service keeps a message for a phone that is off. An alert older than this
#: is on the bell, where it belongs.
TTL_SECONDS: Final = 4 * 60 * 60
#: RFC 8292 §2: `exp` at most 24 hours ahead.
VAPID_TOKEN_SECONDS: Final = 12 * 60 * 60
#: One aes128gcm record. Push services accept at least 4096 octets of body (RFC 8030 §7.2);
#: the header takes 86 and the tag and delimiter 17.
RECORD_SIZE: Final = 4096
MAX_PLAINTEXT: Final = 3000
SEND_TIMEOUT_S: Final = 10.0

#: Push services this server will POST to: exact hosts, and dot-bounded suffixes.
PUSH_HOSTS: Final[frozenset[str]] = frozenset(
    {"fcm.googleapis.com", "android.googleapis.com", "updates.push.services.mozilla.com"}
)
PUSH_HOST_SUFFIXES: Final[tuple[str, ...]] = (".push.apple.com", ".notify.windows.com")


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


# --- VAPID ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Vapid:
    private_key: ec.EllipticCurvePrivateKey
    #: The uncompressed public point, base64url: the browser's `applicationServerKey` and
    #: the `k` of every Authorization header.
    public_key: str
    subject: str


def vapid_from(settings: Settings) -> Vapid | None:
    """The signing key and contact, or None while either is unset (phone alerts are off)."""
    if not settings.vapid_private_key or not settings.vapid_subject:
        return None
    scalar = int.from_bytes(b64url_decode(settings.vapid_private_key), "big")
    key = ec.derive_private_key(scalar, ec.SECP256R1())
    point = key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    return Vapid(private_key=key, public_key=b64url(point), subject=settings.vapid_subject)


#: Signed tokens per (push service origin, contact, public key): the token and when it was
#: minted. Apple's push service asks for a JWT to be refreshed no more than once an hour
#: ("Sending web push notifications in web apps and browsers", developer.apple.com, read
#: 18 Dec 2026), so a token is reused for this long rather than signed again per message.
VAPID_REUSE_SECONDS: Final = 6 * 60 * 60
_vapid_tokens: dict[tuple[str, str, str], tuple[str, int]] = {}


def vapid_authorization(endpoint: str, vapid: Vapid, *, now: datetime) -> str:
    parts = urlsplit(endpoint)
    aud = f"{parts.scheme}://{parts.netloc}"
    at = int(now.timestamp())
    cache_key = (aud, vapid.subject, vapid.public_key)
    cached = _vapid_tokens.get(cache_key)
    if cached is not None and 0 <= at - cached[1] < VAPID_REUSE_SECONDS:
        token = cached[0]
    else:
        claims = {"aud": aud, "exp": at + VAPID_TOKEN_SECONDS, "sub": vapid.subject}
        token = jwt.encode(claims, vapid.private_key, algorithm="ES256")
        _vapid_tokens[cache_key] = (token, at)
    return f"vapid t={token}, k={vapid.public_key}"


# --- RFC 8291 ---------------------------------------------------------------------------


def _hmac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


def encrypt(
    plaintext: bytes,
    *,
    p256dh: str,
    auth: str,
    sender: ec.EllipticCurvePrivateKey | None = None,
    salt: bytes | None = None,
) -> bytes:
    """One aes128gcm body for one browser. `sender` and `salt` are fresh per message; the
    parameters exist so the RFC's vector can be reproduced."""
    if len(plaintext) > MAX_PLAINTEXT:
        raise ValueError("push message too long")
    ua_public = b64url_decode(p256dh)
    auth_secret = b64url_decode(auth)
    as_key = sender or ec.generate_private_key(ec.SECP256R1())
    as_public = as_key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    ua_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    ecdh_secret = as_key.exchange(ec.ECDH(), ua_key)
    prk_key = _hmac(auth_secret, ecdh_secret)
    ikm = _hmac(prk_key, b"WebPush: info\x00" + ua_public + as_public + b"\x01")
    salt = salt if salt is not None else os.urandom(16)
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    record = AESGCM(cek).encrypt(nonce, plaintext + b"\x02", None)
    return salt + struct.pack("!IB", RECORD_SIZE, len(as_public)) + as_public + record


# --- where a message may go -------------------------------------------------------------


def endpoint_allowed(endpoint: str) -> bool:
    try:
        parts = urlsplit(endpoint)
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return (
        parts.scheme == "https"
        and port in (None, 443)
        and not parts.username
        and not parts.password
        and (host in PUSH_HOSTS or any(host.endswith(s) for s in PUSH_HOST_SUFFIXES))
    )


def validated_endpoint(endpoint: str) -> str:
    if not endpoint_allowed(endpoint):
        raise ProblemError(
            kind="validation",
            code="push_endpoint_refused",
            title="This browser's alert address is not one we send to",
            detail="Phone alerts work from Chrome, Edge, Firefox and Safari.",
            remediation="Open the console in one of those browsers and turn phone alerts on there.",
        )
    return endpoint


# --- one message ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PushMessage:
    title: str
    body: str
    #: The console path a tap opens.
    url: str
    #: The notification's tag: a second copy of the same alert replaces the first quietly.
    tag: str
    urgent: bool = True

    def payload(self) -> bytes:
        return json.dumps(
            {"title": self.title, "body": self.body, "url": self.url, "tag": self.tag},
            ensure_ascii=False,
        ).encode()

    def topic(self) -> str:
        """RFC 8030 §5.4: at most 32 base64url characters."""
        return b64url(hashlib.sha256(self.tag.encode()).digest())[:32]


SendOutcome = Literal["sent", "gone", "retry", "refused"]


async def send(
    client: httpx.AsyncClient,
    *,
    endpoint: str,
    p256dh: str,
    auth: str,
    message: PushMessage,
    vapid: Vapid,
    now: datetime | None = None,
) -> tuple[SendOutcome, int | None]:
    """POST one message. `gone` (404/410) means the subscription is dead and must be deleted;
    `retry` is a timeout, 429 or 5xx; `refused` is anything else the push service rejected."""
    if not endpoint_allowed(endpoint):
        return "refused", None
    body = encrypt(message.payload(), p256dh=p256dh, auth=auth)
    headers = {
        "Authorization": vapid_authorization(endpoint, vapid, now=now or datetime.now(UTC)),
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
        "TTL": str(TTL_SECONDS),
        "Urgency": "high" if message.urgent else "normal",
        "Topic": message.topic(),
    }
    try:
        response = await client.post(endpoint, content=body, headers=headers)
    except httpx.HTTPError:
        return "retry", None
    status = response.status_code
    if 200 <= status < 300:
        return "sent", status
    if status in (404, 410):
        return "gone", status
    if status == 429 or status >= 500:
        return "retry", status
    return "refused", status


def push_client() -> httpx.AsyncClient:
    # No redirects: a push service answers in place, and following one would let a 3xx
    # carry the request somewhere the allow-list never saw.
    return httpx.AsyncClient(timeout=SEND_TIMEOUT_S, follow_redirects=False)


# --- devices ----------------------------------------------------------------------------

PauseFor = Literal["hour", "today", "off"]


class PushKeysIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    p256dh: str = Field(min_length=80, max_length=128, pattern=r"^[A-Za-z0-9_-]+=*$")
    auth: str = Field(min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+=*$")


class PushDeviceIn(BaseModel):
    """The browser's `PushSubscription.toJSON()`, plus a short name for the device."""

    model_config = ConfigDict(extra="ignore")

    endpoint: str = Field(min_length=1, max_length=2048)
    keys: PushKeysIn
    #: Our own words for the device, chosen by the page ("Chrome on Android").
    label: str | None = Field(default=None, max_length=60)


class PushPauseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pause: PauseFor


class PushDeviceOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    label: str | None
    paused_until: Instant | None
    created_at: Instant
    last_sent_at: Instant | None


class PushStatusOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: False while the platform has no signing key or contact: phone alerts are off for now.
    available: bool
    #: The browser's `applicationServerKey`, when available.
    public_key: str | None
    #: This person's devices on this account, newest first. At most MAX_DEVICES_PER_PERSON.
    devices: list[PushDeviceOut]


class PushTestOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: False when a test to this device was already sent in the last minute.
    queued: bool


_DEVICE_COLUMNS: Final = "id, label, paused_until, created_at, last_sent_at"


def _device(row: Row[Any]) -> PushDeviceOut:
    return PushDeviceOut(
        id=row[0], label=row[1], paused_until=row[2], created_at=row[3], last_sent_at=row[4]
    )


async def devices(session: AsyncSession, *, user_id: UUID) -> list[PushDeviceOut]:
    rows = (
        await session.execute(
            text(
                f"SELECT {_DEVICE_COLUMNS} FROM push_subscriptions WHERE user_id = :uid "
                "ORDER BY created_at DESC, id DESC LIMIT :lim"
            ),
            {"uid": user_id, "lim": MAX_DEVICES_PER_PERSON},
        )
    ).all()
    return [_device(r) for r in rows]


async def status(
    session: AsyncSession, *, user_id: UUID | None, settings: Settings
) -> PushStatusOut:
    vapid = vapid_from(settings)
    return PushStatusOut(
        available=vapid is not None,
        public_key=vapid.public_key if vapid else None,
        devices=[] if user_id is None else await devices(session, user_id=user_id),
    )


def unavailable() -> ProblemError:
    return ProblemError(
        kind="business_rule",
        code="push_unavailable",
        title="Phone alerts are not switched on yet",
        detail=(
            "WHYB Voice has not finished setting up phone alerts. Email and the bell still work."
        ),
        remediation="Try again later.",
    )


async def save_device(
    session: AsyncSession, *, tenant_id: UUID, user_id: UUID, payload: PushDeviceIn
) -> PushDeviceOut:
    """Add this browser, or move it to this person if somebody else on the account had it.
    The keys are replaced: a browser that subscribed again holds new ones."""
    endpoint = validated_endpoint(payload.endpoint)
    row = (
        await session.execute(
            text(
                "INSERT INTO push_subscriptions (id, tenant_id, user_id, endpoint, p256dh, auth, "
                "label, created_at, updated_at) VALUES (:id, :tid, :uid, :ep, :p, :a, :label, "
                "now(), now()) ON CONFLICT (tenant_id, endpoint) DO UPDATE SET "
                "user_id = EXCLUDED.user_id, p256dh = EXCLUDED.p256dh, auth = EXCLUDED.auth, "
                "label = EXCLUDED.label, paused_until = NULL, updated_at = now() "
                f"RETURNING {_DEVICE_COLUMNS}"
            ),
            {
                "id": uuid7(),
                "tid": tenant_id,
                "uid": user_id,
                "ep": endpoint,
                "p": payload.keys.p256dh,
                "a": payload.keys.auth,
                "label": payload.label,
            },
        )
    ).one()
    # Past the cap, the oldest of this person's devices goes.
    await session.execute(
        text(
            "DELETE FROM push_subscriptions WHERE user_id = :uid AND id NOT IN ("
            "SELECT id FROM push_subscriptions WHERE user_id = :uid "
            "ORDER BY created_at DESC, id DESC LIMIT :lim)"
        ),
        {"uid": user_id, "lim": MAX_DEVICES_PER_PERSON},
    )
    return _device(row)


def pause_until(pause: PauseFor, *, now: datetime) -> datetime | None:
    if pause == "off":
        return None
    if pause == "hour":
        return now + timedelta(hours=1)
    tomorrow = now.astimezone(IST).date() + timedelta(days=1)
    return datetime.combine(tomorrow, time.min, tzinfo=IST).astimezone(UTC)


async def pause_device(
    session: AsyncSession, *, user_id: UUID, device_id: UUID, pause: PauseFor
) -> PushDeviceOut:
    row = (
        await session.execute(
            text(
                "UPDATE push_subscriptions SET paused_until = :until, updated_at = now() "
                f"WHERE id = :id AND user_id = :uid RETURNING {_DEVICE_COLUMNS}"
            ),
            {"id": device_id, "uid": user_id, "until": pause_until(pause, now=datetime.now(UTC))},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Device")
    return _device(row)


async def remove_device(session: AsyncSession, *, user_id: UUID, device_id: UUID) -> None:
    gone = (
        await session.execute(
            text("DELETE FROM push_subscriptions WHERE id = :id AND user_id = :uid RETURNING id"),
            {"id": device_id, "uid": user_id},
        )
    ).first()
    if gone is None:
        raise ProblemError.not_found("Device")


async def own_device(session: AsyncSession, *, user_id: UUID, device_id: UUID) -> None:
    found = (
        await session.execute(
            text("SELECT 1 FROM push_subscriptions WHERE id = :id AND user_id = :uid"),
            {"id": device_id, "uid": user_id},
        )
    ).first()
    if found is None:
        raise ProblemError.not_found("Device")


__all__ = [
    "MAX_DEVICES_PER_PERSON",
    "PUSH_ATTENTION_KINDS",
    "PushDeviceIn",
    "PushDeviceOut",
    "PushMessage",
    "PushPauseIn",
    "PushStatusOut",
    "PushTestOut",
    "Vapid",
    "b64url",
    "b64url_decode",
    "devices",
    "encrypt",
    "endpoint_allowed",
    "own_device",
    "pause_device",
    "pause_until",
    "push_client",
    "remove_device",
    "save_device",
    "send",
    "status",
    "unavailable",
    "validated_endpoint",
    "vapid_authorization",
    "vapid_from",
]
