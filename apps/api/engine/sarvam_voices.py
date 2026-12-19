"""Sarvam's Bulbul voices and one spoken line, on our own key (D-1097).

The Clear rung speaks here on Bolna and on our own call loop. Sarvam has no listing API: its
Voices page is the catalogue, held in `sarvam_voices.json` beside this module, which says
where each fact came from. Adding a voice is an edit to that file.

VERIFIED-VENDOR-DOCS, `own-loop-findings/2026-12-02/sarvam/text-to-speech_*.md`. A voice
belongs to one Bulbul generation and the other refuses it, so our id names the generation
(`own_stack.clear_voice_id`) and the model is read from the id, never sent beside it.
"""

from __future__ import annotations

import base64
import binascii
import json
from decimal import Decimal
from functools import cache
from importlib import resources
from typing import Any, Final

import httpx
from whyb_shared.engine import ByokVoiceTuning
from whyb_shared.languages import offered_language_tags
from whyb_shared.voice_session import SpeakingConfig

from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.engine.capabilities import NO_CREDENTIALS_REASON, engine_not_configured
from apps.api.engine.catalogue import HostedVoice, HostedVoiceListing, PreviewAudio
from apps.api.engine.own_stack import (
    CLEAR_EVERY_LANGUAGE_MODEL,
    CLEAR_PROVIDER,
    clear_voice_id,
    clear_voice_of,
    preview_line,
)
from apps.api.engine.vendor_http import REQUEST_TIMEOUT_S, unreadable_answer, vendor_request

BASE_URL: Final = "https://api.sarvam.ai"
#: `pace` on both models (`text-to-speech_rest-api.md`).
PACE_MIN: Final = Decimal("0.5")
PACE_MAX: Final = Decimal("2.0")
#: `loudness` (the same page).
_LOUDNESS: Final = (0.1, 2.5)

_client: httpx.AsyncClient | None = None


def set_sarvam_client(client: httpx.AsyncClient | None) -> None:
    """Test seam: a client on a mock transport, or None for the real one."""
    global _client
    _client = client


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(base_url=BASE_URL, timeout=REQUEST_TIMEOUT_S)
    return _client


def wire_language(tag: str) -> str:
    """Sarvam spells Odia `od-IN` where the standard tag is `or-IN`."""
    return "od-IN" if tag.lower().startswith("or") else tag


@cache
def catalogue() -> dict[str, HostedVoice]:
    """Every voice Sarvam publishes, by our id."""
    raw: dict[str, Any] = json.loads(
        resources.files(__package__).joinpath("sarvam_voices.json").read_text(encoding="utf-8")
    )
    found: dict[str, HostedVoice] = {}
    for model, rows in raw.items():
        if not isinstance(rows, list):
            continue
        for row in rows:
            ours = clear_voice_id(model, row["speaker"])
            if ours is None:
                continue
            style = row.get("style")
            found[ours] = HostedVoice(
                voice_id=ours,
                label=f"{row['name']} ({style})" if style else row["name"],
                source="engine",
                # A v4 voice was recorded for one language; a v3 one speaks them all.
                language=row.get("language"),
                description=style,
                gender=row.get("gender"),
                band="studio",
            )
    return found


async def list_clear_voices() -> HostedVoiceListing:
    """The voices of the Clear model the console names that speak a language we offer, and the
    every-language ones where it leaves an offered language without a voice. Async because
    every listing of voices is, so a Sarvam listing API needs no change in its callers."""
    offered = set(offered_language_tags())
    wanted = get_settings().own_stack_clear_tts_model
    chosen = [v for v in _of_model(wanted) if v.language is None or v.language in offered]
    spoken = {v.language for v in chosen}
    if wanted != CLEAR_EVERY_LANGUAGE_MODEL and not offered <= spoken:
        chosen += _of_model(CLEAR_EVERY_LANGUAGE_MODEL)
    return HostedVoiceListing(voices=chosen, complete=True)


