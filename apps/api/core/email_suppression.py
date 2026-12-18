"""Which recipient addresses our email provider will not deliver to, read at send time (D-1130).

Resend keeps an account-level suppression list: an address that hard-bounced or marked our
mail as spam is not sent to again, and a send to it is reported later as `email.suppressed`
rather than refused by the send call (resend.com/docs/webhooks/emails/suppressed, read 18 Dec
2026). Without this module a send to such an address returns success and the caller records
a delivery that never happens. `email_suppressions` holds what Resend's signed webhooks told
us (`notifications/email_events.py` writes it); `blocked_state` is the send-time read.

SYNCHRONOUS psycopg, for `alert_records`' reason: `Transport.send` is a blocking call made
on a worker thread (`asyncio.to_thread`) or on the alerting daemon thread, neither of which
has an event loop to await the app's session in. The read FAILS OPEN: an unreachable
database must not stop a sign-in code or a hot-lead email, and sending to a suppressed
address costs nothing but a webhook telling us so again.

Hard rule 6: addresses are never logged here; the recipient's domain is.
"""

from __future__ import annotations

from email.utils import parseaddr
from typing import Any, Final

from apps.api.core.logging import get_logger

log = get_logger(__name__)

#: States in which we stop sending: Resend has suppressed the address, or will.
BLOCKING_STATES: Final = ("hard_bounce", "complaint", "suppressed")
#: States recorded so an operator can see a mailbox struggling, which never stop a send:
#: a temporary bounce or a delayed delivery usually clears on its own.
SOFT_STATES: Final = ("soft_bounce", "delayed")
#: An address that was blocked or soft and is not any more.
CLEARED: Final = "cleared"
STATES: Final = (*BLOCKING_STATES, *SOFT_STATES, CLEARED)

#: Shorter than `alert_records.RECORD_TIMEOUT_S`: this read sits in front of every customer
#: email, and a database that cannot answer in two seconds is one we send past.
LOOKUP_TIMEOUT_S: Final = 2
_CONNECT_KWARGS: Final[dict[str, Any]] = {
    "connect_timeout": LOOKUP_TIMEOUT_S,
    "autocommit": True,
    "options": f"-c statement_timeout={LOOKUP_TIMEOUT_S * 1000}",
}
_LOOKUP: Final = (
    "SELECT state FROM email_suppressions WHERE address = %(address)s AND state = ANY(%(blocking)s)"
)
#: RFC 5321 §4.5.3.1.3 bounds a path at 256 octets; anything longer is not an address.
MAX_ADDRESS_CHARS: Final = 320


def normalize_address(value: str) -> str | None:
    """The bare mailbox, lower-cased, or None when there is none.

    Lower-cased whole, local part included. RFC 5321 lets a server treat the local part as
    case-sensitive, but no mainstream provider does, and the alternative (two rows for
    `Owner@x` and `owner@x`) would let a capitalised copy of a blocked address through.
    """
    address = (parseaddr(value)[1] or value).strip().lower()
    if not address or "@" not in address or len(address) > MAX_ADDRESS_CHARS:
        return None
    return address


def _domain(address: str) -> str:
    return address.rpartition("@")[2] or "unknown"


def blocked_state(to: str) -> str | None:
    """The blocking state recorded for `to`, or None (not blocked, or we could not tell)."""
    address = normalize_address(to)
    if address is None:
        return None
    from apps.api.core.alert_records import sync_dsn

    dsn = sync_dsn()
    if not dsn:
        return None
    try:
        import psycopg

        with psycopg.connect(dsn, **_CONNECT_KWARGS) as conn, conn.cursor() as cur:
            cur.execute(_LOOKUP, {"address": address, "blocking": list(BLOCKING_STATES)})
            row = cur.fetchone()
    except Exception as exc:
        # Broad for `alert_records.record`'s reason: whatever went wrong, the answer is
        # "unknown", and unknown sends.
        log.warning(
            "email_suppression_unchecked",
            extra={"recipient_domain": _domain(address), "error": type(exc).__name__},
        )
        return None
    return str(row[0]) if row is not None else None


__all__ = [
    "BLOCKING_STATES",
    "CLEARED",
    "LOOKUP_TIMEOUT_S",
    "SOFT_STATES",
    "STATES",
    "blocked_state",
    "normalize_address",
]
