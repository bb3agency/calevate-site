"""Gnani's Timbre voices and one spoken line, on our own key: Clear voices beside Sarvam's.

Only our own call loop speaks them (`hosted_voices.speaks_here`). Gnani documents no listing
API, so its Voices page is the catalogue, held in `gnani_voices.json` beside this module; what
its speech takes is `whyb_shared.gnani_speech`, which the loop reads too.

A CALL NEVER DEPENDS ON THIS PROVIDER. Every session on one of these voices carries a Sarvam
voice of the same gender (`stand_in_for`), which speaks from the first word when Gnani cannot be
used and takes over when it fails (`voice_worker/gnani.py`).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from importlib import resources
from typing import Any, Final
from uuid import UUID

import httpx
from whyb_shared import gnani_speech, voice_lines
from whyb_shared.engine import ByokVoiceTuning

from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings, tenant_id_list
from apps.api.engine.capabilities import NO_CREDENTIALS_REASON, engine_not_configured
from apps.api.engine.catalogue import HostedVoice, PreviewAudio
from apps.api.engine.own_stack import (
    GNANI_PROVIDER,
    clear_voice_id,
    gnani_voice_id,
    gnani_voice_of,
    preview_line,
)
from apps.api.engine.vendor_http import REQUEST_TIMEOUT_S, vendor_audio_request

BASE_URL: Final = "https://api.vachana.ai"
SPEECH_PATH: Final = "/api/v1/tts/inference"
_PREVIEW_AUDIO: Final[dict[str, Any]] = {"sample_rate": 24000, "container": "mp3"}

_client: httpx.AsyncClient | None = None


def set_gnani_client(client: httpx.AsyncClient | None) -> None:
    """Test seam: a client on a mock transport, or None for the real one."""
    global _client
    _client = client


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(base_url=BASE_URL, timeout=REQUEST_TIMEOUT_S)
    return _client


@cache
def catalogue() -> dict[str, HostedVoice]:
    """Every voice Gnani publishes, by our id."""
    raw: dict[str, Any] = json.loads(
        resources.files(__package__).joinpath("gnani_voices.json").read_text(encoding="utf-8")
    )
    return {
        ours: HostedVoice(
            voice_id=ours,
            label=row["voice"],
            source="engine",
            # A v2.5 voice is recommended for one language; a v3.0 one speaks them all alike.
            language=row.get("language"),
            description=f"{row['style']}. {row['best_for']}",
            gender=row["gender"],
            band="studio",
        )
        for model in gnani_speech.MODELS.values()
        for row in raw[model]
        if (ours := gnani_voice_id(model, row["voice"])) is not None
    }


@dataclass(frozen=True, slots=True)
class StandIn:
    """The Sarvam voice that speaks for a Gnani one."""

    model: str
    speaker: str


def stand_in_for(voice_id: str | None) -> StandIn:
    """Of the same gender, so a call that changes voice does not change who is speaking, and the
    agent's AI sentence, which is worded for its voice's gender, stays right."""
    held = catalogue().get(voice_id or "")
    return StandIn(*voice_lines.stand_in_voice(held.gender if held is not None else None))


def gnani_test_accounts() -> frozenset[UUID]:
    """The accounts an operator lets use Gnani's voices before they are on for every client."""
    return tenant_id_list(
        get_settings().gnani_test_tenant_ids, unreadable="gnani_test_tenant_unparseable"
    )


def gnani_ready(tenant_id: UUID | None) -> bool:
    """May this account choose, hear and speak with Gnani's voices? THE one question: our key is
    saved, and an operator switched them on for every client or for this account. None asks for
    clients at large."""
    settings = get_settings()
    return bool((settings.gnani_api_key or "").strip()) and (
        settings.gnani_voices_enabled or tenant_id in gnani_test_accounts()
    )


def heard_voice_id(voice_id: str, tenant_id: UUID | None) -> str:
    """The voice this account's callers hear for `voice_id`, by our id: its Sarvam stand-in while
    the account may not use Gnani."""
    if voice_id not in catalogue() or gnani_ready(tenant_id):
        return voice_id
    stand_in = stand_in_for(voice_id)
    return clear_voice_id(stand_in.model, stand_in.speaker) or voice_id


async def speak(
    *,
    voice_id: str,
    text: str | None,
    language: str | None,
    tuning: ByokVoiceTuning | None = None,
) -> PreviewAudio:
    """One line in a Gnani voice as MP3, charged to our key per character. `voice_id` is our id;
    only the speed of `tuning` exists here."""
    key = (get_settings().gnani_api_key or "").strip()
    if not key:
        raise engine_not_configured(f"{NO_CREDENTIALS_REASON}:{GNANI_PROVIDER}")
    voice = gnani_voice_of(voice_id)
    held = catalogue().get(voice_id)
    if voice is None or held is None:
        raise ProblemError(
            kind="not_found",
            code="engine_voice_not_in_catalogue",
            title="This voice is not offered",
            detail="No voice of this id can be played.",
        )
    tag = held.language or language or "en-IN"
    speed = tuning.speed if tuning is not None else None
    audio, content_type = await vendor_audio_request(
        _http(),
        "POST",
        SPEECH_PATH,
        engine=GNANI_PROVIDER,
        route=SPEECH_PATH,
        headers={"X-API-Key-ID": key},
        json=gnani_speech.request(
            gnani_speech.readable(preview_line(text, tag)),
            voice=voice.voice_id,
            model=voice.model,
            language=tag,
            speed=float(speed) if speed is not None else None,
            audio=_PREVIEW_AUDIO,
        ),
    )
    return PreviewAudio(data=audio, content_type=content_type)


__all__ = [
    "BASE_URL",
    "SPEECH_PATH",
    "StandIn",
    "catalogue",
    "gnani_ready",
    "gnani_test_accounts",
    "heard_voice_id",
    "set_gnani_client",
    "speak",
    "stand_in_for",
]
