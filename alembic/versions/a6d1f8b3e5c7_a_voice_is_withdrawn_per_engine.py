"""A voice is withdrawn only for the engine whose list dropped it (D-1098)

Revision ID: a6d1f8b3e5c7
Revises: d4a7e1c9b2f6
Create Date: 2026-12-03 18:00:00.000000

Two engines on our own keys list the same provider's voices, and one's list may leave out a voice
the other still speaks. `withdrawn_from` says which engines dropped it and when
(`{"bolna": "2026-12-03T12:30:00+00:00"}`). `withdrawn_at` stays and means gone on every engine (a
deleted clone), as every row stamped before this does until a listing names the voice again.

REVERSIBILITY. `downgrade()` drops the column: a voice one engine dropped reads as listed there until
that engine is next read. `platform_voice_catalog` has no tenant and no RLS (`db/registry`).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "a6d1f8b3e5c7"
down_revision: str | None = "d4a7e1c9b2f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(
        "ALTER TABLE platform_voice_catalog "
        "ADD COLUMN withdrawn_from jsonb NOT NULL DEFAULT '{}'::jsonb"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("ALTER TABLE platform_voice_catalog DROP COLUMN withdrawn_from")
