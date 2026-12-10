"""Early answers: the console's `call_early_answers` (D-852), on by default, stated on every
agent our own call loop runs. Bolna has no such field, so its agents ignore it."""

from __future__ import annotations

import pytest
from apps.api.agents import prompts
from apps.api.agents.service import _load_agent, _to_config
from apps.api.core.platform_config import LIVE_AGENTS, applies_rule
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.ops.config_catalog import meta_for
from tests.call_handling_test import _tenant
from tests.hosted_voice_fakes import HostingEngine


def test_the_console_defaults_to_on_and_republishes_live_agents() -> None:
    assert get_settings().call_early_answers is True
    assert applies_rule("call_early_answers").applies == LIVE_AGENTS
    # The billing note is a detail, under Details since the one-line descriptions (A7-13).
    assert "billed" in (meta_for("call_early_answers").details or "")


async def test_publish_reads_the_console(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id, agent_id, _headers = await _tenant()
    monkeypatch.setattr(get_settings(), "call_early_answers", False)
    async with tenant_session(tenant_id) as session:
        await prompts.write_prompt_version(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            body="Greet the caller and take their order.",
            notes=None,
            created_by=None,
        )
        cfg = _to_config(
            tenant_id, await _load_agent(session, tenant_id, agent_id), engine=HostingEngine()
        )
    assert cfg.early_answers is False
    assert "early_answers" not in cfg.model_dump()
