"""Meta's WhatsApp webhooks, normalized to OUR events (D-784).

WHYB Voice runs one Meta app for every client, so every client's WABA delivers to one
callback (`hook_routes.py`). Each delivery is `{"object": "whatsapp_business_account",
"entry": [{"id": <WABA id>, "changes": [{"field", "value"}]}]}` and may batch up to 1,000
updates; Meta retries a failed delivery "for up to 7 days" and asks receivers to deduplicate
(webhooks/overview.md, webhooks/create-webhook-endpoint.md, read 15 Oct 2026).

WHAT IS KEPT, WHAT IS DROPPED (hard rule 6). Only what an operator or the client acts on
leaves this module: a template's verdict, an account or quality event's code, a failed
delivery's error code and a digest of Meta's message id (`message_ref`). A status's
`recipient_id` is a person's number and is dropped here, and so is the message id itself,
which carries the same number; an inbound customer message is counted and dropped (WHYB Voice
keeps no WhatsApp inbox — founder decision 6, send-only). Coexistence echoes (`smb_message_echoes`)
are likewise not stored while coexistence is off; showing them is a condition of turning it
on (OPERATIONS gate W-6).
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Final

from apps.api.ingest.meta import MAX_OBJECT_ID_LEN
from apps.api.whatsapp import graph

WABA_OBJECT: Final = "whatsapp_business_account"
#: The most events one delivery may put us to work for. Meta batches "a maximum of 1000
#: updates"; each of ours is one inbox claim and one queued job.
MAX_EVENTS_PER_DELIVERY: Final = 1000

TEMPLATE_STATUS: Final = "message_template_status_update"
TEMPLATE_CATEGORY: Final = "template_category_update"
TEMPLATE_QUALITY: Final = "message_template_quality_update"
ACCOUNT_REVIEW: Final = "account_review_update"
ACCOUNT_ALERTS: Final = "account_alerts"
ACCOUNT_FIELDS: Final = frozenset({"account_update", ACCOUNT_ALERTS, ACCOUNT_REVIEW})
CAPABILITY: Final = "business_capability_update"
SECURITY: Final = "security"
PHONE_QUALITY: Final = "phone_number_quality_update"
PHONE_NAME: Final = "phone_number_name_update"
MESSAGES: Final = "messages"

#: The fields the founder subscribes our Meta app to (`runbooks/whatsapp-tech-provider.md`
#: step 6): every one a kind below acts on. Meta's app `/subscriptions` edge cannot set
#: WhatsApp's ("Use the App Dashboard instead", graph-api/reference/app/subscriptions, read
#: 19 Dec 2026), so the console lists them to tick by hand. `user_preferences` is left out: Meta
#: itself stops marketing messages to a person who opted out (error 131050).
SUBSCRIBE_TO: Final = (
    MESSAGES,
    TEMPLATE_STATUS,
    TEMPLATE_CATEGORY,
    TEMPLATE_QUALITY,
    "account_update",
    ACCOUNT_ALERTS,
    ACCOUNT_REVIEW,
    CAPABILITY,
    PHONE_QUALITY,
    PHONE_NAME,
    SECURITY,
)

#: The kinds whose `detail` names one message, which is what makes two of them differ.
_HAS_MESSAGE_ID: Final = frozenset({"reply", "send_failed"})
#: Message statuses that prove a message reached the person. `sent` only means Meta took it.
DELIVERED_STATUSES: Final = frozenset({"delivered", "read"})


def _account_code(event: str | None, value: dict[str, Any]) -> str | None:
    """The most specific code in an `account_update`: the ban state of a `DISABLED_UPDATE`
    (`DISABLE`, `SCHEDULE_FOR_DISABLE`, `REINSTATE`) and the first restriction of an
    `ACCOUNT_RESTRICTION` (`RESTRICTED_BIZ_INITIATED_MESSAGING`, …), because the event name
    alone cannot tell a ban from a reinstatement (webhooks/reference/account_update.md, read
    18 Dec 2026)."""
    if event == "DISABLED_UPDATE":
        ban = value.get("ban_info")
        state = _s(ban.get("waba_ban_state"), 64) if isinstance(ban, dict) else None
        return state or event
    if event == "ACCOUNT_RESTRICTION":
        found = value.get("restriction_info")
        first = found[0] if isinstance(found, list) and found else None
        kind = _s(first.get("restriction_type"), 64) if isinstance(first, dict) else None
        return kind or event
    return event


@dataclass(frozen=True, slots=True)
class WabaEvent:
    """One thing Meta told us about one WABA, in our words. `kind` decides the handler."""

    waba_id: str
    kind: str
    change: str
    code: str | None = None
    detail: dict[str, str] = field(default_factory=dict)
    #: When Meta says it happened (the entry's `time`), for an event with no message id of its
    #: own: a template paused, reinstated and paused again is three events, not two.
    at: str | None = None

    def key(self) -> str:
        """The dedupe key: the same event redelivered hashes the same."""
        return hashlib.sha256(graph.dumps(asdict(self)).encode()).hexdigest()

    def payload(self) -> dict[str, Any]:
        return asdict(self)


def _s(value: Any, limit: int = 128) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and value.strip():
        cleaned = "".join(ch for ch in value.strip() if ch.isprintable())
        return cleaned[:limit] or None
    return None


def _id(value: Any) -> str | None:
    found = _s(value, MAX_OBJECT_ID_LEN)
    return found if found is not None and found.isdigit() else None


def message_ref(message_id: str) -> str:
    """The one-way handle we keep in place of a WhatsApp message id.

    A `wamid.` id is base64 of a record holding the recipient's number in clear: Meta's
    example status id `wamid.HBgLMTY1MDM4Nzk0MzkVAgARGBI3...` decodes to the digits
    16503879439 (developers.facebook.com/docs/whatsapp/cloud-api/webhooks/payload-examples,
    read 9 Nov 2026). Kept raw on a lead's timeline it would be the person's number in a
    table neither erasure reaches (`scripts/check_erasure_coverage` exempts `lead_events`
    because no producer writes one). The SHA-256 digest still pairs a failed-delivery
    report with its send, and the id's random half keeps it from being reversed by trying
    every number."""
    return hashlib.sha256(message_id.encode("utf-8")).hexdigest()


def _detail(**values: Any) -> dict[str, str]:
    return {k: v for k, v in values.items() if isinstance(v, str)}


def _from_change(waba_id: str, name: str, value: dict[str, Any]) -> list[WabaEvent]:
    if name == TEMPLATE_STATUS:
        # `reason` is Meta's code (`INVALID_FORMAT`, `PROMOTIONAL`, …) and `NONE` on a pause,
        # whose kind is `other_info.title` (`FIRST_PAUSE`, `SECOND_PAUSE`, `DISABLED`, …).
        # `rejection_info.reason` is free text about the template's words and is not kept.
        # (webhooks/reference/message_template_status_update.md, read 18 Dec 2026.)
        other = value.get("other_info")
        reason = _s(value.get("reason"), 64)
        if reason is None or reason.upper() == "NONE":
            reason = _s(other.get("title"), 64) if isinstance(other, dict) else None
        return [
            WabaEvent(
                waba_id,
                "template_status",
                name,
                _s(value.get("event"), 32),
                _detail(
                    template_id=_id(value.get("message_template_id")),
                    name=_s(value.get("message_template_name"), 512),
                    language=_s(value.get("message_template_language"), 16),
                    reason=reason,
                ),
            )
        ]
    if name == TEMPLATE_CATEGORY:
        # Meta warns a day ahead with `correct_category` (what it will become) beside
        # `new_category` (what it still is), then sends `new_category` with
        # `previous_category` once applied (templates/template-categorization.md, read
        # 18 Dec 2026). Either way the category the template ends in is the one kept.
        return [
            WabaEvent(
                waba_id,
                "template_category",
                name,
                _s(value.get("correct_category"), 32) or _s(value.get("new_category"), 32),
                _detail(
                    template_id=_id(value.get("message_template_id")),
                    name=_s(value.get("message_template_name"), 512),
                    language=_s(value.get("message_template_language"), 16),
                    previous=_s(value.get("previous_category"), 32),
                ),
            )
        ]
    if name == TEMPLATE_QUALITY:
        return [
            WabaEvent(
                waba_id,
                "template_quality",
                name,
                _s(value.get("new_quality_score"), 32),
                _detail(
                    template_id=_id(value.get("message_template_id")),
                    name=_s(value.get("message_template_name"), 512),
                    language=_s(value.get("message_template_language"), 16),
                ),
            )
        ]
    if name == ACCOUNT_REVIEW:
        # `APPROVED`, `REJECTED`, `PENDING`, `DEFERRED` (webhooks/reference/
        # account_review_update, read 19 Dec 2026), named for what was decided so a bare
        # "REJECTED" on a screen is not read as a template's.
        decision = _s(value.get("decision"), 32)
        code = f"ACCOUNT_REVIEW_{decision}" if decision else None
        return [WabaEvent(waba_id, "account", name, code)]
    if name == ACCOUNT_ALERTS:
        # The type is inside `alert_info` (webhooks/reference/account_alerts, read
        # 19 Dec 2026).
        info = value.get("alert_info")
        kind = _s(info.get("alert_type"), 64) if isinstance(info, dict) else None
        return [WabaEvent(waba_id, "account", name, kind or _s(value.get("alert_type"), 64))]
    if name in ACCOUNT_FIELDS:
        return [
            WabaEvent(waba_id, "account", name, _account_code(_s(value.get("event"), 64), value))
        ]
    if name == CAPABILITY:
        # A limit that moved, in either direction; a string tier or a bare number (webhooks/
        # reference/business_capability_update, read 19 Dec 2026, shows both).
        return [
            WabaEvent(
                waba_id,
                "capability",
                name,
                None,
                _detail(limit=_s(value.get("max_daily_conversations_per_business"), 32)),
            )
        ]
    if name == SECURITY:
        # `PIN_CHANGED`, `PIN_RESET_REQUEST`, `PIN_REQUEST_SUCCESS` (webhooks/reference/
        # security, read 19 Dec 2026). The requester's Meta user id is not kept.
        return [WabaEvent(waba_id, "security", name, _s(value.get("event"), 32))]
    if name == PHONE_QUALITY:
        # `max_daily_conversations_per_business` replaces `current_limit`, which Meta marks
        # for removal (webhooks/reference/phone_number_quality_update.md, read 18 Dec 2026).
        limit = _s(value.get("max_daily_conversations_per_business"), 32) or _s(
            value.get("current_limit"), 32
        )
        return [
            WabaEvent(
                waba_id, "phone_quality", name, _s(value.get("event"), 32), _detail(limit=limit)
            )
        ]
    if name == PHONE_NAME:
        return [WabaEvent(waba_id, "phone_name", name, _s(value.get("decision"), 32))]
    if name == MESSAGES:
        events: list[WabaEvent] = []
        # A message a person sent to the client's number (D-940): only that it arrived and
        # from which number, so their Follow-up runs can stop. Its text is never read, and
        # its id travels only as `message_ref`: the raw `wamid.` holds the number in clear
        # and would otherwise ride the queued job. The digest still tells two replies apart.
        messages = value.get("messages")
        for message in messages if isinstance(messages, list) else []:
            sender = _id(message.get("from")) if isinstance(message, dict) else None
            if sender is None:
                continue
            reply_id = _s(message.get("id"), 256)
            events.append(
                WabaEvent(
                    waba_id,
                    "reply",
                    name,
                    None,
                    _detail(
                        from_e164=f"+{sender}",
                        message_ref=message_ref(reply_id) if reply_id else None,
                    ),
                )
            )
        statuses = value.get("statuses")
        for status in statuses if isinstance(statuses, list) else []:
            word = _s(status.get("status"), 16) if isinstance(status, dict) else None
            if word in DELIVERED_STATUSES:
                # Only that a message from the number reached someone: no id, no recipient.
                events.append(WabaEvent(waba_id, "delivered", name, word))
                continue
            if not isinstance(status, dict) or word != "failed":
                continue
            errors = status.get("errors")
            first = errors[0] if isinstance(errors, list) and errors else {}
            code = _s(first.get("code"), 16) if isinstance(first, dict) else None
            failed = _s(status.get("id"), 256)
            events.append(
                WabaEvent(
                    waba_id,
                    "send_failed",
                    name,
                    code,
                    _detail(message_ref=message_ref(failed) if failed else None),
                )
            )
        return events
    return []


def extract_events(payload: Any) -> list[WabaEvent]:
    """Meta's delivery → our events. Anything not ours is skipped, never an error: a 4xx
    would make Meta retry a delivery that is fine."""
    if not isinstance(payload, dict) or payload.get("object") != WABA_OBJECT:
        return []
    entries = payload.get("entry")
    found: list[WabaEvent] = []
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        waba_id = _id(entry.get("id"))
        at = _s(entry.get("time"), 32)
        changes = entry.get("changes")
        if waba_id is None or not isinstance(changes, list):
            continue
        for change in changes:
            if not isinstance(change, dict) or not isinstance(change.get("value"), dict):
                continue
            name = _s(change.get("field"), 64) or ""
            produced = _from_change(waba_id, name, change["value"])
            # Every change, even one we do not act on, is proof the account's webhooks work.
            found.extend(
                event if event.kind in _HAS_MESSAGE_ID else replace(event, at=at)
                for event in produced or [WabaEvent(waba_id, "activity", name)]
            )
    return found


def event_from_payload(raw: dict[str, Any]) -> WabaEvent:
    detail = raw.get("detail")
    return WabaEvent(
        waba_id=str(raw["waba_id"]),
        kind=str(raw["kind"]),
        change=str(raw.get("change") or ""),
        code=raw.get("code") if isinstance(raw.get("code"), str) else None,
        detail={str(k): str(v) for k, v in detail.items()} if isinstance(detail, dict) else {},
    )


__all__ = [
    "MAX_EVENTS_PER_DELIVERY",
    "WABA_OBJECT",
    "WabaEvent",
    "event_from_payload",
    "extract_events",
    "message_ref",
]
