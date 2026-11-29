"""The wording temperature a call runs at follows the model that answers it.

ThinnestAI always holds a temperature and passes it to our own Gemini key too, so an agent on
our own Gemini 3 model is published with Google's default, which Google asks to keep for
Gemini 3; ThinnestAI's own models keep the console's figure.
"""

from __future__ import annotations

from apps.api.engine.publish_view import publish_view
from apps.api.engine.thinnest import ThinnestEngine
from calevate_shared.engine import (
    GEMINI_3_DEFAULT_TEMPERATURE,
    THINNEST_OWN_MODEL_DEFAULT,
    call_temperature,
    keeps_default_temperature,
)
from tests.thinnest_engine_test import _cfg


def test_our_own_gemini_3_model_runs_at_googles_default() -> None:
    assert keeps_default_temperature(THINNEST_OWN_MODEL_DEFAULT)
    cfg = _cfg(temperature=0.3, engine_own_model=THINNEST_OWN_MODEL_DEFAULT)
    assert call_temperature(cfg) == GEMINI_3_DEFAULT_TEMPERATURE == 1.0
    body = ThinnestEngine(api_key="ta_live_test")._agent_body(cfg)
    assert body["temperature"] == 1.0
    assert body["byok"] == "llm"


def test_the_engines_own_model_keeps_the_console_temperature() -> None:
    cfg = _cfg(temperature=0.4)
    assert call_temperature(cfg) == 0.4
    assert ThinnestEngine(api_key="ta_live_test")._agent_body(cfg)["temperature"] == 0.4


def test_an_own_model_without_the_keep_default_rule_keeps_the_console_temperature() -> None:
    cfg = _cfg(temperature=0.4, engine_own_model="model-the-catalogue-does-not-know")
    assert call_temperature(cfg) == 0.4


def test_what_was_sent_shows_the_temperature_the_call_runs_at() -> None:
    cfg = _cfg(temperature=0.3, engine_own_model=THINNEST_OWN_MODEL_DEFAULT)
    view = publish_view(ThinnestEngine(api_key="ta_live_test"), cfg)
    assert {s.key: s.value for s in view.settings}["temperature"] == "1"
