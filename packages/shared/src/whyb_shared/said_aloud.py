"""One sentence of the model's as the voice should have it: the last step before it is spoken on our
own call loop (`voice_worker/guard`), and before an owner reads it in the practice chat
(`apps/api/agents/own_stack_chat`), so both show what a caller hears.

The speaking rules are the ones every other writer is held to (`spoken_guard`): markdown, brackets
and web prefixes a voice would read out mark by mark, a respect word said twice, and the founder's
list of textbook words. What is added here is the figures a voice may read as an amount.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from typing import Final

from whyb_shared.spoken_guard import honorific_once, said_as_read, spoken_swapped

_SPACES: Final = re.compile(r"[^\S\n]{2,}")
#: Emoji variation selectors, which are marks (Mn) like an Indian vowel sign is.
_SELECTORS: Final = {0xFE0E: None, 0xFE0F: None}
#: An Indian mobile as it is written, and a figure too long to be an amount nobody grouped. A
#: voice may read either as crores: Cartesia's page promises an American number's reading only
#: (`cartesia/text-normalization.md`), and Sarvam's promise no phone number's.
_MOBILE: Final = re.compile(r"(?<![\w.,])(?:\+?91[\s-]?)?([6-9]\d{4})[\s-]?(\d{5})(?![\w]|[.,]\d)")
_LONG_FIGURE: Final = re.compile(r"(?<![\w.,₹$])\d{7,}(?![\w]|[.,]\d)")
_IN_A_BREATH: Final = 4


def _by_digit(*groups: str) -> str:
    return ", ".join(" ".join(group) for group in groups)


def digits_one_by_one(text: str) -> str:
    """Phone numbers and long codes as they are said: digit by digit, a mobile in fives."""
    out = _MOBILE.sub(lambda found: _by_digit(found[1], found[2]), text)
    return _LONG_FIGURE.sub(
        lambda found: _by_digit(
            *(found[0][at : at + _IN_A_BREATH] for at in range(0, len(found[0]), _IN_A_BREATH))
        ),
        out,
    )


def said_aloud(text: str, language: str, *, on_swap: Callable[[], None] = lambda: None) -> str:
    """`text` as the voice should have it; empty when nothing in it is speech. `on_swap` is told
    when a textbook word was in it."""
    out = digits_one_by_one(honorific_once(said_as_read(text)))
    # Pictures and leftover marks: the voice names them or stumbles on them.
    out = "".join(
        " " if unicodedata.category(ch) == "So" or ch in "*#`~|<>_\\" else ch
        for ch in out.translate(_SELECTORS)
    )
    everyday = spoken_swapped(out, language)
    if everyday != out:
        on_swap()
    out = _SPACES.sub(" ", everyday).strip()
    return out if any(ch.isalnum() for ch in out) else ""


__all__ = ["digits_one_by_one", "said_aloud"]
