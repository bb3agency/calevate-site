"""whatsapp accounts: the business token's life and the last delivery Meta reported (D-784)

Revision ID: e4a7c2d9f016
Revises: d1f7b3e95a20
Create Date: 2026-12-18

Four nullable timestamps on `whatsapp_accounts`, which already carries its FORCE'd RLS policy
(`c8e5a2f7d914`); no backfill, so every account connected before this reads "no expiry known,
never refused, no delivery heard yet" until Meta next says otherwise:

* `token_expires_at`: when Meta says the client's business token stops working (`debug_token`),
  NULL when it states none;
* `token_checked_at`: when that was last read, so "no expiry" and "never asked" differ;
* `token_invalid_at`: when Meta refused the token (error 190, HTTP 401, or the client removed
  our app). Set, the owner is asked to reconnect;
* `last_delivered_at`: the last `delivered` or `read` status Meta sent for a message from the
  account.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e4a7c2d9f016"
down_revision: str | Sequence[str] | None = "d1f7b3e95a20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "whatsapp_accounts"
COLUMNS = ("token_expires_at", "token_checked_at", "token_invalid_at", "last_delivered_at")


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    for column in COLUMNS:
        op.add_column(TABLE, sa.Column(column, sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    for column in reversed(COLUMNS):
        op.drop_column(TABLE, column)
