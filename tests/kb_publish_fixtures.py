"""A client with a written script published to the fake engine, for tests of the knowledge
paths (`kb.service.publish_source`, `kb.service.catch_up_agent`).

`get_engine()` answers the fake while `_selected` is open, and its routes are recorded as
`fake`.
"""

from __future__ import annotations

import uuid

from apps.api.agents import prompts
from apps.api.agents.service import publish_agent
from apps.api.agents.t0_block import T0_HEADER
from apps.api.db.session import tenant_session
from apps.api.engine import reset_engine_cache
from apps.api.engine.fake import FakeEngine
from sqlalchemy import text
from tests.conftest import accept_agreements, create_org_with_receptionist
from tests.hosted_voice_fakes import selected as _selected

FACTS = f"{T0_HEADER}\nHours: mon 09:30-18:00; sun closed\nService: Root canal - Rs 8000"
SCRIPT = f"[IDENTITY] Sunrise Clinic receptionist\n{FACTS}\n[TASK FLOW]\nGreet, then book.\n"


async def _agent(script: str) -> tuple[uuid.UUID, uuid.UUID]:
    """A new client whose receptionist has `script` as its applied prompt."""
    reset_engine_cache()
    created = await create_org_with_receptionist(
        name="Facts Clinic",
        slug=f"fct-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id, agent_id = created["id"], created["agent_id"]
    await accept_agreements(uuid.UUID(str(tenant_id)))
    await _write(tenant_id, agent_id, script)
    return tenant_id, agent_id


async def _write(tenant_id: uuid.UUID, agent_id: uuid.UUID, script: str) -> None:
    async with tenant_session(tenant_id) as session:
        await prompts.write_prompt_version(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            body=script,
            notes=None,
            created_by=None,
        )
        # Applied, so the publish reads it (`live_prompt_id` is what `_load_agent` prefers).
        await session.execute(
            text("UPDATE agents SET live_prompt_id = system_prompt_id WHERE id = :a"),
            {"a": agent_id},
        )


async def _publish(tenant_id: uuid.UUID, agent_id: uuid.UUID, engine: FakeEngine) -> str:
    with _selected(engine):
        async with tenant_session(tenant_id) as session:
            return await publish_agent(session, tenant_id=tenant_id, agent_id=agent_id)


__all__ = [
    "FACTS",
    "SCRIPT",
    "_agent",
    "_publish",
    "_selected",
    "_write",
]
