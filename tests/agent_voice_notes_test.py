"""How an agent should sound, taught by its owner (`agents/voice_notes`): kept per agent,
deduplicated, capped, retired rather than deleted, written into the agent's script, and seen
by no other client (hard rule 1)."""

from __future__ import annotations

import pytest
from apps.api.agents import voice_notes
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session, untenanted_session
from sqlalchemy import text
from tests.agent_config_fixtures import _cfg
from tests.call_handling_test import _runs
from tests.lead_columns_test import _tenant


async def test_notes_are_kept_once_retired_not_deleted_and_private_to_the_client() -> None:
    t = await _tenant()
    async with tenant_session(t.tenant_id) as session:
        first = await voice_notes.add_note(
            session,
            tenant_id=t.tenant_id,
            agent_id=t.agent_id,
            language="te-IN",
            note="Say it   slower",
            source="Campaign: Rytu, scenario 2.1",
            created_by=None,
        )
        again = await voice_notes.add_note(
            session,
            tenant_id=t.tenant_id,
            agent_id=t.agent_id,
            language="te-IN",
            note="say it slower",
            source="",
            created_by=None,
        )
        assert again.id == first.id and first.note == "Say it slower"
        assert await voice_notes.load(session, agent_id=t.agent_id) == (("te-IN", "Say it slower"),)
        assert await voice_notes.retire_note(
            session, tenant_id=t.tenant_id, agent_id=t.agent_id, note_id=first.id
        )
        assert await voice_notes.load(session, agent_id=t.agent_id) == ()
        kept = (await session.execute(text("SELECT count(*) FROM agent_voice_notes"))).scalar()
        assert kept == 1

    other = await _tenant()
    async with tenant_session(other.tenant_id) as session:
        rows = (await session.execute(text("SELECT count(*) FROM agent_voice_notes"))).scalar()
    assert rows == 0


async def test_a_note_taught_or_retired_reaches_a_live_agents_next_call() -> None:
    """It waited for the owner to put something else live, which an agent whose lines and
    campaigns hold the scripts gives them nothing to do for."""
    t = await _tenant()
    queued = [("agent", t.agent_id, ["voice_note"])]
    async with tenant_session(t.tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET status = 'draft' WHERE id = :a"), {"a": t.agent_id}
        )
        await voice_notes.add_note(
            session,
            tenant_id=t.tenant_id,
            agent_id=t.agent_id,
            language="",
            note="Warmer",
            source="",
            created_by=None,
        )
    assert await _runs(t.tenant_id) == [], "its first publish carries the note"
    async with tenant_session(t.tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET status = 'live' WHERE id = :a"), {"a": t.agent_id}
        )
        note = await voice_notes.add_note(
            session,
            tenant_id=t.tenant_id,
            agent_id=t.agent_id,
            language="",
            note="Slower",
            source="",
            created_by=None,
        )
    assert await _runs(t.tenant_id) == queued
    async with untenanted_session() as session:
        await session.execute(
            text("UPDATE live_apply_runs SET status = 'superseded' WHERE tenant_id = :t"),
            {"t": t.tenant_id},
        )
    for found in (True, False):
        async with tenant_session(t.tenant_id) as session:
            assert (
                await voice_notes.retire_note(
                    session, tenant_id=t.tenant_id, agent_id=t.agent_id, note_id=note.id
                )
                is found
            )
        assert await _runs(t.tenant_id) == queued


async def test_an_unknown_language_and_a_full_set_are_refused() -> None:
    t = await _tenant()
    async with tenant_session(t.tenant_id) as session:
        with pytest.raises(ProblemError) as bad:
            await voice_notes.add_note(
                session,
                tenant_id=t.tenant_id,
                agent_id=t.agent_id,
                language="xx-XX",
                note="slower",
                source="",
                created_by=None,
            )
        assert bad.value.code == "voice_note_language"
        for i in range(voice_notes.MAX_ACTIVE_NOTES):
            await voice_notes.add_note(
                session,
                tenant_id=t.tenant_id,
                agent_id=t.agent_id,
                language="",
                note=f"note {i}",
                source="",
                created_by=None,
            )
        with pytest.raises(ProblemError) as full:
            await voice_notes.add_note(
                session,
                tenant_id=t.tenant_id,
                agent_id=t.agent_id,
                language="",
                note="one more",
                source="",
                created_by=None,
            )
        assert full.value.code == "voice_notes_full"


def test_the_notes_follow_the_script_inside_it() -> None:
    cfg = _cfg()
    taught = voice_notes.with_voice_notes(cfg, [("te-IN", "slower"), ("", "warmer")])
    body = taught.system_prompt or ""
    assert body.startswith((cfg.system_prompt or "").rstrip())
    assert voice_notes.VOICE_NOTES_HEADER in body
    assert "- (Telugu) slower" in body and "- warmer" in body
    assert voice_notes.with_voice_notes(cfg, ()) is cfg
