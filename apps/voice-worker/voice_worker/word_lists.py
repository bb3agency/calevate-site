"""The founder's word lists as they stand on the console, for a process that has no database.

The image holds the two files they ship in. What was edited since comes with every call, so a word
added or retired on Ops > How agents speak is used from the next one. The lists are
the platform's and not a client's, so they are installed for the whole process.
"""

from __future__ import annotations

from typing import Any

from whyb_shared import call_words
from whyb_shared.spoken_style import install_swaps
from whyb_shared.turn_checks import turn_problems
from whyb_shared.voice_session import VoiceSession

_held: dict[str, Any] = {}


def use_lists_of(session: VoiceSession) -> None:
    """Nothing to do for a call whose lists are the last one's, which is nearly every call."""
    global _held
    if session.speech_swaps is not None:
        install_swaps(session.speech_swaps)
    edited = session.edited_words
    if edited is None or edited == _held:
        return
    call_words.install(edited)
    _held = edited
    # Each pattern is built again at its first use: here rather than in front of a sentence.
    turn_problems("Sure, that is noted.", caller_said="Okay.", language=session.speaking.language)


__all__ = ["use_lists_of"]
