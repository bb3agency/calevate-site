"""The session the call loop's delay measure runs on (`apps/api/worker/voice_measure.py`)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from apps.api.core.settings import get_settings
from apps.api.db.session import untenanted_session
from apps.api.main import app
from apps.api.reliability.engine_actions import (
    ACTION_NAMES,
    CALLBACK,
    CALLBACK_CANCEL,
    KNOWLEDGE_ACTION_NAME,
    OPT_OUT,
)
from apps.api.worker import voice_measure
from sqlalchemy import text
from tests.own_loop_fakes import LOOP_SETTINGS
from whyb_shared.engine import TRUTHFUL_ANSWER_MARKER
from whyb_shared.voice_session import MEASURE_PATH, MeasureRequest, VoiceSession

CLEAR = "engine:sarvam-v4-kavitha"


@pytest.fixture
def keys(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    cfg = get_settings()
    for name, value in LOOP_SETTINGS.items():
        monkeypatch.setattr(cfg, name, value)
    monkeypatch.setattr(cfg, "voice_worker_measure_keys", True)
    yield


@pytest.fixture
async def loop() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://api",
        headers={"Authorization": f"Bearer {LOOP_SETTINGS['voice_worker_api_token']}"},
    ) as client:
        yield client


@pytest.fixture
def clear_voice(monkeypatch: pytest.MonkeyPatch) -> None:
    async def picked(_request: MeasureRequest, _language: str) -> str:
        return CLEAR

    monkeypatch.setattr(voice_measure, "_voice", picked)


async def _calls() -> int:
    async with untenanted_session() as session:
        return int((await session.execute(text("SELECT count(*) FROM voice_calls"))).scalar_one())


async def test_switched_off_no_key_leaves(
    keys: None, loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "voice_worker_measure_keys", False)
    answered = await loop.post(MEASURE_PATH, json={})
    assert answered.status_code == 403
    assert answered.json()["type"].endswith(f"/{voice_measure.MEASURE_OFF}")
    assert "sk_sarvam_test" not in answered.text


async def test_only_the_loops_secret_is_answered(keys: None) -> None:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://api"
    ) as stranger:
        answered = await stranger.post(MEASURE_PATH, json={})
    assert answered.status_code == 401
    assert "sk_sarvam_test" not in answered.text


async def test_the_session_is_a_published_agents_and_leaves_no_call_behind(
    keys: None, clear_voice: None, loop: httpx.AsyncClient
) -> None:
    before = await _calls()
    answered = await loop.post(MEASURE_PATH, json={"language": "te-IN"})
    assert answered.status_code == 200, answered.text
    assert answered.headers["cache-control"] == "no-store"
    session = VoiceSession.model_validate(answered.json())
    cfg = get_settings()
    assert session.keys.sarvam.get_secret_value() == "sk_sarvam_test"
    assert session.keys.google.get_secret_value() == "gemini-test"
    # The publish's composer ran: the truthful-answer floor and the made-up business are in it.
    assert TRUTHFUL_ANSWER_MARKER in session.system_prompt
    assert voice_measure.business().name in session.system_prompt
    assert session.first_words.strip()
    assert session.hearing.model == cfg.own_stack_stt_model
    assert session.thinking.model == cfg.in_call_model_default
    assert (session.speaking.provider, session.speaking.voice) == ("sarvam", "kavitha")
    assert session.engine_call_id.startswith("measure-")
    assert session.recording_url is None and not session.tools
    assert await _calls() == before


async def test_the_check_of_our_requests_is_given_every_tool_an_agent_can_hold(
    keys: None,
    clear_voice: None,
    loop: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "engine_actions_base_url", "https://api.example.test")
    answered = await loop.post(MEASURE_PATH, json={"language": "te-IN", "tools": True})
    assert answered.status_code == 200, answered.text
    tools = {tool.name: tool for tool in VoiceSession.model_validate(answered.json()).tools}
    assert tools.keys() == {
        ACTION_NAMES[OPT_OUT],
        ACTION_NAMES[CALLBACK],
        ACTION_NAMES[CALLBACK_CANCEL],
        KNOWLEDGE_ACTION_NAME,
        "send_price_list",
        "send_on_whatsapp",
    }
    # The shape Google refuses is among them, in ours and in a client's.
    assert not tools[ACTION_NAMES[CALLBACK_CANCEL]].properties
    assert not tools["send_price_list"].properties


async def test_a_body_with_a_field_it_does_not_know_is_still_answered(
    keys: None, clear_voice: None, loop: httpx.AsyncClient
) -> None:
    answered = await loop.post(MEASURE_PATH, json={"rung": "clear", "from_a_newer_loop": 1})
    assert answered.status_code == 200, answered.text


def _row(voice_id: str) -> Any:
    return SimpleNamespace(voice_id=voice_id, gender="female")


@pytest.fixture
def catalogue(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[Any]]:
    offered = {"studio": [_row("byok:studio-1"), _row("byok:studio-2")], "clear": [_row(CLEAR)]}

    def ranked(_rows: Any, *, rung: str, **_more: Any) -> list[Any]:
        return list(offered[rung])

    async def nothing(_session: Any, **_: Any) -> tuple[Any, ...]:
        return ()

    async def default_agent(_session: Any) -> Any:
        return SimpleNamespace(voice_id="byok:studio-2")

    monkeypatch.setattr(voice_measure, "rank_voices", ranked)
    monkeypatch.setattr(voice_measure, "offered_hosted_voices", nothing)
    monkeypatch.setattr(voice_measure, "read_default_agent", default_agent)
    return offered


async def test_the_voice_is_a_new_agents_unless_one_is_named(
    keys: None, catalogue: dict[str, list[Any]]
) -> None:
    pick = voice_measure._voice
    assert await pick(MeasureRequest(), "te-IN") == "byok:studio-2"
    assert await pick(MeasureRequest(rung="clear"), "te-IN") == CLEAR
    assert await pick(MeasureRequest(voice_id="byok:studio-1"), "te-IN") == "byok:studio-1"
    with pytest.raises(Exception) as refused:
        await pick(MeasureRequest(rung="clear", voice_id="byok:studio-1"), "te-IN")
    assert getattr(refused.value, "code", "") == voice_measure.MEASURE_NO_VOICE
    catalogue["studio"].clear()
    catalogue["clear"].clear()
    with pytest.raises(Exception) as none:
        await pick(MeasureRequest(), "te-IN")
    assert getattr(none.value, "code", "") == voice_measure.MEASURE_NO_VOICE
