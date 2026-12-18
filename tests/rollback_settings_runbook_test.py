"""The command in `runbooks/deploy-failed.md` §4b that keeps saved call settings across a
rollback to 0.11.0, run as printed: an operator pastes it during an incident."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from apps.api.db.session import untenanted_session
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]


def _commands() -> tuple[str, str]:
    section = (ROOT / "runbooks/deploy-failed.md").read_text(encoding="utf-8").split("### 4b.")[1]
    copy, delete = re.findall(r'^sudo -u postgres psql .* -c "(.+)"$', section, flags=re.M)[:2]
    return copy, delete


@pytest.mark.asyncio
async def test_saved_call_settings_are_copied_under_every_name_0_11_0_reads() -> None:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    script = ScriptDirectory.from_config(config).get_revision("d4e8b1c6a2f9")
    assert script is not None
    renamed: dict[str, str] = script.module.RENAMED
    copy, delete = _commands()

    async with untenanted_session() as session:
        operator = uuid.uuid4()
        await session.execute(
            text("INSERT INTO admin_users (id, name, role) VALUES (:id, 'Ops', 'superadmin')"),
            {"id": operator},
        )
        await session.execute(text("DELETE FROM platform_settings"))
        for position, new in enumerate(renamed.values()):
            await session.execute(
                text(
                    "INSERT INTO platform_settings (key, value, updated_by) "
                    "VALUES (:k, to_jsonb(CAST(:v AS int)), :by)"
                ),
                {"k": new, "v": position, "by": operator},
            )

        async def saved() -> dict[str, int]:
            rows = await session.execute(text("SELECT key, value FROM platform_settings"))
            return {str(row[0]): int(row[1]) for row in rows}

        before = await saved()
        for _ in range(2):
            await session.execute(text(copy))
        assert await saved() == before | {old: before[new] for old, new in renamed.items()}
        await session.execute(text(delete))
        assert await saved() == before
        await session.rollback()
