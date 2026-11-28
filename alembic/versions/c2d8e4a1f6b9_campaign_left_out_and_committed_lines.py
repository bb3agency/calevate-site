"""a campaign's "leave these people out" list, and the calls at once every client holds (W6.2, W6.6)

Revision ID: c2d8e4a1f6b9
Revises: b2f7c4e9a1d3
Create Date: 2026-11-28

`campaign_contacts.left_out` marks a person the owner left out of ONE campaign ("not our
existing customers"): `listed` for someone already on the list, `added` for a number the
owner left out before it was uploaded, kept so a later upload of the same number is a
duplicate of this row and stays out. A left-out row is never dialled because it is never
`included`; the column is what stops "switch everyone on" putting it back. It is a column
and not a table of its own on purpose: a number in a new table would need its own RLS
policy, list bound and two erasure arms, and `campaign_contacts` already has all of them.
The account's Do-not-call list stays the legal control; this is a convenience.

`committed_call_lines(paid_default)` sums the calls at once every client with a published
agent holds, for the self-serve raise on the Phone number screen (it is refused when the
shared ThinnestAI ceiling is nearly spoken for). SECURITY INVOKER over the un-RLS'd
`engine_agent_routes`, one statement per tenant under that tenant's own `organizations`
policy, the construction `carrier_lines_in_use` (a6d3b9f52e18) uses, and `app.tenant_id` is
restored before returning. It is called from a session with no tenant: a tenant session sees
only its own routes, so it would count only itself. No policy is widened (hard rule 1).

Reversible: `downgrade()` drops the function and the column.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c2d8e4a1f6b9"
down_revision: str | Sequence[str] | None = "b2f7c4e9a1d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FUNCTION = "committed_call_lines"

_SQL = f"""
CREATE FUNCTION {FUNCTION}(paid_default integer)
RETURNS integer
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
AS $$
DECLARE
    entry_tenant text := current_setting('app.tenant_id', true);
    ids uuid[];
    t uuid;
    total integer := 0;
    here integer;
BEGIN
    SELECT coalesce(array_agg(DISTINCT r.tenant_id), '{{}}') INTO ids
      FROM engine_agent_routes r WHERE r.active;
    FOREACH t IN ARRAY ids LOOP
        PERFORM set_config('app.tenant_id', t::text, true);
        SELECT coalesce(sum(coalesce(o.call_lines, paid_default)), 0) INTO here
          FROM organizations o
         WHERE o.id = t AND o.deleted_at IS NULL AND o.status IN ('onboarding', 'active');
        total := total + here;
    END LOOP;
    PERFORM set_config('app.tenant_id', coalesce(entry_tenant, ''), true);
    RETURN total;
END;
$$
"""


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.add_column("campaign_contacts", sa.Column("left_out", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_campaign_contacts_left_out_enum"),
        "campaign_contacts",
        "left_out IS NULL OR (left_out IN ('listed', 'added') AND NOT included)",
    )
    op.execute(_SQL)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}(integer)")
    op.drop_constraint(op.f("ck_campaign_contacts_left_out_enum"), "campaign_contacts", type_="check")
    op.drop_column("campaign_contacts", "left_out")
