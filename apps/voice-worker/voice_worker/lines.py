"""The few sentences the loop says on its own account."""

from __future__ import annotations

from calevate_shared import voice_lines
from calevate_shared.voice_lines import LineKey, stand_in_voice
from calevate_shared.voice_session import VoiceSession


def line_for(key: LineKey, session: VoiceSession) -> str:
    """The line our API sent with the call; the one in this image where it sent none, which an
    API older than this loop does not."""
    return session.own_lines.get(key) or voice_lines.said(key, session.speaking.language).text


__all__ = ["LineKey", "line_for", "stand_in_voice"]
