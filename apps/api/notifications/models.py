"""The bell's read marks (D-869, migration b9e4d2a7c513) and what each person wants to be told,
and how (D-1048, migration c7d3a9e5f218).

`notification_reads`: one row per (account, person) holding the newest instant they have seen.
A high-water mark rather than a row per item: most of the feed is assembled from sources that
already exist (the needs-attention queue and the announcements), so "unread" is simply "newer
than the mark".
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    SmallInteger,
    Text,
    UniqueConstraint,
    false,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from apps.api.db.base import Base, PKMixin, TimestampMixin


class NotificationRead(PKMixin, TimestampMixin, Base):
    __tablename__ = "notification_reads"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id"),)

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    seen_through: Mapped[datetime] = mapped_column(nullable=False)


class NotificationPreference(PKMixin, TimestampMixin, Base):
    """One person's alert choices: the cells they switched off, quiet hours in IST and the
    daily email cap. The account email and the owner's WhatsApp follow the first owner's row
    (`preferences.governing_user`)."""

    __tablename__ = "notification_preferences"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id"),)

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    #: `kind:channel` cells switched off. Stored as what is OFF so a kind added later starts on.
    off: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    quiet_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    quiet_start_hour: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="21")
    quiet_end_hour: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="8")
    daily_cap: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="12")


class NotificationDelivery(PKMixin, TimestampMixin, Base):
    """What the alert gate decided for one alert on one channel, or a bell item a job posted.
    Titles are our own sentences, but a phone alert's is the bell's and can name the caller,
    so a caller's erasure reaches this table (`retention._erase_owner_alerts`); `ref` carries
    ids only (hard rule 6)."""

    __tablename__ = "notification_deliveries"
    __table_args__ = (UniqueConstraint("tenant_id", "channel", "dedupe_key"),)

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    dedupe_key: Mapped[str] = mapped_column(Text, nullable=False)
    #: `sent`, `held` (quiet hours), `folded` (past the daily cap) or `released` (went out in
    #: the digest that followed).
    state: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    detail: Mapped[str | None] = mapped_column(Text)
    href: Mapped[str | None] = mapped_column(Text)
    ref: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    due_at: Mapped[datetime | None] = mapped_column()
    released_at: Mapped[datetime | None] = mapped_column()


class PushSubscription(PKMixin, TimestampMixin, Base):
    """One phone or browser a person turned phone alerts on for (D-1054, migration
    f3a8c6e2d417): the Web Push endpoint and the two keys RFC 8291 encrypts each message to.
    `paused_until` is this device's own pause. No caller's data: the endpoint is a capability
    URL at the browser vendor's push service and `label` is our own wording."""

    __tablename__ = "push_subscriptions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "endpoint"),
        CheckConstraint("char_length(endpoint) BETWEEN 1 AND 2048", name="endpoint_length"),
        CheckConstraint(
            "char_length(p256dh) BETWEEN 1 AND 128 AND char_length(auth) BETWEEN 1 AND 64",
            name="key_length",
        ),
        CheckConstraint("label IS NULL OR char_length(label) <= 60", name="label_length"),
        Index("ix_push_subscriptions_user", "user_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    endpoint: Mapped[str] = mapped_column(Text, nullable=False)
    p256dh: Mapped[str] = mapped_column(Text, nullable=False)
    auth: Mapped[str] = mapped_column(Text, nullable=False)
    label: Mapped[str | None] = mapped_column(Text)
    paused_until: Mapped[datetime | None] = mapped_column()
    last_sent_at: Mapped[datetime | None] = mapped_column()


class EmailSuppression(PKMixin, TimestampMixin, Base):
    """What Resend last told us about one recipient ADDRESS (D-1130, migration b2d7f4c91e38).

    Per address and not per account, because Resend's suppression list is per address: one
    owner's mailbox that bounces is blocked for every account it belongs to. No tenant_id
    for the reason `users` has none; the address is the same personal data `users.email`,
    `organizations.billing_email` and `team_alert_contacts.address` already hold, and the
    rows are read only by naming an address the reader already holds. No subject, body or
    provider message text: the bounce type and sub-type are Resend's short codes.
    """

    __tablename__ = "email_suppressions"
    __table_args__ = (
        UniqueConstraint("address"),
        CheckConstraint(
            "state IN ('hard_bounce', 'complaint', 'suppressed', 'soft_bounce', 'delayed', "
            "'cleared')",
            name="state_enum",
        ),
        CheckConstraint("char_length(address) BETWEEN 3 AND 320", name="address_length"),
        CheckConstraint(
            "(bounce_type IS NULL OR char_length(bounce_type) <= 64) AND "
            "(bounce_subtype IS NULL OR char_length(bounce_subtype) <= 64) AND "
            "(provider_email_id IS NULL OR char_length(provider_email_id) <= 64) AND "
            "char_length(last_event) <= 64",
            name="code_length",
        ),
        CheckConstraint(
            "cleared_by IS NULL OR cleared_by IN ('provider', 'delivered', 'owner')",
            name="cleared_by_enum",
        ),
    )

    #: Lower-cased bare mailbox (`core/email_suppression.normalize_address`).
    address: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    #: Resend's `bounce.type` and `bounce.subType` as sent (`Permanent`, `Suppressed`, ...).
    bounce_type: Mapped[str | None] = mapped_column(Text)
    bounce_subtype: Mapped[str | None] = mapped_column(Text)
    #: Which of our senders the email came from (`EmailPurpose`), when the From says.
    purpose: Mapped[str | None] = mapped_column(Text)
    provider_email_id: Mapped[str | None] = mapped_column(Text)
    #: The Resend event type that last moved this row, and its own `created_at`. Events
    #: older than this are ignored, so a retried or replayed old event cannot undo a newer one.
    last_event: Mapped[str] = mapped_column(Text, nullable=False)
    last_event_at: Mapped[datetime] = mapped_column(nullable=False)
    #: When the address last became blocking; NULL while it never was.
    blocked_at: Mapped[datetime | None] = mapped_column()
    cleared_at: Mapped[datetime | None] = mapped_column()
    cleared_by: Mapped[str | None] = mapped_column(Text)
    events: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("1"))
