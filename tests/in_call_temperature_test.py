"""Every call runs at the console's temperature, whichever model answers it (D-1088).

D-1078 published our own Gemini 3 agents at Google's default 1.0; after the production call of
1 Dec 2026 (a reaction before nearly every reply, the call-back time asked three times) the
console's `call_temperature_tenths` governs the in-call model again.
"""

from __future__ import annotations

import pytest
from apps.api.core.settings import get_settings
from apps.api.engine.publish_view import publish_view
from calevate_shared.engine import IN_CALL_MODEL_DEFAULT, call_temperature
from calevate_shared.engine_scope import vendor_id
from tests.agent_config_fixtures import _cfg
from tests.engine_subjects.bolna import BolnaDouble, over


async def test_our_gemini_3_model_runs_at_the_console_temperature(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("sarvam_voice_api_key", "gemini_api_key"):
        monkeypatch.setattr(get_settings(), name, f"{name}-value")
    vendor = BolnaDouble()
    cfg = _cfg(
        temperature=0.3,
        engine_own_model=IN_CALL_MODEL_DEFAULT,
        engine_voice_id="sarvam-v3-priya",
        webhook_url="https://hooks.calevate.example/hooks/v1/engine/bolna",
    )
    assert call_temperature(cfg) == 0.3
    ref = await over(vendor).create_agent(cfg)
    task = vendor.agents[vendor_id(ref)]["tasks"][0]
    assert task["tools_config"]["llm_agent"]["llm_config"]["temperature"] == 0.3


def test_what_was_sent_shows_the_temperature_the_call_runs_at() -> None:
    cfg = _cfg(temperature=0.3, engine_own_model=IN_CALL_MODEL_DEFAULT)
    view = publish_view(over(BolnaDouble()), cfg)
    assert {s.key: s.value for s in view.settings}["temperature"] == "0.3"
