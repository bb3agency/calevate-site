"""An operator tags each hosted voice's tone and, where the listing does not say, its gender (D-1053)

Revision ID: d1053a7c4e2f
Revises: b2f7c4e9a1d3
Create Date: 2026-11-28

Clients filter the voice shelf by tone, language and gender (W10.1). The voice platform's
listing gives no tone for any voice and no gender for its own voices (`GET /voices` lists ids
and names; only the own-key listing carries `gender`), so both are an operator's tags:

* `tone_tags` — a set from a fixed vocabulary (`agents/voices.TONE_TAGS`), empty until an
  operator tags the voice. A CHECK holds the vocabulary, as `vendor_band`'s does.
* `gender_tag` — `female` or `male`, or NULL. When set it wins over the listing's `gender`,
  which the sync keeps writing; the sync never writes either new column.

No RLS, and no `tenant_id`: `platform_voice_catalog` is one engine account's voice list, the
same for every tenant (`db/registry.RLS_EXEMPT_TENANT_COLUMNS`), and a tag describes the voice,
not any client's use of it. Not append-only: an operator re-tags a voice in place, and who
changed it is in `audit_log`.

Downgrade drops both columns and the tags with them.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision: str = "d1053a7c4e2f"
down_revision: str | None = "b2f7c4e9a1d3"
branch_labels: str | None = None
depends_on: str | None = None

_CATALOG = "platform_voice_catalog"
_TONES = "ck_platform_voice_catalog_tone_tags"
_GENDER = "ck_platform_voice_catalog_gender_tag"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.add_column(
        _CATALOG,
        sa.Column(
            "tone_tags",
            ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
    )
    op.add_column(_CATALOG, sa.Column("gender_tag", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f(_TONES),
        _CATALOG,
        "tone_tags <@ ARRAY['calm', 'warm', 'energetic']::text[]",
    )
    op.create_check_constraint(
        op.f(_GENDER), _CATALOG, "gender_tag IS NULL OR gender_tag IN ('female', 'male')"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    for name in (_GENDER, _TONES):
        op.drop_constraint(op.f(name), _CATALOG, type_="check")
    op.drop_column(_CATALOG, "gender_tag")
    op.drop_column(_CATALOG, "tone_tags")
