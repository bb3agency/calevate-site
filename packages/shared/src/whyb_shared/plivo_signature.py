"""Plivo's own signature over a request it makes to us, `X-Plivo-Signature-V3`.

VERIFIED-VENDOR-DOCS, read 10 Dec 2026: https://www.plivo.com/docs/voice/concepts/signature-validation
("All requests from Plivo's Voice platform to your application server contain
X-Plivo-Signature-V3, X-Plivo-Signature-Ma-V3, and X-Plivo-Signature-V3-Nonce"), and Plivo's own
validator, plivo-python `plivo/utils/signature_v3.py` at master on 10 Dec 2026 (last changed
18 Nov 2026), whose commit of 16 Nov 2026 says Plivo signs audio stream WebSocket connections
the same way, over the stream URL. The page's prose leaves the separators unstated, so the string
signed is built exactly as that validator builds it, and its published vectors are the tests
(`tests/resources/test_signature.py` at 963885bb8f1109eef91fc0bd0b80810d949367b6).

Written here rather than imported: the SDK would bring the whole Plivo client in for forty lines,
and its validator raises on input it does not like where this must only say no. It lives in the
shared package because two deployables check it: the api a stream's opening
(`worker/voice_service`), and voice-runtime every HTTP request (`reliability/carrier_signing`),
which may not import `apps.api.engine`.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from collections.abc import Mapping
from urllib.parse import parse_qs, unquote, urlsplit, urlunsplit

#: The headers, as Plivo names them. V3 is signed with the token of the account or subaccount the
#: call belongs to, Ma-V3 always with the main account's.
SIGNATURE_HEADER = "X-Plivo-Signature-V3"
MAIN_SIGNATURE_HEADER = "X-Plivo-Signature-Ma-V3"
NONCE_HEADER = "X-Plivo-Signature-V3-Nonce"


def _base(url: str, *, post_params: bool) -> str:
    """The URL as Plivo signs it: its path decoded, its query sorted by name, a repeated name
    signed by its first value only."""
    parts = urlsplit(url)
    signed = urlunsplit((parts.scheme, parts.netloc, unquote(parts.path), "", ""))
    query = parse_qs(parts.query, keep_blank_values=True)
    pairs = "&".join(f"{name}={query[name][0]}" for name in sorted(query))
    if pairs or post_params:
        signed += f"?{pairs}"
    if pairs and post_params:
        signed += "."
    return signed


def signed_string(method: str, url: str, params: Mapping[str, str] | None = None) -> str:
    """What Plivo signs before the nonce: the URL, and on a POST every form field after it, sorted
    by name (case-sensitive) and written name then value with nothing between."""
    if method.upper() == "GET" or not params:
        return _base(url, post_params=False)
    return _base(url, post_params=True) + "".join(f"{k}{params[k]}" for k in sorted(params))


def signature(
    token: str, method: str, url: str, nonce: str, params: Mapping[str, str] | None = None
) -> str:
    message = f"{signed_string(method, url, params)}.{nonce}".encode()
    return base64.b64encode(hmac.new(token.encode(), message, hashlib.sha256).digest()).decode()


def signed_by(
    token: str,
    *,
    method: str,
    url: str,
    nonce: str,
    presented: str,
    params: Mapping[str, str] | None = None,
) -> bool:
    """Is one of the comma-separated signatures in `presented` ours? Plivo sends one per active
    token while a token is being rotated. Empty input of any kind is no."""
    if not token or not nonce or not presented:
        return False
    expected = signature(token, method, url, nonce, params).encode()
    return any(hmac.compare_digest(expected, one.strip().encode()) for one in presented.split(","))


__all__ = [
    "MAIN_SIGNATURE_HEADER",
    "NONCE_HEADER",
    "SIGNATURE_HEADER",
    "signature",
    "signed_by",
    "signed_string",
]
