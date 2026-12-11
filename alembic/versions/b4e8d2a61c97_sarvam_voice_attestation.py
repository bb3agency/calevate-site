"""what Sarvam's voice costs per thousand characters, attested by an operator

Revision ID: b4e8d2a61c97
Revises: a7c3e9f1d204
Create Date: 2026-12-12 01:30:00.000000

The Sarvam stand-in that speaks for a failed Studio voice is a leg no minute rate covers, and
Sarvam's voice is no rung a client picks, so it has no voice price row (D-629). So
`platform_cost_attestations.subject` accepts `sarvam_voice_inr_kchar`, an operator's
effective-dated reading of rupees per thousand characters off Sarvam's invoice. No table is
added and RLS is unchanged: the table is platform-wide.

DOWNGRADE refuses while a row uses the new value, then restores the narrower CHECK.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from apps.api.db.migration_offline import probe_skipped_offline

revision: str = "b4e8d2a61c97"
down_revision: str | None = "a7c3e9f1d204"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies, not imports: a migration records what the schema became at this revision.
_COSTS = "platform_cost_attestations"
_SUBJECT_CK = "ck_platform_cost_attestations_subject_enum"
_SUBJECTS_OLD = (
    "thinnest_topup_fee",
    "razorpay_topup_fee",
    "thinnest_number_month",
    "bolna_number_month",
    "carrier_number_month",
    "pipecat_cloud_session_usd_min",
    "pipecat_cloud_warm_usd_min",
)
_ADDED = "sarvam_voice_inr_kchar"
_SUBJECTS_NEW = (*_SUBJECTS_OLD, _ADDED)


def _swap(condition: str) -> None:
    op.drop_constraint(op.f(_SUBJECT_CK), _COSTS, type_="check")
    op.create_check_constraint(op.f(_SUBJECT_CK), _COSTS, condition)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    _swap(f"subject IN {_SUBJECTS_NEW!r}")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    _refuse_stranded_rows()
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
