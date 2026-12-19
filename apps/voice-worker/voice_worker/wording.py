"""The speaking rules of one call (`whyb_shared.said_aloud`)."""

from __future__ import annotations

from whyb_shared.said_aloud import Wording
from whyb_shared.voice_session import VoiceSession


def wording_of(session: VoiceSession) -> Wording:
    speaking = session.speaking
    return Wording(speaking.language, speaking.other_languages, session.said_names)


__all__ = ["wording_of"]
