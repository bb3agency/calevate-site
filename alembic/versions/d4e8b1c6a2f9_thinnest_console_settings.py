"""ThinnestAI's console settings: the shared ones renamed, the rest retired (10 Dec 2026, D-1124)

Revision ID: d4e8b1c6a2f9
Revises: a9c4e2d7b318
Create Date: 2026-12-10 12:00:00.000000

ThinnestAI left the code with D-1124. Fourteen of its `thinnest_*` console settings were never
its alone: Bolna and our own call loop read them too (the pause, the silence waits, the filler
timing, the interrupt words, the wording temperature, the reply length, the in-call model), so
`Settings` keeps them under engine-neutral names and a saved value moves with its name. Without
the rename every operator's choice would silently fall back to the code default at deploy.

The other `thinnest_*` rows belong to settings that left `Settings` with the engine. A row
saved under one would make every process log `platform_config_row_unmanaged` on each config
load, so it is deleted, as `b7e4c2d9f1a3` did for `thinnest_reply_languages`, and printed.

A migration rather than a console action for that revision's reason: the console's revert
refuses a key `Settings` does not declare. The `platform_settings` trigger bumps the config
version, so every process re-reads.

The downgrade renames the shared rows back. The retired rows stay gone: the downgrade changes
no schema, and the release they belong to reads its own defaults without them.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from apps.api.db.migration_offline import execute_data_statement, is_offline

revision: str = "d4e8b1c6a2f9"
down_revision: str | None = "a9c4e2d7b318"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The old key -> the name `Settings` holds it under now.
RENAMED: dict[str, str] = {
    "thinnest_acknowledgements": "call_acknowledgements",
    "thinnest_agent_temperature_tenths": "call_temperature_tenths",
    "thinnest_early_answers": "call_early_answers",
    "thinnest_end_after_silence_seconds": "call_end_after_silence_seconds",
    "thinnest_interrupt_words": "call_interrupt_words",
    "thinnest_nudge_after_seconds": "call_nudge_after_seconds",
    "thinnest_nudge_count": "call_nudge_count",
    "thinnest_opening_wait_ms": "call_opening_wait_ms",
    "thinnest_own_model_default": "in_call_model_default",
    "thinnest_reask_after_ms": "call_reask_after_ms",
    "thinnest_reply_length": "call_reply_length",
    "thinnest_thinking_delay_ms": "call_thinking_delay_ms",
    "thinnest_thinking_repeat_ms": "call_thinking_repeat_ms",
    "thinnest_turn_silence_ms": "call_turn_silence_ms",
}

#: Every other `thinnest_*` row: a setting that left `Settings` with the engine.
_RETIRED_SQL = "DELETE FROM platform_settings WHERE key LIKE 'thinnest\\_%'"


def _rename(old: str, new: str) -> sa.TextClause:
    # A row already saved under the new name wins; the old one is then retired below.
    return sa.text(
        f"UPDATE platform_settings SET key = '{new}' WHERE key = '{old}' "
        f"AND NOT EXISTS (SELECT 1 FROM platform_settings WHERE key = '{new}')"
    )


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    for old, new in RENAMED.items():
        execute_data_statement(_rename(old, new), note=f"Renamed {old} to {new}.")
    if is_offline():
        execute_data_statement(
            sa.text(_RETIRED_SQL), note="Deleted the retired thinnest_* platform_settings rows."
        )
        return
    for key, value, by, at in (
        op.get_bind()
        .execute(
            sa.text(f"{_RETIRED_SQL} RETURNING key, value::text, updated_by::text, updated_at::text")
        )
        .all()
    ):
        print(f"retired platform_settings row {key}: value={value} updated_by={by} updated_at={at}")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    for old, new in RENAMED.items():
        execute_data_statement(_rename(new, old), note=f"Renamed {new} back to {old}.")
