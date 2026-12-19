"""An agent's opening made as sound before anybody rings (D-1145): when it is made, what a call is
given, and that every doubt ends in the opening being spoken live."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import httpx
import pytest
from apps.api.core.queue import WORKER_MAX_TRIES
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import cartesia_voices, opening_sound, sarvam_voices, voice_sessions
from apps.api.engine import voice_records as records
from apps.api.engine.own_stack import STUDIO_PROVIDER
from apps.api.engine.pipecat import PipecatEngine
from apps.api.worker import voice_service
from apps.workers.opening_sound import make_opening_sound
from arq import Retry
from sqlalchemy import text
from tests.own_call_loop_test import Place, carrier, config, loop, make_place, place, rings
from whyb_shared.engine import ByokVoiceTuning
from whyb_shared.voice_session import SpeakingConfig

__all__ = ["carrier", "loop", "place"]

#: Long enough for the fixture's opening at any pace anybody speaks.
SOUND = bytes(range(1, 201)) * 120


def wav(sound: bytes) -> bytes:
    """A mu-law WAV whose length nobody knew when it began, as a streamed one is."""
    form = b"fmt " + (18).to_bytes(4, "little") + bytes(18)
    return b"RIFF" + b"\xff" * 4 + b"WAVE" + form + b"data" + b"\xff" * 4 + sound


class Voices:
    """Both providers' plain HTTP speech."""

    def __init__(self) -> None:
        self.asked: list[dict[str, Any]] = []
        self.sound = SOUND
        self.status = 200

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(json.loads(request.content))
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "no"})
        if request.url.path == "/tts/bytes":
            return httpx.Response(200, content=self.sound, headers={"content-type": "audio/wav"})
        return httpx.Response(200, json={"audios": [base64.b64encode(self.sound).decode()]})


@pytest.fixture
def voices(monkeypatch: pytest.MonkeyPatch) -> Iterator[Voices]:
    made = Voices()
    through = httpx.MockTransport(made.answer)
    monkeypatch.setattr(get_settings(), "cartesia_api_key", "studio-key")
    sarvam_voices.set_sarvam_client(httpx.AsyncClient(transport=through, base_url="http://sarvam"))
    cartesia_voices.set_cartesia_client(
        httpx.AsyncClient(transport=through, base_url="http://cartesia")
    )
    yield made
    sarvam_voices.set_sarvam_client(None)
    cartesia_voices.set_cartesia_client(None)


async def promised(ref: str) -> int:
    async with untenanted_session() as session:
        found = await session.scalar(
            text(
                "SELECT count(*) FROM outbox_messages WHERE job = 'make_opening_sound' "
                "AND payload ->> 'ref' = :ref"
            ),
            {"ref": ref},
        )
    return int(found or 0)


async def kept(place: Place) -> tuple[bytes | None, str | None]:
    async with tenant_session(place.tenant) as session:
        row = (
            await session.execute(
                text(
                    "SELECT opening_sound, opening_sound_key FROM pipecat_agents "
                    "WHERE engine_agent_ref = :ref"
                ),
                {"ref": place.ref},
            )
        ).one()
    return (bytes(row[0]) if row[0] is not None else None), row[1]


async def test_a_call_opens_on_the_sound_made_when_the_agent_was_saved(
    place: Place, loop: httpx.AsyncClient, voices: Voices
) -> None:
    assert await promised(place.ref) == 1
    assert await make_opening_sound({}, {"ref": place.ref}) == "made"
    session = await rings(loop, place.e164)
    sound = session["opening"]
    assert sound["text"] == session["first_words"].strip()
    assert (sound["encoding"], sound["sample_rate"]) == ("mulaw", 8000)
    assert sound["language"] == session["speaking"]["language"]
    assert base64.b64decode(sound["sound"]) == SOUND
    asked = voices.asked[0]
    assert asked["text"] == session["first_words"].strip(), "word for word, the notices included"
    assert (asked["speaker"], asked["model"]) == (
        session["speaking"]["voice"],
        session["speaking"]["model"],
    )
    assert (asked["output_audio_codec"], asked["speech_sample_rate"]) == ("mulaw", 8000)


