"""The few sentences the loop says on its own account."""

from __future__ import annotations

from calevate_shared import voice_lines
from calevate_shared.voice_lines import LineKey, stand_in_voice
from calevate_shared.voice_session import VoiceSession


def line_for(key: LineKey, session: VoiceSession, speaking: str = "") -> str:
    """The line our API sent with the call, in the language the agent is speaking now (its first
    until it has spoken). The one in this image where none was sent: an API older than this loop
    sends none."""
    language = speaking or session.speaking.language
    return session.own_lines.get(language, {}).get(key) or voice_lines.said(key, language).text


__all__ = ["LineKey", "line_for", "stand_in_voice"]
