"""The wording temperature and filler timing every agent is published with are console
settings, stated on every agent write, and republished when saved or when a deploy moves their
default."""

from __future__ import annotations

import pytest
from apps.api.agents import live_apply, prompts
from apps.api.agents.service import _load_agent, _to_config
from apps.api.agents.voice_stamp import stamp_of
from apps.api.core.platform_config import LIVE_AGENTS, applies_rule
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.ops.config_service import validated_value
from calevate_shared.config import Settings
from tests.agent_config_fixtures import _cfg
from tests.call_handling_test import _tenant
from tests.engine_subjects.bolna import BolnaDouble, over
from tests.hosted_voice_fakes import HostingEngine

KEYS = (
    "call_temperature_tenths",
    "call_thinking_delay_ms",
    "call_thinking_repeat_ms",
)


def test_the_defaults_are_the_values_agents_were_published_with() -> None:
    settings = get_settings()
    assert settings.call_temperature_tenths == 3
    assert settings.call_thinking_delay_ms == 3500
    assert settings.call_thinking_repeat_ms == 2500


@pytest.mark.parametrize(
    ("key", "inside", "outside"),
    [
        ("call_temperature_tenths", (0, 20), (-1, 21)),
        ("call_thinking_delay_ms", (200, 5000), (199, 5001)),
        ("call_thinking_repeat_ms", (1000, 10_000), (999, 10_001)),
    ],
)
def test_each_takes_its_range_and_republishes_live_agents(
    key: str, inside: tuple[int, int], outside: tuple[int, int]
) -> None:
    for good in inside:
        assert validated_value(key, good) == good
    for bad in outside:
        with pytest.raises(Exception):  # noqa: B017 - the range refusal, whatever its class
            validated_value(key, bad)
    assert applies_rule(key).applies == LIVE_AGENTS


def test_a_deploy_that_moves_a_default_moves_the_revision(monkeypatch: pytest.MonkeyPatch) -> None:
    before = live_apply.platform_prompt_revision()
    field = Settings.model_fields["call_thinking_delay_ms"]
    monkeypatch.setattr(field, "default", 2100)
    assert live_apply.platform_prompt_revision() != before
    assert set(KEYS) <= set(live_apply.ENGINE_CONSOLE_DEFAULT_KEYS)


def test_a_bolna_call_is_stamped_without_a_filler_delay() -> None:
    """Bolna plays no filler line, so its calls did not run on the published delay."""
    assert stamp_of(_cfg(thinking_delay_ms=3000), over(BolnaDouble()))["filler_delay_ms"] is None


async def test_publish_reads_the_console(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id, agent_id, _headers = await _tenant()
    monkeypatch.setattr(get_settings(), "call_temperature_tenths", 5)
    monkeypatch.setattr(get_settings(), "call_thinking_delay_ms", 1500)
    monkeypatch.setattr(get_settings(), "call_thinking_repeat_ms", 4000)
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
    assert (cfg.temperature, cfg.thinking_delay_ms, cfg.thinking_repeat_ms) == (0.5, 1500, 4000)
    assert not {"temperature", "thinking_delay_ms", "thinking_repeat_ms"} & set(cfg.model_dump())
