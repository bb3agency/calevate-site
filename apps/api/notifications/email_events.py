"""Resend's delivery-outcome webhooks, turned into one state per recipient address (D-1130).

The event types and their fields are Resend's (resend.com/docs/dashboard/webhooks/event-types
and the per-event pages under resend.com/docs/webhooks/, read 18 Dec 2026):

* `email.bounced`: `data.bounce.type` is `Permanent` or `Temporary`, with a `subType` such as
  `Suppressed` or `MessageRejected`. Permanent is a hard bounce and blocks; Temporary, or a type
  Resend has not documented, is a soft bounce and does not.
* `email.complained`: the recipient marked the email as spam. Blocks.
* `email.suppressed`: Resend did not send because the address is on the account's suppression
  list (`data.suppressed.type`, e.g. `OnAccountSuppressionList`). Blocks.
* `email.delivery_delayed`: a temporary delivery problem. Recorded, never blocks.
* `email.delivered`: clears a soft bounce or a delay, never a block.
* `email.failed`: the send itself failed (`data.failed.reason`, e.g. a quota). Not about the
  address, so it is logged by email id and changes no row.
* `suppression.added` (`data.email`, `data.origin`: `bounce`, `complaint` or `manual`) blocks;
  `suppression.removed` clears.

Every row is keyed by the bare lower-cased address. The webhook receiver passes only the
fields read here (`slim`): no subject, no tags, no provider message text.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from email.utils import parseaddr
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.config import EmailPurpose, email_sender

from apps.api.core.email_suppression import (
    BLOCKING_STATES,
    CLEARED,
    SOFT_STATES,
    normalize_address,
)
from apps.api.core.transport import SENDER_NAMES
from apps.api.db.base import uuid7

#: Events that move an address's state.
ADDRESS_EVENTS: Final = frozenset(
    {
        "email.bounced",
        "email.complained",
        "email.suppressed",
        "email.delivery_delayed",
        "email.delivered",
        "suppression.added",
        "suppression.removed",
    }
)
#: Events taken but only logged.
NOTED_EVENTS: Final = frozenset({"email.failed"})
HANDLED_EVENTS: Final = ADDRESS_EVENTS | NOTED_EVENTS
#: The events the founder ticks in Resend for this endpoint (`runbooks/email-bounces.md`).
SUBSCRIBE_TO: Final = tuple(sorted(HANDLED_EVENTS))

#: Resend's `to` holds 1 to 50 addresses (`transport.py`, READ AT SOURCE); we send one.
MAX_RECIPIENTS: Final = 50
_CODE_CHARS: Final = 64

#: Transitions that are not a state of their own.
DELIVERED: Final = "delivered"
REMOVED: Final = "removed"

_SUPPRESSION_ORIGIN: Final = {"bounce": "hard_bounce", "complaint": "complaint"}


def _code(value: Any) -> str | None:
    return value[:_CODE_CHARS] if isinstance(value, str) and value else None


def slim(payload: Any) -> dict[str, Any] | None:
    """The part of a delivery this module reads, or None when the event is not one we take."""
    if not isinstance(payload, dict):
        return None
    kind = payload.get("type")
    data = payload.get("data")
    if kind not in HANDLED_EVENTS or not isinstance(data, dict):
        return None
    out: dict[str, Any] = {"type": kind, "created_at": _code(payload.get("created_at"))}
    kept: dict[str, Any] = {}
    to = data.get("to")
    if isinstance(to, list):
        kept["to"] = [a[:320] for a in to[:MAX_RECIPIENTS] if isinstance(a, str)]
    for key in ("email_id", "origin"):
        code = _code(data.get(key))
        if code is not None:
            kept[key] = code
    suppressed = data.get("email")
    if isinstance(suppressed, str):
        kept["email"] = suppressed[:320]
    sender = data.get("from")
    if isinstance(sender, str):
        kept["from"] = sender[:400]
    bounce = data.get("bounce")
    if isinstance(bounce, dict):
        kept["bounce"] = {
            "type": _code(bounce.get("type")),
            "subType": _code(bounce.get("subType")),
        }
    out["data"] = kept
    return out


@dataclass(frozen=True, slots=True)
class Outcome:
    """One address and what one event says about it."""

    address: str
    #: A state in `core/email_suppression.STATES` minus `cleared`, or DELIVERED / REMOVED.
    kind: str
    event: str
    occurred_at: datetime
    bounce_type: str | None = None
    bounce_subtype: str | None = None
    purpose: str | None = None
    provider_email_id: str | None = None


def _instant(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def purpose_of(sender: str | None, settings: Any) -> str | None:
    """Which of our senders wrote the From, when exactly one does.

    Purposes may share one mailbox (`support@` by default), so the display name is part of
    the match; SECURITY and NOTIFICATIONS share both and stay unknown.
    """
    if not sender:
        return None
    name, address = parseaddr(sender)
    address = address.lower()
    matches = [
        purpose.value
        for purpose in EmailPurpose
        if (parseaddr(email_sender(settings, purpose))[1] or "").lower() == address
        and SENDER_NAMES[purpose] == name
    ]
    return matches[0] if len(matches) == 1 else None


def _kind(event: str, data: dict[str, Any]) -> str | None:
    if event == "email.bounced":
        bounce = data.get("bounce") or {}
        return "hard_bounce" if bounce.get("type") == "Permanent" else "soft_bounce"
    if event == "suppression.added":
        return _SUPPRESSION_ORIGIN.get(str(data.get("origin")), "suppressed")
    return {
        "email.complained": "complaint",
        "email.suppressed": "suppressed",
        "email.delivery_delayed": "delayed",
        "email.delivered": DELIVERED,
        "suppression.removed": REMOVED,
    }.get(event)


def outcomes(event: dict[str, Any], settings: Any) -> list[Outcome]:
    """Every address this (slimmed) event moves. Empty for `email.failed` and bad input."""
    name = event.get("type")
    data = event.get("data")
    occurred_at = _instant(event.get("created_at"))
    if name not in ADDRESS_EVENTS or not isinstance(data, dict) or occurred_at is None:
        return []
    kind = _kind(str(name), data)
    if kind is None:
        return []
    if str(name).startswith("suppression."):
        raw = [data.get("email")]
    else:
        raw = list(data.get("to") or [])
    bounce = data.get("bounce") or {}
    purpose = purpose_of(data.get("from"), settings)
    seen: dict[str, Outcome] = {}
    for value in raw:
        address = normalize_address(value) if isinstance(value, str) else None
        if address is None or address in seen:
            continue
        seen[address] = Outcome(
            address=address,
            kind=kind,
            event=str(name),
            occurred_at=occurred_at,
            bounce_type=_code(bounce.get("type")),
            bounce_subtype=_code(bounce.get("subType")),
            purpose=purpose,
            provider_email_id=_code(data.get("email_id")),
        )
    return list(seen.values())


def transition(before: str | None, kind: str) -> tuple[str, str | None] | None:
    """The state after `kind` lands on `before`, and who cleared it; None leaves the row be.

    A soft event never downgrades a block. A delivery clears only a soft state: Resend does
    not deliver to an address it suppresses, so a block is lifted only by `suppression.removed`
    or by the owner asking to try again.
    """
    if kind in BLOCKING_STATES:
        return kind, None
    if kind in SOFT_STATES:
        return (before, None) if before in BLOCKING_STATES else (kind, None)
    if kind == DELIVERED:
        return (CLEARED, "delivered") if before in SOFT_STATES else None
    if kind == REMOVED:
        return (CLEARED, "provider") if before is not None and before != CLEARED else None
    return None


@dataclass(frozen=True, slots=True)
class Applied:
    before: str | None
    after: str | None
    #: True when this event moved the address INTO a blocking state.
    newly_blocked: bool


_LOCK = text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))")
_READ = text("SELECT state, last_event_at FROM email_suppressions WHERE address = :address")
_UPSERT = text(
    "INSERT INTO email_suppressions (id, address, state, bounce_type, bounce_subtype, purpose, "
    "provider_email_id, last_event, last_event_at, blocked_at, cleared_at, cleared_by) "
    "VALUES (:id, :address, :state, :bounce_type, :bounce_subtype, :purpose, "
    ":email_id, :event, :at, :blocked_at, :cleared_at, :cleared_by) "
    "ON CONFLICT (address) DO UPDATE SET state = EXCLUDED.state, "
    "bounce_type = COALESCE(EXCLUDED.bounce_type, email_suppressions.bounce_type), "
    "bounce_subtype = COALESCE(EXCLUDED.bounce_subtype, email_suppressions.bounce_subtype), "
    "purpose = COALESCE(EXCLUDED.purpose, email_suppressions.purpose), "
    "provider_email_id = COALESCE(EXCLUDED.provider_email_id, "
    "email_suppressions.provider_email_id), "
    "last_event = EXCLUDED.last_event, last_event_at = EXCLUDED.last_event_at, "
    "blocked_at = COALESCE(EXCLUDED.blocked_at, email_suppressions.blocked_at), "
    "cleared_at = EXCLUDED.cleared_at, cleared_by = EXCLUDED.cleared_by, "
    "events = LEAST(email_suppressions.events + 1, 32000), updated_at = now()"
)


async def apply_outcome(session: AsyncSession, outcome: Outcome) -> Applied:
    """Move one address under an advisory lock on it, ignoring an event older than its row's.

    The lock rather than a CAS on the row: the first event for an address has no row to
    compare against, and two first events racing would both think they opened the block.
    """
    await session.execute(_LOCK, {"key": f"email_suppression:{outcome.address}"})
    row = (await session.execute(_READ, {"address": outcome.address})).first()
    before = str(row[0]) if row is not None else None
    if row is not None and row[1] > outcome.occurred_at:
        return Applied(before=before, after=before, newly_blocked=False)
    moved = transition(before, outcome.kind)
    if moved is None:
        return Applied(before=before, after=before, newly_blocked=False)
    after, cleared_by = moved
    newly_blocked = after in BLOCKING_STATES and before not in BLOCKING_STATES
    await session.execute(
        _UPSERT,
        {
            "id": uuid7(),
            "address": outcome.address,
            "state": after,
            "bounce_type": outcome.bounce_type,
            "bounce_subtype": outcome.bounce_subtype,
            "purpose": outcome.purpose,
            "email_id": outcome.provider_email_id,
            "event": outcome.event,
            "at": outcome.occurred_at,
            "blocked_at": outcome.occurred_at if newly_blocked else None,
            "cleared_at": outcome.occurred_at if after == CLEARED else None,
            "cleared_by": cleared_by,
        },
    )
    return Applied(before=before, after=after, newly_blocked=newly_blocked)


@dataclass(frozen=True, slots=True)
class BlockedAddress:
    address: str
    state: str
    since: datetime | None


async def blocked_among(session: AsyncSession, addresses: list[str]) -> list[BlockedAddress]:
    """Which of `addresses` are blocked. Only ever asked about addresses the caller holds."""
    wanted = sorted({a for a in (normalize_address(v) for v in addresses) if a})
    if not wanted:
        return []
    rows = (
        await session.execute(
            text(
                "SELECT address, state, blocked_at FROM email_suppressions "
                "WHERE address = ANY(:addresses) AND state = ANY(:blocking) ORDER BY address"
            ),
            {"addresses": wanted, "blocking": list(BLOCKING_STATES)},
        )
    ).all()
    return [BlockedAddress(address=str(r[0]), state=str(r[1]), since=r[2]) for r in rows]


async def clear_by_owner(session: AsyncSession, address: str) -> bool:
    """The owner says the mailbox works again: send to it again. False if it was not blocked.

    Stamped with `now()` as its event time, so a retried old bounce cannot re-block it; a NEW
    suppression from Resend after this does, which is the honest outcome.
    """
    normalized = normalize_address(address)
    if normalized is None:
        return False
    await session.execute(_LOCK, {"key": f"email_suppression:{normalized}"})
    row = (
        await session.execute(
            text(
                "UPDATE email_suppressions SET state = 'cleared', cleared_at = now(), "
                "cleared_by = 'owner', last_event = 'owner.retry', last_event_at = now(), "
                "updated_at = now() WHERE address = :address AND state = ANY(:blocking) "
                "RETURNING id"
            ),
            {"address": normalized, "blocking": list(BLOCKING_STATES)},
        )
    ).first()
    return row is not None


__all__ = [
    "ADDRESS_EVENTS",
    "HANDLED_EVENTS",
    "SUBSCRIBE_TO",
    "Applied",
    "BlockedAddress",
    "Outcome",
    "apply_outcome",
    "blocked_among",
    "clear_by_owner",
    "outcomes",
    "purpose_of",
    "slim",
    "transition",
]
