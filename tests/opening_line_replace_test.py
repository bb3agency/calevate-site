"""Replacing an agent's opening line in place (D-846): the line callers hear changes, the rest
of the script is kept, and an autosaved working copy follows only if the owner left its line
alone."""

from __future__ import annotations

import uuid

import pytest
from apps.api.agents import script_builder
from apps.api.agents.roster import agent_by_id
from apps.api.db.session import tenant_session
from calevate_shared.call_script import SCRIPT_SCHEMA_VERSION, CallScript
from tests.conftest import _owner_of, create_org_with_receptionist

OLD_OPENING = "Namaskaram, Raghava Organics nunchi matladutunnamu. Meeku ela sahayam cheyagalamu?"


async def _agent() -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    created = await create_org_with_receptionist(
        name="Raghava Organics",
        slug=f"ol-{uuid.uuid4().hex[:8]}",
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
                schema_version=SCRIPT_SCHEMA_VERSION,
                opening_line=OLD_OPENING,
                goal="Take the order.",
            ),
            notes=None,
            created_by=None,
        )
    return tenant_id, agent_id, await _owner_of(tenant_id)


@pytest.mark.anyio
async def test_the_opening_line_is_replaced_in_place_and_the_rest_of_the_script_kept() -> None:
    tenant_id, agent_id, owner = await _agent()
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
    assert loaded.script.goal == "Take the order."


@pytest.mark.anyio
async def test_the_working_copy_follows_the_new_line_unless_the_owner_changed_it() -> None:
    tenant_id, agent_id, owner = await _agent()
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
