"""The call before the agent's first word: when each step of it happened, and the opening's sound
when it came ready made.

A caller who has been picked up hears nothing until the first word, so what passes before it is
timed apart from the turns, which begin with something the caller said.
"""

from __future__ import annotations

import base64
import binascii
import time
from dataclasses import dataclass, field
from typing import Final

from loguru import logger
from pipecat.audio import g711
from whyb_shared.voice_session import FirstWord, OpeningSound

from voice_worker.settings import BYTES_PER_SECOND, SAMPLE_RATE

#: When this process began, as near as Python can say: this is imported before any call.
_PROCESS_BEGAN: Final = time.monotonic()
#: The one way of holding sound this loop reads, which is the phone line's own.
_ENCODING: Final = "mulaw"
#: Nobody speaks faster than this, so a shorter sound is one that was cut off.
_FASTEST_CHARS_PER_S: Final = 40.0


@dataclass(slots=True)
class Arrival:
    """The steps from the carrier's stream reaching the loop, on `time.monotonic()`."""

    at: float = field(default_factory=time.monotonic)
    asked: float | None = None
    opened: float | None = None

    def first_word(
        self, *, ready: float | None, sounded: float | None, held: bool, made_ahead: bool
    ) -> FirstWord:
        return FirstWord(
            process_ms=max(0, int((self.at - _PROCESS_BEGAN) * 1000)),
            asked_ms=self._since(self.asked),
            opened_ms=self._since(self.opened),
            ready_ms=self._since(ready),
            first_sound_ms=self._since(sounded),
            held=held,
            made_ahead=made_ahead,
        )

    def _since(self, moment: float | None) -> int | None:
        return None if moment is None else max(0, int((moment - self.at) * 1000))


def made_ahead(opening: OpeningSound | None, text: str, language: str) -> bytes | None:
    """The sound of `opening` at the call's rate, when it is `text` in `language` and whole. None
    when there is none or it is not to be trusted: the opening is then spoken live."""
    if opening is None:
        return None
    if opening.text != text or opening.language != language:
        why = "other_words"
    elif opening.encoding != _ENCODING or opening.sample_rate != SAMPLE_RATE:
        why = "other_format"
    else:
        try:
            sound = g711.ulaw_to_pcm(base64.b64decode(opening.sound, validate=True))
        except (binascii.Error, ValueError):
            sound = b""
        if len(sound) / BYTES_PER_SECOND >= max(0.1, len(text) / _FASTEST_CHARS_PER_S):
            return sound
        why = "too_short"
    logger.bind(why=why).warning("opening_sound_not_used")
    return None


__all__ = ["Arrival", "made_ahead"]
