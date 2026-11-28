"""push_subscriptions: the phones and browsers a person has turned alerts on for (D-1054)

Revision ID: f3a8c6e2d417
Revises: d1053a7c4e2f
Create Date: 2026-11-28

One row per Web Push subscription (W3C Push API `PushSubscription`): the push service's
endpoint URL and the two keys RFC 8291 encrypts to. A subscription belongs to one person on
one account; signing in as somebody else on the same phone moves it to them (the upsert is on
`(tenant_id, endpoint)`). `paused_until` is the device's own "pause for an hour / for the rest
of today".

Removing a person from the account deletes their rows (`tenancy/members.remove_member`), and
the tenant erasure deletes the account's. No caller's data is held: an endpoint is a
capability URL at the browser vendor's push service, and `label` is our own device wording.

Tenant data, so the table ships with FORCEd `tenant_isolation` (hard rule 1); the cross-tenant
zero-rows proof is `tests/push_notifications_test.py`. The downgrade's one DELETE runs inside a
NO FORCE / FORCE bracket, so the owner reaches every account's rows.

TWO SCANS, `call_reply_scan`'s shape (d3f8b2c6a417): a SECURITY INVOKER loop over the
organizations an `admin_session()` can enumerate, binding `app.tenant_id` to one tenant per
statement. `app.admin` widens `organizations` only, so a plain directory read of a
FORCE-RLS'd table sees nothing:

* `push_subscription_scan()`: each account holding a phone subscription and its earliest one,
  which the minute sweep walks (`workers/push_alerts`).
* `alert_release_scan(due)`: each account with an alert that quiet hours held or the daily cap
  folded and that is now due. `release_held_alerts` read `notification_deliveries` straight
  from its `admin_session()`, which returns no rows, so nothing it held was ever released.

`notification_deliveries.channel` admits `phone`: the alert gate records its answer for a phone
alert under that channel, as it does for email and WhatsApp.

Reversible: `downgrade()` drops the functions, the policy, the indexes and the table, removes
the gate's `phone` rows and restores the three-channel check.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f3a8c6e2d417"
down_revision: str | Sequence[str] | None = "d1053a7c4e2f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "push_subscriptions"

_PUSH_SCAN_SQL = """
CREATE OR REPLACE FUNCTION push_subscription_scan()
RETURNS TABLE (scanned_tenant_id uuid, first_subscribed_at timestamptz)
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
AS $$
DECLARE
    entry_tenant text := current_setting('app.tenant_id', true);
    t uuid;
BEGIN
    FOR t IN SELECT o.id FROM organizations o WHERE o.deleted_at IS NULL ORDER BY 1 LOOP
        PERFORM set_config('app.tenant_id', t::text, true);
        RETURN QUERY
            SELECT t, min(s.created_at) FROM push_subscriptions s HAVING count(*) > 0;
    END LOOP;
    PERFORM set_config('app.tenant_id', coalesce(entry_tenant, ''), true);
END;
$$
"""

_RELEASE_SCAN_SQL = """
CREATE OR REPLACE FUNCTION alert_release_scan(due timestamptz)
RETURNS TABLE (scanned_tenant_id uuid)
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
AS $$
DECLARE
    entry_tenant text := current_setting('app.tenant_id', true);
    t uuid;
BEGIN
    FOR t IN SELECT o.id FROM organizations o WHERE o.deleted_at IS NULL ORDER BY 1 LOOP
        PERFORM set_config('app.tenant_id', t::text, true);
        RETURN QUERY
            SELECT t WHERE EXISTS (
                SELECT 1 FROM notification_deliveries d
                 WHERE d.state IN ('held', 'folded') AND d.due_at <= due
            );
    END LOOP;
    PERFORM set_config('app.tenant_id', coalesce(entry_tenant, ''), true);
END;
$$
"""


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.create_table(
        TABLE,
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("p256dh", sa.Text(), nullable=False),
        sa.Column("auth", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=True),
        sa.Column("paused_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["organizations.id"],
            name=op.f(f"fk_{TABLE}_tenant_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f(f"fk_{TABLE}_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{TABLE}")),
        sa.UniqueConstraint("tenant_id", "endpoint", name=op.f(f"uq_{TABLE}_tenant_id_endpoint")),
        sa.CheckConstraint(
            "char_length(endpoint) BETWEEN 1 AND 2048", name=op.f(f"ck_{TABLE}_endpoint_length")
        ),
        sa.CheckConstraint(
            "char_length(p256dh) BETWEEN 1 AND 128 AND char_length(auth) BETWEEN 1 AND 64",
            name=op.f(f"ck_{TABLE}_key_length"),
        ),
        sa.CheckConstraint(
            "label IS NULL OR char_length(label) <= 60", name=op.f(f"ck_{TABLE}_label_length")
        ),
    )
    op.create_index(op.f(f"ix_{TABLE}_tenant_id"), TABLE, ["tenant_id"])
    op.create_index("ix_push_subscriptions_user", TABLE, ["user_id"])
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON {TABLE} USING ("
        "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)"
    )
    op.execute(_PUSH_SCAN_SQL)
    op.execute(_RELEASE_SCAN_SQL)
    op.drop_constraint(
        op.f("ck_notification_deliveries_channel"), "notification_deliveries", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_notification_deliveries_channel"),
        "notification_deliveries",
        "channel IN ('bell', 'phone', 'email', 'whatsapp')",
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("DROP FUNCTION IF EXISTS alert_release_scan(timestamptz)")
    op.execute("DROP FUNCTION IF EXISTS push_subscription_scan()")
    op.drop_constraint(
        op.f("ck_notification_deliveries_channel"), "notification_deliveries", type_="check"
    )
    op.execute("ALTER TABLE notification_deliveries NO FORCE ROW LEVEL SECURITY")
    op.execute("DELETE FROM notification_deliveries WHERE channel = 'phone'")
    op.execute("ALTER TABLE notification_deliveries FORCE ROW LEVEL SECURITY")
    op.create_check_constraint(
        op.f("ck_notification_deliveries_channel"),
        "notification_deliveries",
        "channel IN ('bell', 'email', 'whatsapp')",
    )
    op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {TABLE}")
    op.drop_index("ix_push_subscriptions_user", table_name=TABLE)
    op.drop_index(op.f(f"ix_{TABLE}_tenant_id"), table_name=TABLE)
    op.drop_table(TABLE)
