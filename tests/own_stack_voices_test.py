"""The voices our own keys speak on Bolna and on our own call loop (D-1097)."""

from __future__ import annotations

import base64
import json
from collections.abc import Callable, Iterator
from decimal import Decimal

import httpx
import pytest
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.engine import cartesia_voices, sarvam_voices
from apps.api.engine.own_stack import clear_voice_of, spoken_voice
from whyb_shared.engine import AgentConfig, ByokVoiceTuning


@pytest.fixture(autouse=True)
def keys(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(get_settings(), "sarvam_voice_api_key", "sv-test")
    monkeypatch.setattr(get_settings(), "cartesia_api_key", "sk_car_test")
    yield
    sarvam_voices.set_sarvam_client(None)
    cartesia_voices.set_cartesia_client(None)


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://vendor.test")


async def test_every_clear_voice_id_names_the_model_that_speaks_it() -> None:
    listing = await sarvam_voices.list_clear_voices()
    assert listing.complete and listing.voices
    for voice in listing.voices:
        spoken = clear_voice_of(voice.voice_id)
        assert spoken is not None
        # A v4 voice was recorded for one language; a v3 one speaks every language.
        assert (voice.language is not None) == (spoken.model == "bulbul:v4-flash")


@pytest.mark.parametrize("model", ["bulbul:v4-flash", "bulbul:v3"])
async def test_the_console_chooses_which_clear_voices_are_listed(
    monkeypatch: pytest.MonkeyPatch, model: str
) -> None:
    monkeypatch.setattr(get_settings(), "own_stack_clear_tts_model", model)
    voices = (await sarvam_voices.list_clear_voices()).voices
    spoken = [clear_voice_of(voice.voice_id) for voice in voices]
    assert {s.model for s in spoken if s is not None} == {model}
    # The band the operator's Clear price is attested on.
    assert {voice.band for voice in voices} == {"studio"}


async def test_a_language_the_chosen_model_lacks_is_still_given_a_voice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sarvam_voices, "offered_language_tags", lambda: ("te-IN", "ml-IN"))
    voices = (await sarvam_voices.list_clear_voices()).voices
    assert {voice.language for voice in voices} == {"te-IN", None}


async def test_a_clear_preview_speaks_the_voices_own_model_and_language() -> None:
    sent: list[httpx.Request] = []

    def vendor(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"audios": [base64.b64encode(b"ID3audio").decode()]})

    sarvam_voices.set_sarvam_client(_client(vendor))
    audio = await sarvam_voices.speak(
        voice_id="sarvam-v4-kavitha_te_conversation",
        text="hello",
        language="hi-IN",
        tuning=ByokVoiceTuning(speed=Decimal("1.1")),
    )
    assert (audio.data, audio.content_type) == (b"ID3audio", "audio/mpeg")
    assert sent[0].headers["api-subscription-key"] == "sv-test"
    body = json.loads(sent[0].content)
    assert body["model"] == "bulbul:v4-flash"
    assert body["speaker"] == "kavitha_te_conversation"
    assert body["language_code"] == "te-IN"
    assert body["pace"] == 1.1


async def test_a_clear_preview_with_no_audio_is_refused() -> None:
    sarvam_voices.set_sarvam_client(_client(lambda _r: httpx.Response(200, json={"audios": []})))
    with pytest.raises(ProblemError) as refused:
        await sarvam_voices.speak(voice_id="sarvam-v3-priya", text="hi", language="hi-IN")
    assert refused.value.code == "engine_bad_response"


async def test_studio_voices_are_read_to_the_last_page_and_archived_ones_left_out() -> None:
    def row(voice_id: str, **extra: object) -> dict[str, object]:
        return {"id": voice_id, "name": voice_id.upper(), "status": "active", **extra}

    def vendor(request: httpx.Request) -> httpx.Response:
        assert request.headers["cartesia-version"]
        assert request.headers["authorization"] == "Bearer sk_car_test"
        if request.url.params["language"] != "te":
            return httpx.Response(200, json={"data": [], "has_more": False})
        if "starting_after" not in request.url.params:
            first = row(
                "a",
                gender="feminine",
                accents=[{"accent": "x", "locale": "hi-IN", "is_native": True}],
            )
            return httpx.Response(200, json={"data": [first], "has_more": True, "next_page": "a"})
        rows = [row("b", gender="masculine"), row("c", status="archived")]
        return httpx.Response(200, json={"data": rows, "has_more": False})

    cartesia_voices.set_cartesia_client(_client(vendor))
    listing = await cartesia_voices.list_studio_voices()
    assert listing.complete
    assert [(v.voice_id, v.language, v.gender) for v in listing.voices] == [
        ("a", "hi-IN", "female"),
        ("b", "te-IN", "male"),
    ]


async def test_a_studio_listing_that_stops_moving_says_it_is_short() -> None:
    page = {"data": [{"id": "a", "name": "A", "status": "active"}], "has_more": True}
    cartesia_voices.set_cartesia_client(_client(lambda _r: httpx.Response(200, json=page)))
    assert (await cartesia_voices.list_studio_voices()).complete is False


async def test_a_studio_preview_speaks_the_agents_tuning() -> None:
    sent: list[dict[str, object]] = []

    def vendor(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, content=b"mp3", headers={"content-type": "audio/mpeg"})

    cartesia_voices.set_cartesia_client(_client(vendor))
    await cartesia_voices.speak(
        voice_id="v-1",
        text=None,
        language="te-IN",
        tuning=ByokVoiceTuning(speed=Decimal("0.9"), emotion="calm", dictionary_id="pd-1"),
    )
    assert sent[0]["voice"] == "v-1"
    assert sent[0]["language"] == "te"
    assert sent[0]["transcript"]
    # An emotion is followed in English alone.
    assert sent[0]["generation_config"] == {"speed": 0.9}
    assert sent[0]["pronunciation_dict_id"] == "pd-1"


def test_another_engines_voice_is_refused_by_name() -> None:
    cfg = AgentConfig(
        tenant_id="t",
        agent_id="a",
        name="Desk",
        direction="inbound",
        system_prompt="Answer.",
        opening_line="",
        engine_voice_id="some-other-platform-voice",
    )
    with pytest.raises(ProblemError) as refused:
        spoken_voice(cfg)
    assert refused.value.code == "engine_voice_not_in_catalogue"
