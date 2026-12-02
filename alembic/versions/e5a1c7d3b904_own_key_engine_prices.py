"""voices Sarvam speaks, and what a number costs on Bolna and on a phone carrier (D-1097)

Revision ID: e5a1c7d3b904
Revises: d1f8a3c6e2b9
Create Date: 2026-12-02 23:00:00.000000

On the engines that run on our own keys a Clear voice is one of Sarvam's, so
`platform_voice_catalog.provider` accepts `sarvam`. A number rented at Bolna, or at the phone
carrier our own call loop runs on, has a monthly rent an operator attests, so
`platform_cost_attestations.subject` accepts `bolna_number_month` and `carrier_number_month`.

The minute prices need no change: `platform_engine_minute_prices.engine` carries no CHECK and
both engines use the `studio`, `byok_llm_voice` and `carrier` keys it already accepts. No table
is added and RLS is unchanged: both tables are platform-wide.

DOWNGRADE refuses while a row uses a new value, then restores the narrower CHECKs.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from apps.api.db.migration_offline import probe_skipped_offline

revision: str = "e5a1c7d3b904"
down_revision: str | None = "d1f8a3c6e2b9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies, not imports: a migration records what the schema became at this revision.
_CATALOG = "platform_voice_catalog"
_PROVIDER_CK = "ck_platform_voice_catalog_provider"
_PROVIDERS_OLD = "provider IN ('cartesia', 'gnani', 'thinnest')"
_PROVIDERS_NEW = "provider IN ('cartesia', 'gnani', 'thinnest', 'sarvam')"

_COSTS = "platform_cost_attestations"
_SUBJECT_CK = "ck_platform_cost_attestations_subject_enum"
_SUBJECTS_OLD = ("thinnest_topup_fee", "razorpay_topup_fee", "thinnest_number_month")
_SUBJECTS_NEW = (*_SUBJECTS_OLD, "bolna_number_month", "carrier_number_month")


def _swap(name: str, table: str, condition: str) -> None:
    op.drop_constraint(op.f(name), table, type_="check")
    op.create_check_constraint(op.f(name), table, condition)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    _swap(_PROVIDER_CK, _CATALOG, _PROVIDERS_NEW)
    _swap(_SUBJECT_CK, _COSTS, f"subject IN {_SUBJECTS_NEW!r}")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    _refuse_stranded_rows()
    _swap(_SUBJECT_CK, _COSTS, f"subject IN {_SUBJECTS_OLD!r}")
    _swap(_PROVIDER_CK, _CATALOG, _PROVIDERS_OLD)


def _refuse_stranded_rows() -> None:
    """Refuse BEFORE anything changes: an attested figure cannot be deleted (append-only), and
    an agent may speak a catalogued voice, so neither kind of row is ours to remove."""
    if probe_skipped_offline(
        "offline `--sql`: the pre-flight that refuses to narrow these CHECKs while a row uses a\n"
        "new value was NOT run. Check first with:\n"
        "SELECT count(*) FROM platform_voice_catalog WHERE provider = 'sarvam';\n"
        "SELECT count(*) FROM platform_cost_attestations "
        "WHERE subject IN ('bolna_number_month', 'carrier_number_month');"
    ):
        return
    bind = op.get_bind()
    stranded = {
        "voice": bind.execute(
            sa.text(f"SELECT count(*) FROM {_CATALOG} WHERE provider = 'sarvam'")
        ).scalar_one(),
        "number rent": bind.execute(
            sa.text(
                f"SELECT count(*) FROM {_COSTS} "
                "WHERE subject IN ('bolna_number_month', 'carrier_number_month')"
            )
        ).scalar_one(),
    }
    if any(stranded.values()):
        held = ", ".join(f"{count} {what} row(s)" for what, count in stranded.items() if count)
        raise RuntimeError(f"{held} use a value this downgrade would refuse; keep this revision.")
