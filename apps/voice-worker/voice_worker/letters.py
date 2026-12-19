"""What the letters a line is written in say of the language a reply is spoken in, and of which
of our own lines suit the caller."""

from __future__ import annotations

from collections.abc import Sequence

from whyb_shared.letters import LATIN, language_of, script_for, script_of


class ReplyLanguage:
    """The language each reply is spoken in, settled by its first sentence: neither voice takes a
    change in the middle of one.

    A reply in a Telugu call may begin with a whole sentence of English ("Two BHK, seventy lakhs.")
    and go on in Telugu, which the voice would then read as English. So English letters change the
    language only when the reply before this one was in nothing else, or when the caller's own last
    words were."""

    def __init__(self, language: str, others: Sequence[str]) -> None:
        self._language, self._others = language, others
        self._english_before = self._english_now = False

    def begins(self, text: str, *, caller: str) -> str:
        """The language of a reply whose first sentence is `text`."""
        self._english_before, self._english_now = self._english_now, True
        self.goes_on(text)
        found = language_of(text, self._language, self._others)
        switched = script_for(found) == LATIN and script_for(self._language) != LATIN
        if switched and not self._english_before and script_of(caller) != LATIN:
            return self._language
        return found

    def goes_on(self, text: str) -> None:
        """Another sentence of the same reply."""
        if script_of(text) not in ("", LATIN):
            self._english_now = False


def in_the_letters_of(text: str, lines: Sequence[str]) -> list[str]:
    """The `lines` written in the script of `text`; all of them when none is."""
    script = script_of(text)
    return [line for line in lines if script_of(line) == script] or list(lines)


__all__ = ["ReplyLanguage", "in_the_letters_of", "language_of", "script_of"]
