"""what a minute of our call loop costs on Pipecat Cloud, attested by an operator

Revision ID: a7c3e9f1d204
Revises: f3a8c1d6b742
Create Date: 2026-12-11 23:30:00.000000

Pipecat Cloud bills a minute an instance carries a session and a minute it is held warm, in
dollars; their docs give no figure, only a link to their pricing page
(`own-loop-findings/2026-12-11/pipecat-docs/pipecat-cloud/fundamentals/scaling.md:261-293`). So
`platform_cost_attestations.subject` accepts `pipecat_cloud_session_usd_min` and
`pipecat_cloud_warm_usd_min`, each an operator's effective-dated reading off the account. No
table is added and RLS is unchanged: the table is platform-wide.

DOWNGRADE refuses while a row uses a new value, then restores the narrower CHECK.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from apps.api.db.migration_offline import probe_skipped_offline

revision: str = "a7c3e9f1d204"
down_revision: str | None = "f3a8c1d6b742"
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
)
_ADDED = ("pipecat_cloud_session_usd_min", "pipecat_cloud_warm_usd_min")
_SUBJECTS_NEW = (*_SUBJECTS_OLD, *_ADDED)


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
        "offline `--sql`: the pre-flight that refuses to narrow this CHECK while a row uses a\n"
        "new value was NOT run. Check first with:\n"
        f"SELECT count(*) FROM {_COSTS} WHERE subject IN {_ADDED!r};"
    ):
        return
    held = (
        op.get_bind()
        .execute(sa.text(f"SELECT count(*) FROM {_COSTS} WHERE subject IN {_ADDED!r}"))
        .scalar_one()
    )
    if held:
        raise RuntimeError(f"{held} attested row(s) use a value this downgrade would refuse.")
