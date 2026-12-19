"""What is sent to the voice, made fit to be said.

`reply` is for the model's sentences and follows every speaking rule the writers are held to
(`whyb_shared.spoken_guard`). `line` is for the few the business or the platform wrote: only their
figures and names are said properly, and no word of theirs is changed. The opening goes through
neither, because it holds the notices: our API has made it ready (`voice_sessions.build_session`).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Sequence
from typing import Final

from whyb_shared.spoken_guard import honorific_once, said_as_read, spoken_swapped
from whyb_shared.spoken_names import Names, SaidName
from whyb_shared.spoken_numbers import spoken_figures
from whyb_shared.voice_session import VoiceSession

from voice_worker.letters import language_of

_SPACES: Final = re.compile(r"[^\S\n]{2,}")
#: Emoji variation selectors, which are marks (Mn) like an Indian vowel sign is.
_SELECTORS: Final = {0xFE0E: None, 0xFE0F: None}


class Wording:
    def __init__(
        self, language: str, others: Sequence[str] = (), names: Sequence[SaidName] = ()
    ) -> None:
        self._language, self._others = language, others
        self._names = Names(names)

    def reply(self, text: str, *, on_swap: Callable[[], None] = lambda: None) -> str:
        """`text` as the voice should have it; empty when nothing in it is speech. `on_swap` is
        told when a textbook word was in it."""
        language = language_of(text, self._language, self._others)
        out = self._names.hold(honorific_once(said_as_read(text)))
        out = spoken_figures(out, language)
        # Pictures and leftover marks: the voice names them or stumbles on them.
        out = "".join(
            " " if unicodedata.category(ch) == "So" or ch in "*#`~|<>_\\" else ch
            for ch in out.translate(_SELECTORS)
        )
        everyday = spoken_swapped(out, language)
        if everyday != out:
            on_swap()
        out = self._names.put_back(_SPACES.sub(" ", everyday).strip())
        return out if any(ch.isalnum() for ch in out) else ""

    def line(self, text: str) -> str:
        language = language_of(text, self._language, self._others)
        return self._names.put_back(spoken_figures(self._names.hold(text), language))


def wording_of(session: VoiceSession) -> Wording:
    speaking = session.speaking
    return Wording(speaking.language, speaking.other_languages, session.said_names)


def said_aloud(text: str, language: str, *, on_swap: Callable[[], None] = lambda: None) -> str:
    """`text` as a call in `language` alone, with no names of its own, would say it."""
    return Wording(language).reply(text, on_swap=on_swap)


__all__ = ["Wording", "said_aloud", "wording_of"]