async def test_what_a_call_does_to_the_words_is_done_to_the_sound_too(
    place: Place, loop: httpx.AsyncClient, voices: Voices, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step that makes the opening fit to say is the session's own and not a copy here."""
    plain = voice_sessions.fill_spoken_line
    monkeypatch.setattr(
        voice_sessions, "fill_spoken_line", lambda line, values: f"{plain(line, values)} Ten."
    )
    assert await make_opening_sound({}, {"ref": place.ref}) == "made"
    session = await rings(loop, place.e164)
    assert session["first_words"].endswith(" Ten.")
    assert voices.asked[0]["text"] == session["opening"]["text"] == session["first_words"]


async def test_it_is_made_once_and_again_only_when_the_words_or_the_voice_change(
    place: Place, loop: httpx.AsyncClient, voices: Voices
) -> None:
    engine = PipecatEngine()
    await make_opening_sound({}, {"ref": place.ref})
    await engine.update_agent(place.ref, config(place.tenant, place.agent, name="Renamed"))
    assert await promised(place.ref) == 1, "nothing a caller hears at the start has changed"
    assert await make_opening_sound({}, {"ref": place.ref}) == "kept"
    assert len(voices.asked) == 1

    for number, change in enumerate(
        (
            {"opening_line": "Welcome. This is an AI assistant and the call is recorded."},
            {"engine_speaking_speed": Decimal("1.2")},
            {"engine_voice_id": "sarvam-v3-priya"},
        ),
        start=2,
    ):
        await engine.update_agent(place.ref, config(place.tenant, place.agent, **change))
        assert await promised(place.ref) == number, change
        assert (await rings(loop, place.e164))["opening"] is None, "the old one is never played"
        assert await make_opening_sound({}, {"ref": place.ref}) == "made"
        assert (await rings(loop, place.e164))["opening"] is not None
    assert len(voices.asked) == 4


async def test_an_opening_with_a_name_in_it_is_spoken_live(
    place: Place, loop: httpx.AsyncClient, voices: Voices
) -> None:
    await make_opening_sound({}, {"ref": place.ref})
    named = config(
        place.tenant, place.agent, opening_line="Hello {{lead_name}}, I am an AI, on a recording."
    )
    await PipecatEngine().update_agent(place.ref, named)
    assert await make_opening_sound({}, {"ref": place.ref}) == "spoken_live"
    assert await kept(place) == (None, None), "the old sound goes"
    assert (await rings(loop, place.e164))["opening"] is None
    assert len(voices.asked) == 1


async def test_switched_off_nothing_is_made_or_given(
    place: Place, loop: httpx.AsyncClient, voices: Voices, monkeypatch: pytest.MonkeyPatch
) -> None:
    await make_opening_sound({}, {"ref": place.ref})
    monkeypatch.setattr(get_settings(), "own_loop_opening_ahead", False)
    assert (await rings(loop, place.e164))["opening"] is None
    assert await make_opening_sound({}, {"ref": place.ref}) == "spoken_live"


async def test_a_call_that_found_none_asks_for_it(
    place: Place, loop: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple[Any, ...]] = []

    async def enqueue(job: str, *args: Any, job_id: str | None = None) -> None:
        asked.append((job, *args, job_id))

    monkeypatch.setattr(voice_service, "enqueue", enqueue)
    assert (await rings(loop, place.e164))["opening"] is None
    [(job, payload, job_id)] = asked
    assert (job, payload) == ("make_opening_sound", {"ref": place.ref})
    assert job_id is not None and job_id.startswith("make_opening_sound:")

    async def broken(job: str, *args: Any, job_id: str | None = None) -> None:
        raise ConnectionError("no queue")

    monkeypatch.setattr(voice_service, "enqueue", broken)
    assert (await rings(loop, place.e164))["first_words"], "the call is opened all the same"


async def test_a_stopped_agent_says_its_own_words(
    place: Place, loop: httpx.AsyncClient, voices: Voices
) -> None:
    await make_opening_sound({}, {"ref": place.ref})
    await PipecatEngine().override_call_script(
        place.ref, opening_line="We are closed for now.", system_prompt="Say goodbye."
    )
    session = await rings(loop, place.e164)
    assert session["first_words"] == "We are closed for now."
    assert session["opening"] is None


async def test_a_studio_voice_is_asked_as_a_calls_socket_would_ask_it(
    carrier: Any, loop: httpx.AsyncClient, voices: Voices
) -> None:
    studio = await make_place(
        engine_voice_id=None,
        engine_byok_voice_id="studio-voice",
        language_primary="te-IN",
        engine_byok_voice_tuning=ByokVoiceTuning(
            speed=Decimal("1.1"), volume=Decimal("1.2"), dictionary_id="pdict_1"
        ),
    )
    voices.sound = wav(SOUND)
    assert await make_opening_sound({}, {"ref": studio.ref}) == "made"
    asked = voices.asked[0]
    want = opening_sound.wanted(await records.read_agent(studio.ref))
    assert want is not None
    speaks = want.speaking
    assert speaks.provider == STUDIO_PROVIDER == "cartesia"
    assert asked["voice"] == {"mode": "id", "id": "studio-voice"}
    assert asked["model_id"] == speaks.model
    assert asked["language"] == "te-IN"
    assert asked["generation_config"] == {"speed": 1.1, "volume": 1.2}
    assert asked["pronunciation_dict_id"] == "pdict_1"
    assert asked.get("normalization") == speaks.read_numbers_as
    assert (await kept(studio))[0] == SOUND, "the file's header is not sound"


@pytest.mark.parametrize(
    "sound",
    [b"\x01" * 400, b"\x01" * (opening_sound.MAX_BYTES + 1), b""],
    ids=["cut-short", "too-long", "empty"],
)
async def test_a_sound_that_cannot_be_the_opening_is_not_kept(
    place: Place, voices: Voices, sound: bytes
) -> None:
    voices.sound = sound
    with pytest.raises(Retry):
        await make_opening_sound({}, {"ref": place.ref})
    assert await make_opening_sound({"job_try": WORKER_MAX_TRIES}, {"ref": place.ref}) == "failed"
    assert await kept(place) == (None, None)


async def test_a_refused_voice_and_a_deleted_agent_are_not_tried_again(
    place: Place, voices: Voices
) -> None:
    voices.status = 400
    assert await make_opening_sound({}, {"ref": place.ref}) == "refused"
    await records.forget_agent(place.ref)
    assert await make_opening_sound({}, {"ref": place.ref}) == "refused"
    assert await opening_sound.make("bolna:x") == "not_ours"


async def test_another_client_sees_no_sound_and_deleting_the_agent_takes_it(
    place: Place, voices: Voices
) -> None:
    await make_opening_sound({}, {"ref": place.ref})
    agent = await records.read_agent(place.ref)
    want = opening_sound.wanted(agent)
    assert want is not None
    other = await make_place()
    async with tenant_session(other.tenant) as session:
        sound = await opening_sound.for_call(
            session, place.ref, said=want.text, speaking=want.speaking
        )
        assert sound is None
    await records.forget_agent(place.ref)
    async with tenant_session(place.tenant) as session:
        assert await opening_sound.kept_key(session, place.ref) is None


def test_every_part_of_the_voice_names_the_sound() -> None:
    speaking = SpeakingConfig(provider="cartesia", model="m", voice="v", language="te-IN")
    names = {opening_sound.key_of("Hello.", speaking), opening_sound.key_of("Hello", speaking)}
    for change in (
        {"model": "n"},
        {"voice": "w"},
        {"language": "hi-IN"},
        {"speed": 1.1},
        {"volume": 1.1},
        {"emotion": "calm"},
        {"dictionary_id": "d"},
        {"read_numbers_as": "en-IN"},
    ):
        names.add(opening_sound.key_of("Hello.", speaking.model_copy(update=change)))
    assert len(names) == 10


def test_a_header_is_taken_off_and_a_broken_one_leaves_nothing() -> None:
    assert opening_sound.without_header(SOUND) == SOUND
    assert opening_sound.without_header(wav(SOUND)) == SOUND
    odd = b"RIFF" + bytes(4) + b"WAVE" + b"LIST" + (3).to_bytes(4, "little") + b"abc\0"
    assert opening_sound.without_header(odd + b"data" + (2).to_bytes(4, "little") + b"hi") == b"hi"
    assert opening_sound.without_header(odd) == b""
