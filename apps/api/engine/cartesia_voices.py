"""Cartesia's voice library and one spoken line, on our own key (D-1097).

The Studio rung speaks here on Bolna and on our own call loop. A call's speech goes from the
engine to Cartesia directly; this module is what our screens need around it: which voices
there are, and what one sounds like before it is chosen.

VERIFIED-VENDOR-DOCS, `own-loop-findings/2026-12-02/cartesia/` (`voices-list.md`,
`tts-bytes.md`, `tts-models-latest.md`). A listing's `preview_file_url` needs our key on the
request, so it is never handed to a browser or stored: a preview is spoken with `speak`.
"""

from __future__ import annotations

from typing import Any, Final

import httpx
from whyb_shared.engine import ByokVoiceTuning
from whyb_shared.languages import offered_language_tags
from whyb_shared.voice_session import SpeakingConfig

from apps.api.core.settings import get_settings
from apps.api.engine.capabilities import NO_CREDENTIALS_REASON, engine_not_configured
from apps.api.engine.catalogue import HostedVoice, HostedVoiceListing, PreviewAudio
from apps.api.engine.own_stack import STUDIO_PROVIDER, preview_line, takes_emotion
from apps.api.engine.vendor_http import (
    REQUEST_TIMEOUT_S,
    unreadable_answer,
    vendor_audio_request,
    vendor_request,
)

BASE_URL: Final = "https://api.cartesia.ai"
#: The one version the current pages document; every request must carry it.
API_VERSION: Final = "2026-08-14"
#: `generation_config` speed and volume
#: (`own-loop-findings/2026-12-02/cartesia/tts-websocket.md:448-456`).
_SPEED: Final = (0.6, 1.5)
_VOLUME: Final = (0.5, 2.0)
_PAGE_SIZE: Final = 100
_MAX_PAGES: Final = 20
_GENDERS: Final[dict[str, str]] = {"masculine": "male", "feminine": "female"}
_PREVIEW_FORMAT: Final[dict[str, Any]] = {
    "container": "mp3",
    "sample_rate": 44100,
    "bit_rate": 128000,
}

_client: httpx.AsyncClient | None = None


def set_cartesia_client(client: httpx.AsyncClient | None) -> None:
    """Test seam: a client on a mock transport, or None for the real one."""
    global _client
    _client = client


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(base_url=BASE_URL, timeout=REQUEST_TIMEOUT_S)
    return _client


def _headers() -> dict[str, str]:
    key = (get_settings().cartesia_api_key or "").strip()
    if not key:
        raise engine_not_configured(f"{NO_CREDENTIALS_REASON}:{STUDIO_PROVIDER}")
    return {"Authorization": f"Bearer {key}", "Cartesia-Version": API_VERSION}


def _base(tag: str) -> str:
    return tag.split("-")[0].lower()


def _spoken_tag(row: dict[str, Any], asked: str) -> str:
    """The offered language a voice was recorded in, else the one it was listed under: a
    voice speaks every language and sounds native only in its own accents."""
    offered = {_base(tag): tag for tag in offered_language_tags()}
    for accent in row.get("accents") or ():
        if isinstance(accent, dict) and accent.get("is_native") is True:
            native = offered.get(_base(str(accent.get("locale") or "")))
            if native is not None:
                return native
    return asked


def _voice(row: dict[str, Any], asked: str) -> HostedVoice | None:
    voice_id, name = row.get("id"), row.get("name")
    if not isinstance(voice_id, str) or not voice_id or row.get("status") == "archived":
        return None
    tagline, description = row.get("tagline"), row.get("description")
    words = [w.strip() for w in (tagline, description) if isinstance(w, str) and w.strip()]
    return HostedVoice(
        voice_id=voice_id,
        label=name.strip() if isinstance(name, str) and name.strip() else voice_id,
        source="byok",
        is_custom=row.get("is_owner") is True,
        language=_spoken_tag(row, asked),
        description=". ".join(words) or None,
        gender=_GENDERS.get(str(row.get("gender") or "")),
    )


