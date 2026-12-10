"""How many words a caller must say to stop the agent: the console's `call_interrupt_words`
(founder, 23 Oct 2026), 2 by default, stated on every agent write."""

from __future__ import annotations

import pytest
from apps.api.agents import prompts
from apps.api.agents.service import _load_agent, _to_config
from apps.api.core.platform_config import LIVE_AGENTS, applies_rule
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.ops.config_service import validated_value
from tests.bolna_published import bolna_cfg, bolna_keys, published, task_config
from tests.call_handling_test import _tenant
from tests.hosted_voice_fakes import HostingEngine


@pytest.mark.parametrize(("words", "sent"), [(1, 1), (2, 1), (6, 5)])
async def test_every_write_states_the_console_count(
    monkeypatch: pytest.MonkeyPatch, words: int, sent: int
) -> None:
    """Bolna stops the agent on MORE words than its figure, so a count of n is sent as n-1;
    its 0 would switch interruptions off, so one word is sent as 1 too."""
    bolna_keys(monkeypatch)
    _vendor, _engine, _ref, document = await published(bolna_cfg(interrupt_words=words))
    assert task_config(document)["number_of_words_for_interruption"] == sent


def test_the_console_defaults_to_two_takes_one_to_six_and_republishes_live_agents() -> None:
    assert get_settings().call_interrupt_words == 2
    assert validated_value("call_interrupt_words", 1) == 1
    for bad in (0, 7):
        with pytest.raises(Exception):  # noqa: B017 - the range refusal, whatever its class
            validated_value("call_interrupt_words", bad)
    assert applies_rule("call_interrupt_words").applies == LIVE_AGENTS


async def test_publish_reads_the_console(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id, agent_id, _headers = await _tenant()
    monkeypatch.setattr(get_settings(), "call_interrupt_words", 1)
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
    assert cfg.interrupt_words == 1
    assert "interrupt_words" not in cfg.model_dump()
