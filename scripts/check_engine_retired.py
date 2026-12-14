"""Preflight: refuse to deploy onto a database still using the engine D-1124 retired (`thinnest`).

This release has no adapter for it (D-1124): a handle it issued resolves to no engine
(`calevate_shared.engine_scope.is_retired_handle`) and is left alone in our records. That is
safe only once nothing of ours still runs there, so the deploy stops, before migrations and
before any container is swapped (the `migrate` service of `compose.prod.yml` runs it first),
while the database says otherwise:

* the engine saved on Switch engine is `thinnest` (it wins over `.env`, D-1121): every new call
  would be refused;
* it left records and nobody has pressed "This engine is gone" for it
  (`closed_engines`, `ops/engine_gone`): an agent, a live inbound line, a going campaign or a
  number still on it would reach nobody, and its number would go on being charged;
* one of its calls has not settled: its results would never be read.

`ENGINE=thinnest` in `.env` is `check_deploy_env`'s refusal (`engine_retired`); this one reads
the database, which that pure gate cannot. Whether each of its recordings was copied to our
own store cannot be read from our records (a call with no copy may simply not have been
recorded), so it is counted and printed for the operator, never decided here.

Tenant tables are read tenant by tenant under their own policy; the directory is the only
admin-role read, as in `ops/engine_gone`. It changes nothing.

    uv run python -m scripts.check_engine_retired

Exit 0 when the deploy may go ahead, 1 when it must not.
"""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import dataclass
from typing import Final
from uuid import UUID

from apps.api.core.settings import get_settings
from apps.api.db.session import admin_session, tenant_session, untenanted_session
from calevate_shared.engine_scope import UNNAMED_HANDLE_PATTERN
from sqlalchemy import text

RETIRED: Final = "thinnest"
#: False on a database no migration has reached: a first deploy, with nothing to have left.
_MIGRATED: Final = text("SELECT to_regclass('public.platform_settings') IS NOT NULL")
_DIRECTORY: Final = text("SELECT id FROM organizations ORDER BY id")
_SAVED: Final = text(
    "SELECT key, value FROM platform_settings WHERE key IN ('engine', 'closed_engines')"
)
#: What the retired engine still holds for one tenant in our records: anything that would ring
#: there, calls still open, and finished calls with no copy of a recording.
_LEFT: Final = text(
    "SELECT "
    "(SELECT count(*) FROM agents WHERE engine_agent_ref ~ :mine AND deleted_at IS NULL "
    "AND archived_at IS NULL AND status IN ('live', 'paused')) "
    "+ (SELECT count(*) FROM inbound_lines WHERE engine_agent_ref ~ :mine "
    "AND archived_at IS NULL AND published_at IS NOT NULL) "
    "+ (SELECT count(*) FROM campaigns WHERE engine_agent_ref ~ :mine AND archived_at IS NULL "
    "AND status IN ('running', 'paused')) "
    "+ (SELECT count(*) FROM phone_numbers WHERE provider = :retired AND released_at IS NULL), "
    "(SELECT count(*) FROM calls WHERE engine_call_id ~ :mine), "
    "(SELECT count(*) FROM calls WHERE engine_call_id ~ :mine "
    "AND status IN ('queued', 'ringing', 'in_progress')), "
    "(SELECT count(*) FROM calls WHERE engine_call_id ~ :mine AND status = 'completed' "
    "AND coalesce(duration_s, 0) > 0 AND recording_url IS NULL)"
)


@dataclass(frozen=True, slots=True)
class Left:
    working: int = 0
    calls: int = 0
    open_calls: int = 0
    uncopied_recordings: int = 0

    def __add__(self, other: Left) -> Left:
        return Left(
            self.working + other.working,
            self.calls + other.calls,
            self.open_calls + other.open_calls,
            self.uncopied_recordings + other.uncopied_recordings,
        )


def _text(value: object) -> str:
    """A `platform_settings` value as the string it holds (stored as JSON)."""
    if isinstance(value, str):
        try:
            loaded = json.loads(value)
        except ValueError:
            return value
        return loaded if isinstance(loaded, str) else value
    return value if isinstance(value, str) else ""


async def is_migrated() -> bool:
    async with untenanted_session() as session:
        return bool((await session.execute(_MIGRATED)).scalar_one())


async def saved_settings() -> dict[str, str]:
    async with untenanted_session() as session:
        rows = (await session.execute(_SAVED)).all()
    return {str(key): _text(value) for key, value in rows}


async def what_is_left() -> Left:
    async with admin_session() as directory:
        tenants = [UUID(str(t)) for t in (await directory.execute(_DIRECTORY)).scalars()]
    total = Left()
    for tenant_id in tenants:
        async with tenant_session(tenant_id) as session:
            row = (
                await session.execute(_LEFT, {"mine": UNNAMED_HANDLE_PATTERN, "retired": RETIRED})
            ).one()
            total += Left(*(int(value) for value in row))
    return total


def counts_records(saved: dict[str, str], configured: str) -> bool:
    """Whether unnamed handles in this database can be the retired engine's. Where the test double
    runs (the engine saved on Switch engine, else `.env`'s, D-1121) they are its own
    (`is_retired_handle`), so a CI or local database is not read as one the retired engine left
    behind."""
    return (saved.get("engine") or configured) != "fake"


def refusals(saved: dict[str, str], left: Left) -> list[str]:
    """Every reason this deploy must stop, as a sentence naming what to do. Pure."""
    found: list[str] = []
    if saved.get("engine") == RETIRED:
        found.append(
            f"The engine saved on Switch engine is {RETIRED}, which this release no longer has. "
            "Switch to our own loop or Bolna on the release now running, then deploy again."
        )
    closed = RETIRED in saved.get("closed_engines", "").split(",")
    if (left.working or left.calls) and not closed:
        found.append(
            f"The retired engine ({RETIRED}) still has {left.working} agent(s), line(s), "
            f"campaign(s) or number(s) in our records and {left.calls} call(s), and nobody has "
            "said it is gone. Move every agent and number to our own loop or Bolna, then press "
            f"This engine is gone for {RETIRED} on the release now running. Where that button is "
            "not shown, nothing is left to close: add "
            f"{RETIRED} to Platform configuration, Engines that are gone, instead."
        )
    if left.open_calls:
        found.append(
            f"{left.open_calls} call(s) of the retired engine ({RETIRED}) have not settled, so "
            "their results would never be read. Let the release now running settle them, then "
            "deploy again."
        )
    return found


async def main_async() -> int:
    if not await is_migrated():
        print("check_engine_retired: OK (an empty database)")
        return 0
    saved = await saved_settings()
    left = await what_is_left() if counts_records(saved, get_settings().engine) else Left()
    found = refusals(saved, left)
    for sentence in found:
        print(f"[engine_retired] {sentence}", file=sys.stderr)
    if left.uncopied_recordings:
        print(
            f"check_engine_retired: {left.uncopied_recordings} answered call(s) of the retired "
            f"engine ({RETIRED}) have no recording in our store. It recorded them only if their "
            "notices said so; any it kept can no longer be copied.",
            file=sys.stderr,
        )
    if found:
        return 1
    print("check_engine_retired: OK")
    return 0


def main() -> int:
    return asyncio.run(main_async())


if __name__ == "__main__":
    sys.exit(main())
