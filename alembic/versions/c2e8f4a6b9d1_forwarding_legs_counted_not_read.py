"""forwarding_test_legs: counted across clients, read only by an untenanted session

Revision ID: c2e8f4a6b9d1
Revises: b7d3e9a1c5f2
Create Date: 2026-11-29

`forwarding_test_legs_global_read` was `FOR SELECT USING (true)` (f8a2d6c41e95), so a
session scoped to one client read every other client's legs: their tenant ids, the voice
platform's call ids and when each rang. The reason it gave is a COUNT: a free-trial call and
a forwarding test on any account share one platform number, so each must see the other's
live legs under the trial line's lock, and that count runs inside the caller's tenant
session (`forwarding/testing._hold_shared_line`, `agents/service._hold_trial_line`).

So the read narrows to the untenanted session (`<guc> IS NULL`, `engine_agent_routes`'
shape since d7c2f4a91b83), which is what settling a test and the webhook receiver use, and
the count becomes `forwarding_legs_in_use(horizon)`: SECURITY INVOKER, it clears
`app.tenant_id` for the one count and restores the caller's value, the construction
`trial_lines_in_use` (a2f7c4e9d61b) uses. The writes stay own-tenant only.

Downgrade drops the function and restores `USING (true)`.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "c2e8f4a6b9d1"
down_revision: str | None = "b7d3e9a1c5f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "forwarding_test_legs"
READ_POLICY = "forwarding_test_legs_global_read"
FUNCTION = "forwarding_legs_in_use"

_GUC_UNSET = "NULLIF(current_setting('app.tenant_id', true), '') IS NULL"

_FUNCTION_SQL = f"""
CREATE OR REPLACE FUNCTION {FUNCTION}(horizon interval)
RETURNS integer
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
AS $$
DECLARE
    entry_tenant text := current_setting('app.tenant_id', true);
    in_use integer;
BEGIN
    PERFORM set_config('app.tenant_id', '', true);
    SELECT count(*) INTO in_use
      FROM {TABLE}
     WHERE status IN ('placing', 'live')
       AND created_at > now() - horizon;
    PERFORM set_config('app.tenant_id', coalesce(entry_tenant, ''), true);
    RETURN in_use;
END;
$$
"""


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(_FUNCTION_SQL)
    op.execute(f"DROP POLICY IF EXISTS {READ_POLICY} ON {TABLE}")
    op.execute(f"CREATE POLICY {READ_POLICY} ON {TABLE} FOR SELECT USING ({_GUC_UNSET})")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(f"DROP POLICY IF EXISTS {READ_POLICY} ON {TABLE}")
    op.execute(f"CREATE POLICY {READ_POLICY} ON {TABLE} FOR SELECT USING (true)")
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}(interval)")
