"""read-widening GUCs grant SELECT only: no DELETE through a lookup session

Revision ID: b7d3e9a1c5f2
Revises: e4c7a2f9d1b3
Create Date: 2026-11-29

Five tables carry a second arm in their `tenant_isolation` policy so a session with no
tenant can read one narrow set of rows: `memberships` (`app.user_id`, 8c31d0f4ab27),
`invitations` (`app.invite_hash`, c93a17d0e5b4), `inbound_webhooks`
(`app.ingest_webhook_id`, d41f88a2c6e9), `whatsapp_accounts` (`app.whatsapp_waba_id`,
c8e5a2f7d914) and `api_keys` (`app.api_key_sha256`, b1e7c4a9d2f3). Each was written
`FOR ALL`, with the widening arm in `USING` and a strict `WITH CHECK`, on the belief that a
strict `WITH CHECK` keeps the widening read-only. It does for INSERT and UPDATE. It does not for DELETE: a DELETE is
filtered by `USING` alone and has no `WITH CHECK`, so `user_session` could delete the
person's memberships in every account and each lookup session could delete the row it was
opened to read (`tests/rls_widening_write_test.py`).

The fix is the shape `engine_agent_routes` and `retention_worklist` already use: the
widened read is bought with its own `FOR SELECT` policy, and `tenant_isolation` goes back
to `tenant_id = <guc>` on both sides. The SELECT policy keeps the old `USING` expression
whole, tenant arm included, so what every session can READ is exactly what it was, and
`scripts/check_rls_coverage` still finds the tenant GUC in every permissive policy.

`organizations` is left as it is: its widening arms are in a `FOR ALL` policy too, but its
DELETE is fenced by the restrictive `organizations_delete_admin_only` (d1b8f30c94a7), and
`app.admin` deleting a tenant root is that migration's deliberate authority.

Locking: `DROP POLICY` / `CREATE POLICY` take ACCESS EXCLUSIVE briefly and touch no rows;
`lock_timeout` bounds the wait. Downgrade restores the five `FOR ALL` policies.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "b7d3e9a1c5f2"
down_revision: str | None = "e4c7a2f9d1b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

POLICY = "tenant_isolation"

# Spelled out here rather than imported: a migration is a snapshot of the schema on its day.
_TENANT = "(tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)"

#: table -> (read policy name, the widening arm the read policy adds to the tenant arm)
WIDENED: dict[str, tuple[str, str]] = {
    "memberships": (
        "memberships_own_read",
        "user_id = NULLIF(current_setting('app.user_id', true), '')::uuid",
    ),
    "invitations": (
        "invitations_token_read",
        "token_hash = NULLIF(current_setting('app.invite_hash', true), '')",
    ),
    "inbound_webhooks": (
        "inbound_webhooks_url_read",
        "id = NULLIF(current_setting('app.ingest_webhook_id', true), '')::uuid",
    ),
    "whatsapp_accounts": (
        "whatsapp_accounts_waba_read",
        "waba_id::text = NULLIF(current_setting('app.whatsapp_waba_id', true), '')",
    ),
    "api_keys": (
        "api_keys_digest_read",
        "secret_sha256::text = NULLIF(current_setting('app.api_key_sha256', true), '')",
    ),
}


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    for table, (read_policy, arm) in WIDENED.items():
        op.execute(f"DROP POLICY IF EXISTS {POLICY} ON {table}")
        op.execute(
            f"CREATE POLICY {POLICY} ON {table} FOR ALL USING {_TENANT} WITH CHECK {_TENANT}"
        )
        op.execute(
            f"CREATE POLICY {read_policy} ON {table} FOR SELECT USING ({_TENANT} OR {arm})"
        )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    for table, (read_policy, arm) in WIDENED.items():
        op.execute(f"DROP POLICY IF EXISTS {read_policy} ON {table}")
        op.execute(f"DROP POLICY IF EXISTS {POLICY} ON {table}")
        op.execute(
            f"CREATE POLICY {POLICY} ON {table} FOR ALL USING ({_TENANT} OR {arm}) "
            f"WITH CHECK {_TENANT}"
        )
