"""A client with a written script published to an engine whose knowledge base is per engine
agent, text only, and fetches a link itself, for tests of what the knowledge paths send it
(`kb.service.publish_source`, `kb.service.converge_agent_knowledge`, `kb.agent_view`).

The engine is the fake under its own name, so `get_engine()` answers it while `_selected` is
open and its routes are recorded as `fake`.
"""

from __future__ import annotations

import uuid

from apps.api.agents import prompts
from apps.api.agents.service import publish_agent
from apps.api.agents.t0_block import T0_HEADER
from apps.api.db.session import tenant_session
from apps.api.engine import reset_engine_cache
from apps.api.engine.fake import DEFAULT_FAKE_CAPABILITIES, FakeEngine
from calevate_shared.engine import AgentConfig, EngineAgentRef, EngineKBRef, KBSourceRef
from sqlalchemy import text
from tests.conftest import accept_agreements, create_org_with_receptionist
from tests.hosted_voice_fakes import selected as _selected

FACTS = f"{T0_HEADER}\nHours: mon 09:30-18:00; sun closed\nService: Root canal - Rs 8000"
SCRIPT = f"[IDENTITY] Sunrise Clinic receptionist\n{FACTS}\n[TASK FLOW]\nGreet, then book.\n"

#: A knowledge base that takes pasted text or a page address and no file.
TEXT_ONLY_KB = DEFAULT_FAKE_CAPABILITIES.model_copy(
    update={"kb_text_only": True, "kb_fetches_url": True}
)


class _KbEngine(FakeEngine):
    """Records what each attach and detach was handed."""

    def __init__(self) -> None:
        super().__init__(capabilities=TEXT_ONLY_KB)
        #: (title, text) of every document attached.
        self.attached: list[tuple[str, str]] = []
        self.detached: list[str] = []
        #: Every page posted as an address, refused or not.
        self.linked: list[str] = []

    async def attach_kb(
        self, ref: EngineAgentRef, source: KBSourceRef, *, agent: AgentConfig | None = None
    ) -> EngineKBRef:
        if source.source_url:
            self.linked.append(source.source_url)
        handle = await super().attach_kb(ref, source, agent=agent)
        self.attached.append((source.title, source.text))
        return handle

    async def detach_kb(
        self, ref: EngineAgentRef, kb: EngineKBRef, *, agent: AgentConfig | None = None
    ) -> None:
        await super().detach_kb(ref, kb, agent=agent)
        self.detached.append(kb)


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
    "TEXT_ONLY_KB",
    "_KbEngine",
    "_agent",
    "_publish",
    "_selected",
    "_write",
]
