"""One `AgentConfig` the engine-neutral tests start from, changed per test by keyword."""

from __future__ import annotations

from typing import Any

from calevate_shared.engine import AgentConfig


def _cfg(**update: Any) -> AgentConfig:
    base = AgentConfig(
        tenant_id="0199a0b0-0000-7000-8000-000000000001",
        agent_id="0199a0b0-0000-7000-8000-000000000002",
        name="Sunrise Clinic receptionist",
        direction="both",
        language_primary="te-IN",
        system_prompt="You are the receptionist.",
        opening_line="Idi AI assistant. Ee call record avutundi.",
    )
    return base.model_copy(update=update)


__all__ = ["_cfg"]
