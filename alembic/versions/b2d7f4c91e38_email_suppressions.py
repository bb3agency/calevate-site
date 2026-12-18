"""email_suppressions: what Resend's webhooks say about each recipient address (D-1130)

Revision ID: b2d7f4c91e38
Revises: e4a7c2d9f016
Create Date: 2026-12-18

One row per lower-cased recipient address: hard-bounced, complained, suppressed, soft-bounced,
delayed or cleared, with Resend's bounce codes, our sender's purpose, the provider email id
and the event that last moved it. The send path skips an address in a blocking state rather
than recording a delivery Resend will suppress.

Not tenant data: an address can belong to several accounts and Resend suppresses it for all
of them, so there is no tenant_id and no policy, as for `users`. No email subject, body or
provider message text is stored.

Reversible: `downgrade()` drops the table.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b2d7f4c91e38"
down_revision: str | Sequence[str] | None = "e4a7c2d9f016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "email_suppressions"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.create_table(
        TABLE,
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("address", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("bounce_type", sa.Text(), nullable=True),
        sa.Column("bounce_subtype", sa.Text(), nullable=True),
        sa.Column("purpose", sa.Text(), nullable=True),
        sa.Column("provider_email_id", sa.Text(), nullable=True),
        sa.Column("last_event", sa.Text(), nullable=False),
        sa.Column("last_event_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("blocked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cleared_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cleared_by", sa.Text(), nullable=True),
        sa.Column("events", sa.SmallInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{TABLE}")),
        sa.UniqueConstraint("address", name=op.f(f"uq_{TABLE}_address")),
        sa.CheckConstraint(
            "state IN ('hard_bounce', 'complaint', 'suppressed', 'soft_bounce', 'delayed', "
            "'cleared')",
            name=op.f(f"ck_{TABLE}_state_enum"),
        ),
        sa.CheckConstraint(
            "char_length(address) BETWEEN 3 AND 320", name=op.f(f"ck_{TABLE}_address_length")
        ),
        sa.CheckConstraint(
            "(bounce_type IS NULL OR char_length(bounce_type) <= 64) AND "
            "(bounce_subtype IS NULL OR char_length(bounce_subtype) <= 64) AND "
            "(provider_email_id IS NULL OR char_length(provider_email_id) <= 64) AND "
            "char_length(last_event) <= 64",
            name=op.f(f"ck_{TABLE}_code_length"),
        ),
        sa.CheckConstraint(
            "cleared_by IS NULL OR cleared_by IN ('provider', 'delivered', 'owner')",
            name=op.f(f"ck_{TABLE}_cleared_by_enum"),
        ),
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.drop_table(TABLE)
