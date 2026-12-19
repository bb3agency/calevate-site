"""A console setting that still names a model its maker has shut down.

Production saved `gemini-2.5-flash` for the Plus tier in October 2026 and Google turned it off on
1 December. The row must cost nothing: every process starts, other settings save, agents and Pip
run on a default that works, and the operator is asked to choose another.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import pytest
from apps.api.agents.assist_leg import google_assist_leg
from apps.api.agents.llm_models import resolve_llm_model
from apps.api.agents.own_model import own_model_for
from apps.api.core import platform_config as pc
from apps.api.core.settings import get_settings
from apps.api.db.session import untenanted_session
from apps.api.engine.own_stack import in_call_model
from apps.api.ops.config_routes import config_confirmation
from sqlalchemy import text
from tests.admin_security_test import _make_admin
from tests.own_call_loop_test import config
from tests.platform_config_routes_test import _auth, _client, _etag
from whyb_shared.config import Settings
from whyb_shared.engine import COPILOT_FAST_MODEL_DEFAULT, PLATFORM_DEFAULT_LLM_MODEL
from whyb_shared.model_lifecycle import is_shut_down

GONE = "gemini-2.5-flash"
#: Every setting that names a language model of ours and could hold it.
MODEL_KEYS = (
    "llm_tier_plus_model",
    "platform_llm_model",
    "in_call_model_default",
    "copilot_fast_model",
)
OTHER_KEY = "pip_notes_hot_lead_hours"


async def _forget() -> None:
    async with untenanted_session() as session:
        await session.execute(
            text("DELETE FROM platform_settings WHERE key = ANY(:keys)"),
            {"keys": [*MODEL_KEYS, OTHER_KEY]},
        )


@pytest.fixture
async def alarms(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[list[str]]:
    """The rows as an older release left them, read by a process that has just started."""
    raised: list[str] = []

    def _alert(_stage: str, code: str, **fields: Any) -> None:
        raised.append(f"{code}:{fields.get('config_key')}")

    monkeypatch.setattr(pc, "alert", _alert)
    await _forget()
    await _make_admin()
    async with untenanted_session() as session:
        admin = await session.scalar(text("SELECT id FROM admin_users LIMIT 1"))
        for key in MODEL_KEYS:
            await session.execute(
                text(
                    "INSERT INTO platform_settings (key, value, updated_by, note) "
                    "VALUES (:k, CAST(:v AS jsonb), :by, 'saved in October')"
                ),
                {"k": key, "v": json.dumps(GONE), "by": admin},
            )
    pc.reset_for_test()
    await pc.refresh(force=True)
    yield raised
    await _forget()
    pc.reset_for_test()
    await pc.refresh(force=True)


def test_only_a_model_past_its_last_day_is_shut_down() -> None:
    assert is_shut_down(GONE)
    assert not is_shut_down(PLATFORM_DEFAULT_LLM_MODEL)
    assert not is_shut_down("no model of ours")


async def test_the_process_runs_on_the_defaults_and_says_which_to_choose_again(
    alarms: list[str],
) -> None:
    for key in MODEL_KEYS:
        assert getattr(get_settings(), key) == Settings.model_fields[key].default, key
        assert f"platform_config_row_invalid:{key}" in alarms
    async with untenanted_session() as session:
        assert await pc.committed_value(session, "platform_llm_model") != GONE


async def test_an_agent_and_pip_fall_to_the_platforms_own_model(alarms: list[str]) -> None:
    default = get_settings().in_call_model_default
    assert own_model_for(f"byok:{GONE}") == default
    assert in_call_model(config(uuid4(), uuid4(), engine_own_model=GONE)) == default
    assert resolve_llm_model(agent_model=None, organization_model=None).model == (
        PLATFORM_DEFAULT_LLM_MODEL
    )
    assert google_assist_leg().model == COPILOT_FAST_MODEL_DEFAULT


async def test_the_console_opens_saves_the_rest_and_refuses_that_model(
    alarms: list[str],
) -> None:
    token = await _make_admin()
    async with _client() as http:
        listed = await http.get("/v1/ops/config", headers=_auth(token))
        assert listed.status_code == 200, listed.text
        plus = next(f for f in listed.json()["fields"] if f["key"] == "llm_tier_plus_model")
        assert (plus["value"], plus["source"]) == (plus["default"], "default")
        offered = {o["value"]: o["unavailable_reason"] for o in plus["options"]}
        assert "shut it down" in offered[GONE]

        saved = await http.put(
            f"/v1/ops/config/{OTHER_KEY}",
            headers=_auth(token, config_confirmation(OTHER_KEY), await _etag(OTHER_KEY)),
            json={"value": 5, "reason": "another setting beside the old row"},
        )
        assert saved.status_code == 200, saved.text

        key = "llm_tier_plus_model"
        again = await http.put(
            f"/v1/ops/config/{key}",
            headers=_auth(token, config_confirmation(key), await _etag(key)),
            json={"value": GONE, "reason": "the same model again"},
        )
        assert again.status_code == 422, again.text
        assert again.json()["type"].endswith("/config_model_shut_down")
        other = await http.put(
            f"/v1/ops/config/{key}",
            headers=_auth(token, config_confirmation(key), await _etag(key)),
            json={"value": PLATFORM_DEFAULT_LLM_MODEL, "reason": "a model that runs"},
        )
        assert other.status_code == 200, other.text
