"""Svix webhook signatures, the scheme Resend signs its webhooks with (D-1130).

Resend sends `svix-id`, `svix-timestamp` and `svix-signature` and says to verify over the raw
body (resend.com/docs/dashboard/webhooks/verify-webhooks-requests, read 18 Dec 2026). The
construction is Svix's (docs.svix.com/receiving/verifying-payloads/how-manual, read 18 Dec
2026): the secret is the base64 part after `whsec_`; the signed content is
`{svix-id}.{svix-timestamp}.{raw body}`; the signature is base64 HMAC-SHA256; the header is a
space-separated list of `v1,<signature>` entries, any one of which may match (Resend signs
with the old and new secret while a rotation overlaps); compare in constant time.

The five-minute tolerance, both directions, is the reference library's
(`standard-webhooks/libraries/python/standardwebhooks/webhooks.py`, `webhook_tolerance =
timedelta(minutes=5)`, read 18 Dec 2026); Svix's prose leaves the value to the receiver.

Our own few lines rather than the `svix` package: one HMAC is not worth a dependency
(hard rule 9), and `transport.py` made the same call about Resend's SDK.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
from typing import Final, Literal

SECRET_PREFIX: Final = "whsec_"
SIGNATURE_VERSION: Final = "v1"
TOLERANCE_S: Final = 5 * 60
#: Bounds on what an unauthenticated caller can make us split and compare.
MAX_SIGNATURES: Final = 8
MAX_HEADER_CHARS: Final = 1024

Verdict = Literal["ok", "malformed", "stale", "mismatch", "no_secret"]


def _key(secret: str) -> bytes | None:
    raw = secret.strip()
    if raw.startswith(SECRET_PREFIX):
        raw = raw[len(SECRET_PREFIX) :]
    try:
        key = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        return None
    return key or None


def sign(*, secret: str, msg_id: str, timestamp: int, body: bytes) -> str:
    """The `v1,<base64>` signature Svix would send: for our own self-test (`ops/webhook_status`)."""
    key = _key(secret)
    if key is None:
        raise ValueError("not a Svix signing secret")
    digest = hmac.new(key, f"{msg_id}.{timestamp}.".encode() + body, hashlib.sha256).digest()
    return f"{SIGNATURE_VERSION},{base64.b64encode(digest).decode()}"


def verify(
    *,
    secret: str | None,
    msg_id: str | None,
    timestamp: str | None,
    signature: str | None,
    body: bytes,
    now: float,
) -> Verdict:
    """Whether this delivery was signed with `secret`, and if not, which check refused it."""
    if not secret:
        return "no_secret"
    key = _key(secret)
    if key is None:
        return "no_secret"
    if not msg_id or not timestamp or not signature or len(signature) > MAX_HEADER_CHARS:
        return "malformed"
    if (
        len(msg_id) > 256
        or len(timestamp) > 12
        or not timestamp.isascii()
        or not timestamp.isdigit()
    ):
        return "malformed"
    sent_at = int(timestamp)
    if abs(now - sent_at) > TOLERANCE_S:
        return "stale"
    # The header's own digits, not `sent_at` re-rendered: the sender signed the string.
    expected = hmac.new(key, f"{msg_id}.{timestamp}.".encode() + body, hashlib.sha256).digest()
    expected_b64 = base64.b64encode(expected)
    for entry in signature.split(" ")[:MAX_SIGNATURES]:
        version, _, value = entry.partition(",")
        if version != SIGNATURE_VERSION or not value:
            continue
        if hmac.compare_digest(expected_b64, value.encode()):
            return "ok"
    return "mismatch"


__all__ = ["SECRET_PREFIX", "TOLERANCE_S", "Verdict", "sign", "verify"]
