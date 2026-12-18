"""Resend's delivery outcomes read into per-address states (D-1130). No database."""

from __future__ import annotations

from typing import Any

import pytest
from whyb_shared.config import EMAIL_SENDER_FIELDS, EmailPurpose

from apps.api.core.settings import get_settings
from apps.api.core.transport import SENDER_NAMES
from apps.api.notifications import email_events
from apps.api.notifications.email_events import slim, transition


def _bounced(kind: str = "Permanent", to: list[str] | None = None) -> dict[str, Any]:
    # The shape of resend.com/docs/webhooks/emails/bounced, read 18 Dec 2026.
    return {
        "type": "email.bounced",
        "created_at": "2026-11-22T23:41:12.126Z",
        "data": {
            "broadcast_id": "8b146471-e88e-4322-86af-016cd36fd216",
            "created_at": "2026-11-22T23:41:11.894Z",
            "email_id": "56761188-7520-42d8-8898-ff6fc54ce618",
            "message_id": "<111-222-333@email.example.com>",
            "from": "Acme <onboarding@resend.dev>",
            "to": to if to is not None else ["Owner@Example.com"],
            "subject": "Sending this example",
            "template_id": "43f68331-0622-4e15-8202-246a0388854b",
            "bounce": {
                "message": "The recipient's email address is on the suppression list.",
                "subType": "Suppressed",
                "type": kind,
            },
            "tags": {"category": "confirm_email"},
        },
    }


def _event(kind: str, **data: Any) -> dict[str, Any]:
    return {"type": kind, "created_at": "2026-12-18T10:00:00Z", "data": data}


def test_slim_drops_the_subject_the_message_and_the_tags() -> None:
    event = slim(_bounced())
    assert event is not None
    data = event["data"]
    assert "subject" not in data and "tags" not in data and "message_id" not in data
    assert data["bounce"] == {"type": "Permanent", "subType": "Suppressed"}
    assert "message" not in data["bounce"]
    assert data["to"] == ["Owner@Example.com"]


def test_slim_ignores_events_we_do_not_take() -> None:
    assert slim(_event("email.opened", to=["a@b.c"])) is None
    assert slim(_event("email.clicked", to=["a@b.c"])) is None
    assert slim({"type": "email.bounced"}) is None
    assert slim(["not", "an", "event"]) is None


@pytest.mark.parametrize(
    ("event", "kind"),
    [
        (_bounced("Permanent"), "hard_bounce"),
        (_bounced("Temporary"), "soft_bounce"),
        (_bounced("Undetermined"), "soft_bounce"),
        (_event("email.complained", to=["a@b.co"]), "complaint"),
        (_event("email.suppressed", to=["a@b.co"]), "suppressed"),
        (_event("email.delivery_delayed", to=["a@b.co"]), "delayed"),
        (_event("email.delivered", to=["a@b.co"]), "delivered"),
        (_event("suppression.added", email="a@b.co", origin="bounce"), "hard_bounce"),
        (_event("suppression.added", email="a@b.co", origin="complaint"), "complaint"),
        (_event("suppression.added", email="a@b.co", origin="manual"), "suppressed"),
        (_event("suppression.removed", email="a@b.co", origin="manual"), "removed"),
    ],
)
def test_each_event_type_names_its_kind(event: dict[str, Any], kind: str) -> None:
    slimmed = slim(event)
    assert slimmed is not None
    (outcome,) = email_events.outcomes(slimmed, get_settings())
    assert outcome.kind == kind
    assert outcome.address == outcome.address.lower()


def test_a_failed_send_moves_no_address() -> None:
    slimmed = slim(_event("email.failed", to=["a@b.co"], failed={"reason": "quota"}))
    assert slimmed is not None
    assert email_events.outcomes(slimmed, get_settings()) == []


def test_each_recipient_once_and_lower_cased() -> None:
    slimmed = slim(_bounced(to=["A@b.co", "a@B.CO", "c@d.co", "not-an-address"]))
    assert slimmed is not None
    moved = email_events.outcomes(slimmed, get_settings())
    assert [o.address for o in moved] == ["a@b.co", "c@d.co"]


def test_an_event_with_no_time_is_not_applied() -> None:
    slimmed = slim(_bounced())
    assert slimmed is not None
    slimmed["created_at"] = "yesterday"
    assert email_events.outcomes(slimmed, get_settings()) == []


def test_the_purpose_is_read_from_a_from_only_one_sender_wrote(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, EMAIL_SENDER_FIELDS[EmailPurpose.BILLING], "billing@whyb.test")
    name = SENDER_NAMES[EmailPurpose.BILLING]
    assert email_events.purpose_of(f"{name} <billing@whyb.test>", settings) == "billing"
    assert email_events.purpose_of("Somebody <x@y.z>", settings) is None
    assert email_events.purpose_of(None, settings) is None


@pytest.mark.parametrize(
    ("before", "kind", "after"),
    [
        (None, "hard_bounce", ("hard_bounce", None)),
        ("cleared", "complaint", ("complaint", None)),
        ("soft_bounce", "suppressed", ("suppressed", None)),
        (None, "soft_bounce", ("soft_bounce", None)),
        ("hard_bounce", "soft_bounce", ("hard_bounce", None)),
        ("complaint", "delayed", ("complaint", None)),
        ("soft_bounce", "delivered", ("cleared", "delivered")),
        ("delayed", "delivered", ("cleared", "delivered")),
        ("hard_bounce", "delivered", None),
        (None, "delivered", None),
        ("hard_bounce", "removed", ("cleared", "provider")),
        (None, "removed", None),
        ("cleared", "removed", None),
    ],
)
def test_transitions(before: str | None, kind: str, after: tuple[str, str | None] | None) -> None:
    assert transition(before, kind) == after
