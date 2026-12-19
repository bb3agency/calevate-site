"""what Gnani's voice costs per thousand characters, and its side of a voice comparison

Revision ID: c6e2a8d4f071
Revises: b7d3e1f5a9c2
Create Date: 2026-12-19 12:00:00.000000

A call on a Gnani voice is costed by the characters it spoke beside a minute without a voice, so
`platform_cost_attestations.subject` accepts `gnani_voice_inr_kchar`, an operator's effective-dated
reading of rupees per thousand characters. `platform_voice_comparison_rounds` counts the characters
a round sent Gnani as it counts the other two's. No table is added and RLS is unchanged: both
tables are platform-wide. `platform_voice_catalog.provider` has accepted `gnani` since d8b3f5127ac4.

DOWNGRADE refuses while an attested row uses the new value, then restores the narrower CHECK.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from apps.api.db.migration_offline import probe_skipped_offline

revision: str = "c6e2a8d4f071"
down_revision: str | None = "b7d3e1f5a9c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies, not imports: a migration records what the schema became at this revision.
_COSTS = "platform_cost_attestations"
_ROUNDS = "platform_voice_comparison_rounds"
_SUBJECT_CK = "ck_platform_cost_attestations_subject_enum"
_SUBJECTS_OLD = (
    "thinnest_topup_fee",
    "razorpay_topup_fee",
    "thinnest_number_month",
    "bolna_number_month",
    "carrier_number_month",
    "pipecat_cloud_session_usd_min",
    "pipecat_cloud_warm_usd_min",
    "sarvam_voice_inr_kchar",
)
_ADDED = "gnani_voice_inr_kchar"
_SUBJECTS_NEW = (*_SUBJECTS_OLD, _ADDED)


def _swap(condition: str) -> None:
    op.drop_constraint(op.f(_SUBJECT_CK), _COSTS, type_="check")
    op.create_check_constraint(op.f(_SUBJECT_CK), _COSTS, condition)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    _swap(f"subject IN {_SUBJECTS_NEW!r}")
    op.add_column(
        _ROUNDS,
        sa.Column("gnani_chars", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
    )
    op.create_check_constraint("gnani_chars", _ROUNDS, "gnani_chars >= 0")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    _refuse_stranded_rows()
    op.drop_column(_ROUNDS, "gnani_chars")
    _swap(f"subject IN {_SUBJECTS_OLD!r}")


def _refuse_stranded_rows() -> None:
    """Refuse BEFORE anything changes: an attested figure cannot be deleted (append-only)."""
    if probe_skipped_offline(
        "offline `--sql`: the pre-flight that refuses to narrow this CHECK while a row uses the\n"
        "new value was NOT run. Check first with:\n"
        f"SELECT count(*) FROM {_COSTS} WHERE subject = '{_ADDED}';"
    ):
        return
    held = (
        op.get_bind()
        .execute(sa.text(f"SELECT count(*) FROM {_COSTS} WHERE subject = :s"), {"s": _ADDED})
        .scalar_one()
    )
    if held:
        raise RuntimeError(f"{held} attested row(s) use a value this downgrade would refuse.")
