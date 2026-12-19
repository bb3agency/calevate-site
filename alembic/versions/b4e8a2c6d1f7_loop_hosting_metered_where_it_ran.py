"""our call loop's hosting is metered by where each call ran, and its own server's rent is recorded

Revision ID: b4e8a2c6d1f7
Revises: c6e2a8d4f071
Create Date: 2026-12-19 12:30:00.000000

Until here an operator attested a rung's whole minute, hosting in it, because the loop ran in one
place. It can now run on our own server (a monthly bill) and on Pipecat Cloud (a fee by the
minute), and one call may be on either.

* `platform_engine_minute_prices.includes_hosting`: every row recorded before this release holds its
  engine's hosting, so the column is true for them and they are metered as before. A row for our own
  loop recorded from here on says false, and Pipecat Cloud's minute is added to the calls that ran
  there (`billing/engine_minutes`).
* `platform_cost_attestations.subject` accepts `own_server_month`, what the loop's own server costs a
  month in rupees. The CHECK is rebuilt from the one in force plus this value, so it holds whatever
  other subjects a neighbouring migration has added.

No table is added and RLS is unchanged: both tables are platform-wide. The append-only triggers act
on rows, and adding a column with a constant default writes none.

DOWNGRADE refuses while a row says what the older schema cannot: a rent, or a minute without its
hosting, which the older release would meter as the whole cost.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from apps.api.db.migration_offline import probe_skipped_offline

revision: str = "b4e8a2c6d1f7"
down_revision: str | None = "c6e2a8d4f071"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies, not imports: a migration records what the schema became at this revision.
_PRICES = "platform_engine_minute_prices"
_COSTS = "platform_cost_attestations"
_SUBJECT_CK = "ck_platform_cost_attestations_subject_enum"
_RENT = "own_server_month"
#: The values in force at `c6e2a8d4f071`, for a script written without a database to ask.
_SUBJECTS = (
    "thinnest_topup_fee",
    "razorpay_topup_fee",
    "thinnest_number_month",
    "bolna_number_month",
    "carrier_number_month",
    "pipecat_cloud_session_usd_min",
    "pipecat_cloud_warm_usd_min",
    "sarvam_voice_inr_kchar",
    "gnani_voice_inr_kchar",
)


def _subjects_in_force() -> tuple[str, ...]:
    if probe_skipped_offline("offline `--sql`: the subjects of the CHECK in force were not read."):
        return _SUBJECTS
    stated = (
        op.get_bind()
        .execute(
            sa.text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :name"),
            {"name": _SUBJECT_CK},
        )
        .scalar_one()
    )
    return tuple(re.findall(r"'([a-z0-9_]+)'", stated))


def _allow(subjects: Sequence[str]) -> None:
    listed = ", ".join(f"'{subject}'" for subject in subjects)
    op.drop_constraint(op.f(_SUBJECT_CK), _COSTS, type_="check")
    op.create_check_constraint(op.f(_SUBJECT_CK), _COSTS, f"subject IN ({listed})")


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.add_column(
        _PRICES,
        sa.Column("includes_hosting", sa.Boolean(), server_default=sa.true(), nullable=False),
    )
    held = _subjects_in_force()
    _allow((*held, _RENT) if _RENT not in held else held)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    _refuse_stranded_rows()
    _allow([subject for subject in _subjects_in_force() if subject != _RENT])
    op.drop_column(_PRICES, "includes_hosting")


def _refuse_stranded_rows() -> None:
    """Refuse BEFORE anything changes: an attested figure cannot be deleted (append-only)."""
    rents = f"SELECT count(*) FROM {_COSTS} WHERE subject = '{_RENT}'"
    bare = f"SELECT count(*) FROM {_PRICES} WHERE NOT includes_hosting"
    if probe_skipped_offline(
        "offline `--sql`: the pre-flight that refuses to lose an attested figure was NOT run.\n"
        f"Check first with:\n{rents};\n{bare};"
    ):
        return
    bind = op.get_bind()
    held = bind.execute(sa.text(rents)).scalar_one() + bind.execute(sa.text(bare)).scalar_one()
    if held:
        raise RuntimeError(f"{held} attested row(s) say what the older schema cannot hold.")
