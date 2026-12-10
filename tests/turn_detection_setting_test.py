"""How agents know the caller has finished: the console's `own_loop_turn_detection` (D-849,
D-940), an operator's per-agent mode over it, and the spoken acknowledgements switch
`call_acknowledgements`, which Bolna takes as `backchanneling`."""

from __future__ import annotations

import pytest
from apps.api.agents import prompts
from apps.api.agents.call_handling import turn_detection_of
from apps.api.agents.service import _load_agent, _to_config
from apps.api.core.errors import ProblemError
from apps.api.core.platform_config import LIVE_AGENTS, applies_rule
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.ops.config_catalog import CONTROL_HINTS
from apps.api.ops.config_service import validated_value
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from tests.bolna_published import bolna_cfg, bolna_keys, published, task_config
from tests.call_handling_test import _tenant
from tests.hosted_voice_fakes import HostingEngine


@pytest.mark.parametrize("spoken", [True, False])
async def test_bolna_is_sent_the_acknowledgements_switch(
    monkeypatch: pytest.MonkeyPatch, spoken: bool
) -> None:
    bolna_keys(monkeypatch)
    _vendor, _engine, _ref, document = await published(bolna_cfg(acknowledgements=spoken))
    assert task_config(document)["backchanneling"] is spoken


def test_the_console_takes_only_our_loops_modes_and_republishes_live_agents() -> None:
    assert get_settings().call_acknowledgements is False
    assert validated_value("own_loop_turn_detection", "timer_v2") == "timer_v2"
    with pytest.raises(ProblemError):
        validated_value("own_loop_turn_detection", "fast")
    offered = {option.value for option in CONTROL_HINTS["own_loop_turn_detection"].options}
    assert offered == {"timer", "ear", "timer_v2"}
    for key in ("own_loop_turn_detection", "call_acknowledgements"):
        assert applies_rule(key).applies == LIVE_AGENTS


async def test_publish_reads_the_console(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id, agent_id, _headers = await _tenant()
    monkeypatch.setattr(get_settings(), "own_loop_turn_detection", "timer")
    monkeypatch.setattr(get_settings(), "call_acknowledgements", True)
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
    assert (cfg.turn_detection, cfg.acknowledgements) == ("timer", True)
    assert "turn_detection" not in cfg.model_dump()


async def test_the_column_holds_timer_v2_and_refuses_an_unknown_mode() -> None:
    assert turn_detection_of("timer_v2") == "timer_v2"
    tenant_id, agent_id, _headers = await _tenant()
    async with tenant_session(tenant_id) as session:
        await prompts.write_prompt_version(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            body="Greet the caller and take their order.",
            notes=None,
            created_by=None,
        )
        await session.execute(
            text("UPDATE agents SET turn_detection = 'timer_v2' WHERE id = :id"), {"id": agent_id}
        )
        cfg = _to_config(
            tenant_id, await _load_agent(session, tenant_id, agent_id), engine=HostingEngine()
        )
        assert cfg.turn_detection == "timer_v2"
        with pytest.raises(IntegrityError, match="turn_detection"):
            await session.execute(
                text("UPDATE agents SET turn_detection = 'timer_v3' WHERE id = :id"),
                {"id": agent_id},
            )
