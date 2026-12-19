"""What Gnani's Text-to-Speech takes, for the call loop and the API alike.

VENDOR-PUBLISHED, docs.gnani.ai, read 19 Dec 2026: `api/TTS/tts-websocket`, `tts-inference`
(the body is the same on the WebSocket and over HTTP), `limits` and `tts-input-formating`. No
call has been made to it yet, so nothing here is measured.
"""

from __future__ import annotations

import re
from functools import cache
from typing import Any, Final

from whyb_shared import call_words

PROVIDER: Final = "gnani"
#: A voice belongs to one model and the other refuses it, so our voice ids name the model.
MODELS: Final[dict[str, str]] = {"v3": "timbre-v3.0", "v25": "timbre-v2.5"}
LANGUAGES: Final = frozenset(
    {"te-IN", "hi-IN", "en-IN", "ta-IN", "kn-IN", "ml-IN", "mr-IN", "pa-IN", "bn-IN", "gu-IN"}
)
#: "Text that is too long" is answered 500, so a longer text is sent in parts.
TEXT_MAX: Final = 2048
#: v3.0 documents three speeds and v2.5 a range; a value outside is an error and no speech.
_STEPS: Final = {"timbre-v3.0": (0.8, 1.0, 1.2)}
_RANGE: Final = {"timbre-v2.5": (0.85, 1.15)}
#: Read as an audio tag on v3.0, and charged as text on both.
_TAG_MARKS: Final = str.maketrans("<>", "  ")


def speed_for(model: str, speed: float | None) -> float:
    """Our dial in what `model` takes: the nearest speed it has."""
    if speed is None:
        return 1.0
    if steps := _STEPS.get(model):
        return min(steps, key=lambda step: abs(step - speed))
    low, high = _RANGE.get(model, (1.0, 1.0))
    return min(max(speed, low), high)


@cache
def _ungrouped_amount(price_words: str) -> re.Pattern[str]:
    return re.compile(
        rf"(?<![\w.,₹$])(\d{{4,6}})(?=\s*(?:/-|(?:{price_words})))(?![.,]\d)", re.IGNORECASE
    )


def _grouped(digits: str) -> str:
    """Indian grouping: 2,50,000."""
    head, tail = digits[:-3], digits[-3:]
    while len(head) > 2:
        head, tail = head[:-2], f"{head[-2:]},{tail}"
    return f"{head},{tail}"


def readable(text: str) -> str:
    """`text` as Gnani reads it rightly. It takes a bare figure of exactly four or six digits for
    a code and says it digit by digit, so "1500 rupees" is sent as "1,500 rupees"."""
    amounts = _ungrouped_amount(call_words.say("turn_checks._PRICE_WORD"))
    return amounts.sub(lambda found: _grouped(found[1]), text.translate(_TAG_MARKS)).strip()


def parts(text: str) -> list[str]:
    """`text` cut where a sentence or a word ends, each part short enough to send."""
    cut: list[str] = []
    left = text
    while len(left) > TEXT_MAX:
        head = left[:TEXT_MAX]
        at = max(head.rfind(mark) for mark in (". ", "? ", "! ", "। "))
        at = at + 1 if at > 0 else head.rfind(" ")
        at = at if at > 0 else TEXT_MAX
        cut.append(left[:at].strip())
        left = left[at:].strip()
    return [*cut, left] if left else cut


def request(
    text: str,
    *,
    voice: str,
    model: str,
    language: str,
    speed: float | None,
    audio: dict[str, Any],
) -> dict[str, Any]:
    """One synthesis. A language it does not name is left to it to tell from the letters."""
    return {
        "text": text,
        "voice": voice,
        "model": model,
        "language": language if language in LANGUAGES else "auto",
        "speed": speed_for(model, speed),
        "audio_config": audio,
    }


def phone_audio(sample_rate: int) -> dict[str, Any]:
    """Headerless 16-bit samples, which a call plays as they arrive."""
    return {
        "sample_rate": sample_rate,
        "num_channels": 1,
        "sample_width": 2,
        "encoding": "linear_pcm",
        "container": "raw",
    }


__all__ = [
    "LANGUAGES",
    "MODELS",
    "PROVIDER",
    "TEXT_MAX",
    "parts",
    "phone_audio",
    "readable",
    "request",
    "speed_for",
]