async def list_studio_voices() -> HostedVoiceListing:
    """Every voice of our Cartesia account with an accent in a language we offer."""
    headers = _headers()
    voices: dict[str, HostedVoice] = {}
    complete = True
    for tag in offered_language_tags():
        after: str | None = None
        for _page in range(_MAX_PAGES):
            payload = await vendor_request(
                _http(),
                "GET",
                "/voices",
                engine=STUDIO_PROVIDER,
                route="/voices",
                headers=headers,
                params={
                    "language": _base(tag),
                    "limit": _PAGE_SIZE,
                    **({"starting_after": after} if after else {}),
                },
            )
            rows = payload.get("data")
            if not isinstance(rows, list):
                raise unreadable_answer("the voice list carried no voices")
            for row in rows:
                voice = _voice(row, tag) if isinstance(row, dict) else None
                if voice is not None:
                    voices.setdefault(voice.voice_id, voice)
            cursor = payload.get("next_page")
            if payload.get("has_more") is not True:
                break
            if not isinstance(cursor, str) or not cursor or cursor == after:
                complete = False
                break
            after = cursor
        else:
            complete = False
    return HostedVoiceListing(
        voices=list(voices.values()), provider=STUDIO_PROVIDER, complete=complete
    )


def generation_config(tuning: ByokVoiceTuning | None, language: str | None) -> dict[str, Any]:
    """`generation_config` for an agent's tuning; empty leaves Cartesia's own defaults."""
    if tuning is None:
        return {}
    return {
        **({"speed": float(tuning.speed)} if tuning.speed is not None else {}),
        **({"volume": float(tuning.volume)} if tuning.volume is not None else {}),
        **(
            {"emotion": tuning.emotion}
            if tuning.emotion and takes_emotion(language or "en")
            else {}
        ),
    }


async def speak(
    *,
    voice_id: str,
    text: str | None,
    language: str | None,
    tuning: ByokVoiceTuning | None = None,
) -> PreviewAudio:
    """One line in a Studio voice as MP3, charged to our key per character."""
    tuned = generation_config(tuning, language)
    audio, content_type = await vendor_audio_request(
        _http(),
        "POST",
        "/tts/bytes",
        engine=STUDIO_PROVIDER,
        route="/tts/bytes",
        headers=_headers(),
        json={
            "model_id": (tuning.model if tuning is not None else None)
            or get_settings().own_stack_studio_tts_model,
            "transcript": preview_line(text, language),
            "voice": voice_id,
            **({"language": _base(language)} if language else {}),
            "output_format": _PREVIEW_FORMAT,
            **({"generation_config": tuned} if tuned else {}),
            **(
                {"pronunciation_dict_id": tuning.dictionary_id}
                if tuning is not None and tuning.dictionary_id
                else {}
            ),
        },
    )
    return PreviewAudio(data=audio, content_type=content_type)


async def phone_line(said: str, speaking: SpeakingConfig) -> bytes:
    """`said` as phone-line sound, from the settings a call's own socket is given
    (`voice_worker.providers.build_voice`), so the two sound the same. Charged per character."""
    tuned = {
        name: value
        for name, value in (
            ("speed", _within(speaking.speed, _SPEED)),
            ("volume", _within(speaking.volume, _VOLUME)),
            ("emotion", speaking.emotion),
        )
        if value is not None
    }
    audio, _ = await vendor_audio_request(
        _http(),
        "POST",
        "/tts/bytes",
        engine=STUDIO_PROVIDER,
        route="/tts/bytes",
        headers=_headers(),
        json={
            "model_id": speaking.model,
            "transcript": said,
            "voice": {"mode": "id", "id": speaking.voice},
            "language": speaking.language,
            "output_format": {"container": "wav", "encoding": "pcm_mulaw", "sample_rate": 8000},
            **({"generation_config": tuned} if tuned else {}),
            **({"pronunciation_dict_id": speaking.dictionary_id} if speaking.dictionary_id else {}),
            **({"normalization": speaking.read_numbers_as} if speaking.read_numbers_as else {}),
        },
    )
    return audio


def _within(value: float | None, bounds: tuple[float, float]) -> float | None:
    return None if value is None else min(max(value, bounds[0]), bounds[1])


__all__ = [
    "generation_config",
    "list_studio_voices",
    "phone_line",
    "set_cartesia_client",
    "speak",
]
