"""Making, finding and repairing our webhook at Resend through its API.

`GET /webhooks` (cursor `after`, `has_more`), `POST /webhooks` (`endpoint`, `events`, answers the
`signing_secret`), `GET /webhooks/{id}` (carries `signing_secret`), `PATCH /webhooks/{id}`
(`endpoint`, `events`, `status` enabled or disabled): resend.com/docs/api-reference/webhooks/*,
read 19 Dec 2026.

All of them need a key with Full access, and the key this platform sends mail with is asked to be
a Sending one (`ops/secret_probes.py`), which "can only send emails" (resend.com/docs/
api-reference/api-keys/create-api-key, read 19 Dec 2026). So the operator's one press takes a
Full access key for that request alone: it is never stored, logged or returned.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

import httpx

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.notifications.email_events import SUBSCRIBE_TO

log = get_logger(__name__)

API: Final = "https://api.resend.com/webhooks"
TIMEOUT_S: Final = 10.0
_PAGE: Final = 100
#: Far past any account's webhooks; it only bounds a listing that never says it ended.
_PAGES_MAX: Final = 5


@dataclass(frozen=True, slots=True)
class Registered:
    #: True when the webhook was made now, false when one of ours was found and put right.
    created: bool
    signing_secret: str


def _refused(status: int) -> ProblemError:
    if status in (401, 403):
        return ProblemError.business_rule(
            "resend_key_cannot_manage_webhooks",
            "Resend did not let this key set up email reports.",
            remediation="In Resend, API Keys, make a key with Full access, paste it here, and "
            "delete it there once this is done.",
        )
    return ProblemError(
        kind="dependency",
        code="resend_unreachable",
        title="Resend did not answer as expected",
        detail=f"Resend answered {status}, so nothing was saved here.",
        remediation="Try again in a minute, or set the reports up in Resend by hand.",
    )


async def _call(client: httpx.AsyncClient, method: str, path: str = "", **kw: Any) -> Any:
    try:
        response = await client.request(method, f"{API}{path}", **kw)
    except httpx.HTTPError as exc:
        log.warning("resend_webhooks_unreachable", extra={"error": type(exc).__name__})
        raise _refused(0) from exc
    if response.status_code >= 300:
        raise _refused(response.status_code)
    try:
        body = response.json()
    except ValueError as exc:
        raise _refused(response.status_code) from exc
    return body if isinstance(body, dict) else {}


async def _find(client: httpx.AsyncClient, endpoint: str) -> str | None:
    after: str | None = None
    for _ in range(_PAGES_MAX):
        params = {"limit": str(_PAGE)} | ({"after": after} if after else {})
        listed = await _call(client, "GET", params=params)
        rows = [r for r in listed.get("data") or [] if isinstance(r, dict)]
        for row in rows:
            if row.get("endpoint") == endpoint and isinstance(row.get("id"), str):
                return str(row["id"])
        if not listed.get("has_more") or not rows:
            return None
        after = str(rows[-1].get("id"))
    return None


async def register(*, api_key: str, endpoint: str) -> Registered:
    """Our webhook at Resend, on, at `endpoint`, with exactly the events we act on."""
    async with httpx.AsyncClient(
        timeout=TIMEOUT_S,
        follow_redirects=False,
        headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
    ) as client:
        wanted = {"endpoint": endpoint, "events": list(SUBSCRIBE_TO)}
        found = await _find(client, endpoint)
        if found is None:
            body = await _call(client, "POST", json=wanted)
        else:
            await _call(client, "PATCH", f"/{found}", json={**wanted, "status": "enabled"})
            body = await _call(client, "GET", f"/{found}")
    secret = body.get("signing_secret")
    if not isinstance(secret, str) or not secret:
        raise _refused(200)
    return Registered(created=found is None, signing_secret=secret)


__all__ = ["Registered", "register"]
