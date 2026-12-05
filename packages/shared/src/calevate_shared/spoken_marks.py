"""Brackets in text the voice reads (D-1088).

The voice reads every character it is handed, and nothing filters between ThinnestAI's model
and its voice. A word glossed in brackets is said twice: on the production call of 1 Dec 2026
the agent said "icon" and "Chrome" each in Telugu letters and again in English letters in
brackets. This module is the one definition of a bracket in a spoken line, and the one way a
gloss is taken out of a line the in-call model is shown.

No imports beyond the standard library, so the compiler (`call_script`) and the line checks
(`spoken_guard`, `agents.script_lint`, `agents.turn_checks`) can all use it.
"""

from __future__ import annotations

import re
from typing import Final

#: A letter of an Indian script (Devanagari through Malayalam), the scripts a call language
#: other than English is written in. The danda (U+0964-5) is punctuation, not a letter.
INDIC_LETTER: Final = re.compile(f"[{chr(0x0900)}-{chr(0x0963)}{chr(0x0966)}-{chr(0x0D7F)}]")

#: A bracketed aside, or a lone bracket. Curly braces are merge fields (`{{name}}`), never
#: brackets.
BRACKETED: Final = re.compile(r"\[[^\]]{0,200}\]|\([^()]{0,200}\)|[\[\]()]")

#: A whole bracketed group with the space before it, for taking a gloss out.
_GROUP: Final = re.compile(r"[^\S\n]*(?:\(([^()\n]{0,200})\)|\[([^\[\]\n]{0,200})\])")
_SPACE_BEFORE_MARK: Final = re.compile(r"[^\S\n]+([,.?!;:।])")
_DOUBLE_SPACE: Final = re.compile(r"[^\S\n]{2,}")
_WORD: Final = re.compile(r"\w+")
_LATIN_LETTER: Final = re.compile(r"[A-Za-z]")


def bracket_in(text: str) -> str | None:
    """The first bracketed piece or lone bracket in `text`, or None."""
    found = BRACKETED.search(text)
    return found.group(0) if found is not None else None


def _repeats_words_before(text: str, at: int, inside: str) -> bool:
    """Whether `inside` is the same words, ignoring case, as those just before `at`."""
    said = _WORD.findall(inside.casefold())
    before = _WORD.findall(text[:at].casefold())
    return bool(said) and before[-len(said) :] == said


def without_glosses(text: str) -> str:
    """`text` without the brackets that gloss its words a second time.

    A group written in other letters than the line around it goes: in a Telugu line,
    "(Chrome)" after a Telugu word and "(example.com)" after a spoken address; in an English
    instruction, a Telugu word glossing the English one before it. In any line, a group
    that repeats the words just before it goes too ("Add to Home screen (Add to Home
    screen)"). Any other group stays: there the brackets are part of what the sentence says
    ("Play Store (Android)"), and taking it out would change its meaning rather than drop a
    repeat. A line with nothing to take out comes back as it was."""
    if "(" not in text and "[" not in text:
        return text
    indic = bool(INDIC_LETTER.search(_GROUP.sub("", text)))

    def gloss_out(found: re.Match[str]) -> str:
        inside = found.group(1) if found.group(1) is not None else found.group(2)
        inside_indic = bool(INDIC_LETTER.search(inside))
        if indic != inside_indic and (indic or not _LATIN_LETTER.search(inside)):
            return ""
        return "" if _repeats_words_before(text, found.start(), inside) else found.group(0)

    out = _GROUP.sub(gloss_out, text)
    if out == text:
        return text
    out = _SPACE_BEFORE_MARK.sub(r"\1", _DOUBLE_SPACE.sub(" ", out))
    return out.strip() if text == text.strip() else out


__all__ = ["BRACKETED", "INDIC_LETTER", "bracket_in", "without_glosses"]
