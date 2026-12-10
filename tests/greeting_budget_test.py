"""The room the opening line has in what an agent says first, and the opening-line edits.

A greeting budget exists only where the engine sets a ceiling on the greeting; neither Bolna
nor our own loop sets one, so an agent read carries none. Shortening the opening line in place
(D-846) and the caller-memory switch, which needs no room in the opening (D-865), remain.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from apps.api.agents import script_builder
from apps.api.agents.engine_limits import greeting_budget
from apps.api.agents.publishing import set_caller_memory
from apps.api.agents.roster import agent_by_id
from apps.api.db.session import tenant_session
from apps.api.engine.fake import FakeEngine
from calevate_shared.call_script import SCRIPT_SCHEMA_VERSION, CallScript
from calevate_shared.engine import DisclosurePosture
from sqlalchemy import text
from tests.conftest import _owner_of, create_org_with_receptionist

AI = "Idi Raghava Organics AI assistant."
RECORDING = "Ee call record avutundi."
MEMORY = "Meeru adigina daani gurinchi oka chinna note gurtu pettukuntanu."


def _posture(**on: bool) -> DisclosurePosture:
    return DisclosurePosture(
        ai_disclosure_line=AI,
        ai_disclosure_enabled=on.get("ai", False),
        recording_notice_line=RECORDING,
        recording_notice_enabled=on.get("recording", False),
        caller_memory_notice_line=MEMORY,
        caller_memory_enabled=on.get("memory", False),
    )


def test_an_engine_with_no_ceiling_has_no_budget() -> None:
    budget = greeting_budget(
        FakeEngine(), posture=_posture(), opening="x", direction="inbound", language="te-IN"
    )
    assert budget is None


# --- the switches, end to end -----------------------------------------------------------


async def _agent(opening: str) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    created = await create_org_with_receptionist(
        name="Raghava Organics",
        slug=f"gb-{uuid.uuid4().hex[:8]}",
        vertical_template="real_estate",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id, agent_id = created["id"], created["agent_id"]
    async with tenant_session(tenant_id) as session:
        await script_builder.save_agent_script(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            script=CallScript(
                schema_version=SCRIPT_SCHEMA_VERSION, opening_line=opening, goal="Take the order."
            ),
            notes=None,
            created_by=None,
        )
        await session.execute(
            text("UPDATE agents SET caller_memory_enabled = false WHERE id = :aid"),
            {"aid": agent_id},
        )
        await session.execute(
            text(
                "UPDATE organizations SET notice_ai_enabled = false, "
                "notice_recording_enabled = false "
                "WHERE id = (SELECT tenant_id FROM agents WHERE id = :aid)"
            ),
            {"aid": agent_id},
        )
    return tenant_id, agent_id, await _owner_of(tenant_id)


async def _row(tenant_id: uuid.UUID, agent_id: uuid.UUID) -> Any:
    async with tenant_session(tenant_id) as session:
        return (
            await session.execute(
                text(
                    "SELECT a.caller_memory_enabled, o.notice_ai_enabled, "
                    "o.caller_memory_attested_at FROM agents a "
                    "JOIN organizations o ON o.id = a.tenant_id WHERE a.id = :aid"
                ),
                {"aid": agent_id},
            )
        ).one()


@pytest.mark.anyio
async def test_remembering_callers_needs_no_room_in_the_opening() -> None:
    """The memory sentence is said with the goodbye (D-865), so a full opening line does
    not stop the switch."""
    tenant_id, agent_id, owner = await _agent("a" * 180)
    on = await set_caller_memory(
        tenant_id=tenant_id, agent_id=agent_id, enabled=True, attested_by=owner
    )
    assert on.enabled is True
    assert (await _row(tenant_id, agent_id))[0] is True


@pytest.mark.anyio
async def test_the_opening_line_is_replaced_in_place_and_the_rest_of_the_script_kept() -> None:
    tenant_id, agent_id, owner = await _agent("a" * 180)
    async with tenant_session(tenant_id) as session:
        done = await script_builder.replace_opening_line(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            opening_line="  Namaskaram, cheppandi.  ",
            created_by=owner,
        )
    assert done.opening_line == "Namaskaram, cheppandi." and done.version is not None
    async with tenant_session(tenant_id) as session:
        agent = await agent_by_id(session, agent_id)
        loaded = await script_builder.load_agent_script(session, agent_id)
    assert agent is not None and agent.script_opening_line == "Namaskaram, cheppandi."
    # The rest of the script is kept.
    assert loaded.script.goal == "Take the order."
    on = await set_caller_memory(
        tenant_id=tenant_id, agent_id=agent_id, enabled=True, attested_by=owner
    )
    assert on.enabled is True


@pytest.mark.anyio
async def test_the_working_copy_follows_the_new_line_unless_the_owner_changed_it() -> None:
    tenant_id, agent_id, owner = await _agent("a" * 180)
    async with tenant_session(tenant_id) as session:
        loaded = await script_builder.load_agent_script(session, agent_id)
        await script_builder.save_draft(
            session, agent_id, loaded.script.model_copy(update={"goal": "Take orders."})
        )
        await script_builder.replace_opening_line(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            opening_line="Namaskaram",
            created_by=owner,
        )
        draft = await script_builder.read_draft(session, agent_id)
    assert draft is not None
    assert draft.script.opening_line == "Namaskaram"
    assert draft.script.goal == "Take orders."
