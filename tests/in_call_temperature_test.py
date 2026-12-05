"""Every call runs at the console's temperature, whichever model answers it (D-1088).

D-1078 published our own Gemini 3 agents at Google's default 1.0; after the production call of
1 Dec 2026 (a reaction before nearly every reply, the call-back time asked three times) the
console's `thinnest_agent_temperature_tenths` governs our own model again.
"""

from __future__ import annotations

from apps.api.engine.publish_view import publish_view
from apps.api.engine.thinnest import ThinnestEngine
from calevate_shared.engine import THINNEST_OWN_MODEL_DEFAULT, call_temperature
from tests.thinnest_engine_test import _cfg


def test_our_own_gemini_3_model_runs_at_the_console_temperature() -> None:
    cfg = _cfg(temperature=0.3, engine_own_model=THINNEST_OWN_MODEL_DEFAULT)
    assert call_temperature(cfg) == 0.3
    body = ThinnestEngine(api_key="ta_live_test")._agent_body(cfg)
    assert body["temperature"] == 0.3
    assert body["byok"] == "llm"


def test_the_engines_own_model_keeps_the_console_temperature() -> None:
    cfg = _cfg(temperature=0.4)
    assert call_temperature(cfg) == 0.4
    assert ThinnestEngine(api_key="ta_live_test")._agent_body(cfg)["temperature"] == 0.4


def test_what_was_sent_shows_the_temperature_the_call_runs_at() -> None:
    cfg = _cfg(temperature=0.3, engine_own_model=THINNEST_OWN_MODEL_DEFAULT)
    view = publish_view(ThinnestEngine(api_key="ta_live_test"), cfg)
    assert {s.key: s.value for s in view.settings}["temperature"] == "0.3"
