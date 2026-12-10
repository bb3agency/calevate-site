"""An agent config published on Bolna's account in memory, for tests of what one call setting
puts in the agent document."""

from __future__ import annotations

from typing import Any

import pytest
from apps.api.core.settings import get_settings
from apps.api.engine.bolna import BolnaEngine
from calevate_shared.engine import AgentConfig
from calevate_shared.engine_scope import vendor_id
from tests.agent_config_fixtures import _cfg
from tests.engine_subjects.bolna import BolnaDouble, over


def bolna_cfg(**update: Any) -> AgentConfig:
    """`_cfg` with the voice and webhook a Bolna publish needs."""
    return _cfg(
        engine_voice_id="sarvam-v3-priya",
        webhook_url="https://hooks.calevate.example/hooks/v1/engine/bolna",
        **update,
    )


def bolna_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """The keys a Bolna publish installs on the agent, and the address its actions call."""
    for name in ("sarvam_voice_api_key", "gemini_api_key", "cartesia_api_key"):
        monkeypatch.setattr(get_settings(), name, f"{name}-value")
    monkeypatch.setattr(get_settings(), "engine_actions_base_url", "https://api.calevate.example")


async def published(cfg: AgentConfig) -> tuple[BolnaDouble, BolnaEngine, str, dict[str, Any]]:
    """`cfg` created on a fresh account: the account, the adapter, the handle and the stored
    agent document."""
    vendor = BolnaDouble()
    engine = over(vendor)
    ref = await engine.create_agent(cfg)
    return vendor, engine, ref, vendor.agents[vendor_id(ref)]


def task_config(document: dict[str, Any]) -> dict[str, Any]:
    """The call settings of the agent's one task (Bolna's `ConversationConfig`)."""
    config: dict[str, Any] = document["tasks"][0]["task_config"]
    return config


def llm_config(document: dict[str, Any]) -> dict[str, Any]:
    config: dict[str, Any] = document["tasks"][0]["tools_config"]["llm_agent"]["llm_config"]
    return config


__all__ = ["bolna_cfg", "bolna_keys", "llm_config", "published", "task_config"]
