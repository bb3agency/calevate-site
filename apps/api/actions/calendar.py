"""Google Calendar actions — the freebusy/book request builders and the calendar's OAuth.

The platform holds ONE Google Cloud OAuth client (the founder's project); each client
connects their own calendar through it (`oauth.py`, the one flow every connection uses), and
the refresh token is stored as a per-tenant `integration_credentials` row (kind
`google_calendar`). In-call the executor mints an access token from it and then queries
free/busy or inserts an event.

VERIFIED-VENDOR-DOCS, read 9 Oct 2026:

  * Scopes: `calendar.events` ("View and edit events on all your calendars") and
    `calendar.freebusy` ("View your availability in your calendars"),
    developers.google.com/workspace/calendar/api/auth. freeBusy.query accepts
    `calendar.freebusy`; events.insert accepts `calendar.events`.
  * Free/busy: `POST https://www.googleapis.com/calendar/v3/freeBusy` with `timeMin`,
    `timeMax` (RFC 3339), optional `timeZone` (default UTC) and `items[].id`; the answer is
    `calendars.{id}.busy[]` with an inclusive `start` and exclusive `end`
    (…/calendar/api/v3/reference/freebusy/query).
  * Book: `POST …/calendars/{calendarId}/events`, `start`/`end` each with `dateTime`
    (RFC 3339, offset required unless `timeZone` is given) and `timeZone` (IANA name);
    `sendUpdates` is `all`, `externalOnly` or `none` (…/reference/events/insert).
  * An event's `id` may be chosen by us when it is created: base32hex characters (`a-v`,
    `0-9`), 5 to 1024 long, unique per calendar (…/reference/events/insert, read 18 Dec
    2026). A second insert under a taken id answers 409 `duplicate`, "The requested
    identifier already exists" (…/calendar/api/guides/errors, read 18 Dec 2026).
  * `GET …/calendars/{calendarId}/events/{eventId}` reads one event; `get` "always returns"
    a deleted one, with `status: cancelled` (…/v3/reference/events, read 18 Dec 2026), and
    `calendar.events` is among the scopes it accepts (…/reference/events/get, same day).

EXTERNAL BLOCKER: nothing here is live until `GOOGLE_OAUTH_CLIENT_ID/SECRET/REDIRECT_URI`
are set (OPERATIONS gate A-1). `calendar_configured()` gates every route so it refuses
cleanly rather than half-working.
"""

from __future__ import annotations

import base64
import hashlib
from datetime import datetime
from typing import Final
from urllib.parse import quote
from uuid import UUID

from apps.api.actions import oauth
from apps.api.actions.schema import PreparedRequest
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.crm.performance import IST_ZONE

log = get_logger(__name__)

#: Read availability, insert events — no full `calendar` scope, which could delete anything.
CALENDAR_SCOPES = oauth.GOOGLE_CALENDAR_SCOPES

#: Every caller of ours is in India; the calendar is asked and written in India time.
CALENDAR_TIME_ZONE: Final = IST_ZONE

_API_BASE = "https://www.googleapis.com/calendar/v3"


def calendar_configured() -> bool:
    """Whether the platform Google OAuth client exists. False disables every calendar path."""
    s = get_settings()
    return bool(
        s.google_oauth_client_id and s.google_oauth_client_secret and s.google_oauth_redirect_uri
    )


def build_freebusy(
    *, calendar_id: str, time_min: str, time_max: str, access_token: str
) -> PreparedRequest:
    """Busy intervals over a window, asked in India time so the answer reads in it
    (freebusy/query: `timeZone` optional, default UTC; `calendars.{id}.busy[]` start
    inclusive, end exclusive)."""
    return PreparedRequest(
        method="POST",
        url=f"{_API_BASE}/freeBusy",
        headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
        json_body={
            "timeMin": time_min,
            "timeMax": time_max,
            "timeZone": CALENDAR_TIME_ZONE,
            "items": [{"id": calendar_id}],
        },
    )


def build_book(
    *,
    calendar_id: str,
    start: str,
    end: str,
    summary: str,
    access_token: str,
    description: str | None = None,
    event_id: str | None = None,
) -> PreparedRequest:
    """Insert an event (events/insert). `start.dateTime` carries an offset and `timeZone`
    is the IANA name, so Google stores it in India time; `sendUpdates=none` because the
    event has no attendees we could invite — the caller is confirmed on the call."""
    body: dict[str, object] = {
        "summary": summary,
        "start": {"dateTime": start, "timeZone": CALENDAR_TIME_ZONE},
        "end": {"dateTime": end, "timeZone": CALENDAR_TIME_ZONE},
    }
    if description:
        body["description"] = description
    if event_id:
        body["id"] = event_id
    return PreparedRequest(
        method="POST",
        url=f"{_API_BASE}/calendars/{quote(calendar_id, safe='')}/events?sendUpdates=none",
        headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
        json_body=body,
    )


def booking_event_id(tool_id: UUID, call_ref: str, start: datetime, end: datetime) -> str:
    """The id one call's booking of one slot is created under, the same every time it is
    asked for. A repeat of the booking (the model asking again in other words, a lost answer)
    then finds its own event instead of reading its own slot as taken by someone else, and an
    insert that did land the first time cannot land twice."""
    key = f"{tool_id}\x00{call_ref}\x00{start.timestamp():.0f}\x00{end.timestamp():.0f}"
    digest = hashlib.sha256(key.encode()).digest()
    return base64.b32hexencode(digest).decode().rstrip("=").lower()


def build_get_event(*, calendar_id: str, event_id: str, access_token: str) -> PreparedRequest:
    """Read one event (events/get), to recognise a booking this call already made."""
    return PreparedRequest(
        method="GET",
        url=(
            f"{_API_BASE}/calendars/{quote(calendar_id, safe='')}/events/{quote(event_id, safe='')}"
        ),
        headers={"Authorization": f"Bearer {access_token}"},
    )


__all__ = [
    "CALENDAR_SCOPES",
    "CALENDAR_TIME_ZONE",
    "booking_event_id",
    "build_book",
    "build_freebusy",
    "build_get_event",
    "calendar_configured",
]