def every_language_voice() -> str:
    """A Clear voice for a call that belongs to no client: the first that speaks any language."""
    return _of_model(CLEAR_EVERY_LANGUAGE_MODEL)[0].voice_id


def _of_model(model: str) -> list[HostedVoice]:
    return [
        voice
        for voice_id, voice in catalogue().items()
        if (spoken := clear_voice_of(voice_id)) is not None and spoken.model == model
    ]


async def speak(
    *,
    voice_id: str,
    text: str | None,
    language: str | None,
    tuning: ByokVoiceTuning | None = None,
) -> PreviewAudio:
    """One line in a Clear voice as MP3, charged to our key per character. `voice_id` is our
    id; only the speed of `tuning` exists here."""
    key = (get_settings().sarvam_voice_api_key or "").strip()
    if not key:
        raise engine_not_configured(f"{NO_CREDENTIALS_REASON}:{CLEAR_PROVIDER}")
    voice = clear_voice_of(voice_id)
    if voice is None:
        raise ProblemError(
            kind="not_found",
            code="engine_voice_not_in_catalogue",
            title="This voice is not offered",
            detail="No voice of this id can be played.",
        )
    held = catalogue().get(voice_id)
    tag = (held.language if held is not None else None) or language or "en-IN"
    body: dict[str, Any] = {
        "text": preview_line(text, tag),
        "language_code": wire_language(tag),
        "model": voice.model,
        "speaker": voice.voice_id,
        "output_audio_codec": "mp3",
        "speech_sample_rate": 24000,
    }
    if tuning is not None and tuning.speed is not None:
        body["pace"] = float(min(max(tuning.speed, PACE_MIN), PACE_MAX))
    payload = await vendor_request(
        _http(),
        "POST",
        "/text-to-speech",
        engine=CLEAR_PROVIDER,
        route="/text-to-speech",
        headers={"api-subscription-key": key},
        json=body,
    )
    return PreviewAudio(data=_audio_of(payload), content_type="audio/mpeg")


async def phone_line(said: str, speaking: SpeakingConfig) -> bytes:
    """`said` as phone-line sound, from the settings a call's own socket is given
    (`voice_worker.providers.sarvam_config`), so the two sound the same. Charged per character."""
    key = (get_settings().sarvam_voice_api_key or "").strip()
    if not key:
        raise engine_not_configured(f"{NO_CREDENTIALS_REASON}:{CLEAR_PROVIDER}")
    pace = speaking.speed or 1.0
    body: dict[str, Any] = {
        "text": said,
        "language_code": wire_language(speaking.language),
        "model": speaking.model,
        "speaker": speaking.voice,
        "pace": min(max(pace, float(PACE_MIN)), float(PACE_MAX)),
        "enable_preprocessing": True,
        "output_audio_codec": "mulaw",
        "speech_sample_rate": 8000,
    }
    if speaking.volume is not None:
        body["loudness"] = min(max(speaking.volume, _LOUDNESS[0]), _LOUDNESS[1])
    if speaking.dictionary_id:
        body["dict_id"] = speaking.dictionary_id
    payload = await vendor_request(
        _http(),
        "POST",
        "/text-to-speech",
        engine=CLEAR_PROVIDER,
        route="/text-to-speech",
        headers={"api-subscription-key": key},
        json=body,
    )
    return _audio_of(payload)


def _audio_of(payload: dict[str, Any]) -> bytes:
    audios = payload.get("audios")
    try:
        data = base64.b64decode(audios[0], validate=True) if isinstance(audios, list) else b""
    except (binascii.Error, IndexError, TypeError, ValueError):
        data = b""
    if not data:
        raise unreadable_answer("the voice provider returned no audio")
    return data


__all__ = [
    "PACE_MAX",
    "PACE_MIN",
    "catalogue",
    "list_clear_voices",
    "phone_line",
    "set_sarvam_client",
    "speak",
    "wire_language",
]
