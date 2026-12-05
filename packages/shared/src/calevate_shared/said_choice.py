"""A choice the caller said in any script or spelling, matched to the label it is listed as.

A choice field lists its values in English letters ("Android", "iPhone", "Other") and the
caller answers in their own: Telugu or Devanagari script, or a romanised spelling the speech
engine wrote by ear. Comparing letters finds nothing, and a reader that sees no listed value
said takes the catch-all ("Other") or nothing (1 Dec 2026 call: the caller said Android in
Telugu script and the lead read "Which phone: Other").

So a word is read as a sound, not as letters. A word in an Indian script is romanised from
each character's Unicode name ("TELUGU LETTER DDA", "DEVANAGARI VOWEL SIGN CANDRA O"),
which every Brahmic script shares, so no script's letters are written here (the founder's
rule) and a script added to the speech stack needs no table. The romanised word and the
label are then compared as an Indian name pair is matched across spellings: the same
consonant skeleton and close letters (`consonants`, after aclweb.org/anthology/W09-3407.pdf,
read 23 Nov 2026), plus whether each starts with a vowel, which keeps "phone" from reading as
"iPhone". The rejected alternative was a transliteration library: none is installed (see
`apps/api/admin/service.slug_from_name`), and the comparison needs only the skeleton.

A choice that only means "something else" (`catch_all`, words in `call_words.json`) is never
matched by sound: it is what is left when nothing else was said.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from difflib import SequenceMatcher
from functools import lru_cache
from typing import Final

from calevate_shared.call_words import Live, words

#: Letters a romanised Indian word's vowels are written with. "y" counts as one: "Naidu" and
#: "Nayudu" are one name.
_VOWEL_LETTERS: Final = frozenset("aeiouy")

#: How close two spellings with the same consonants must be to be one word. Calibrated on
#: the golden choices (`tests/fixtures/after_call_fields_golden.json`): the Telugu and Devanagari
#: spellings of a device, payment or language name score 0.7 or more against the English label,
#: and unrelated words with the same consonants and first sound score under 0.6.
_LIKENESS: Final = 0.7
#: A skeleton of one consonant matches too many words to mean anything.
_MIN_SKELETON: Final = 2
#: The longest case ending, in romanised letters, a word in an Indian script may carry past
#: a choice and still be it: Telugu "lo" (in), "ki" (to), "tho" (with).
_MAX_ENDING: Final = 3

#: The Unicode blocks of the Brahmic scripts the speech stack takes (Devanagari through
#: Malayalam, `languages.json`), which share one layout and one way of naming letters.
_INDIC_FIRST: Final = 0x0900
_INDIC_LAST: Final = 0x0DFF

#: Unicode's names for the independent vowels, as the last word of a letter's name.
_VOWEL_NAMES: Final = frozenset({"A", "AA", "I", "II", "U", "UU", "E", "EE", "AI", "O", "OO", "AU"})

_CATCH_ALL: Final = Live(lambda: frozenset(w.casefold() for w in words("said_choice.CATCH_ALL")))


def catch_all(label: str) -> bool:
    """Does this choice only mean "something else" ("Other", "None of these")?"""
    return " ".join(label.casefold().split()) in _CATCH_ALL()


def consonants(text: str) -> str:
    """The consonants of `text` as a romanised Indian word is heard: vowels and "y" left
    out, an aspirating "h" after a consonant left out ("kh" is "k"), a doubled letter once.
    "Rytu Khata", "Raitu Khaata" and "Raita Kata" are all "rtkt". A skeleton alone also
    matches unrelated words, so a caller of this still asks for close spelling."""
    out: list[str] = []
    previous = ""
    for letter in text.lower():
        if not letter.isalpha():
            continue
        vowel = letter in _VOWEL_LETTERS
        aspirate = letter == "h" and previous != "" and previous not in _VOWEL_LETTERS
        doubled = bool(out) and letter == out[-1] and previous == letter
        if not (vowel or aspirate or doubled):
            out.append(letter)
        previous = letter
    return "".join(out)


def _single(letters: str) -> str:
    """A letter name's Latin letters with a doubled letter once: Unicode writes retroflex
    and long sounds by doubling ("DDA", "NNA", "AA", "II"), which a romanised word does not."""
    return re.sub(r"(.)\1+", r"\1", letters.lower())


def _vowel(name: str) -> str:
    return "ri" if name.startswith("VOCALIC") else _single(name.split()[-1])


@lru_cache(maxsize=4096)
def romanised(word: str) -> str:
    """`word` in Latin letters as it sounds, for comparison only (never shown).

    Latin letters are kept as they are. A Brahmic consonant carries its inherent "a" until a
    vowel sign replaces it or a virama removes it, and a word-final one is not said, as in
    spoken Hindi and in Telugu written with a final virama. An anusvara or candrabindu is
    "n"; a nukta, a length mark and anything unnamed add nothing."""
    out: list[str] = []
    pending = False
    for ch in word:
        point = ord(ch)
        if ch.isascii():
            if pending:
                out.append("a")
                pending = False
            out.append(ch.lower())
            continue
        if not _INDIC_FIRST <= point <= _INDIC_LAST:
            continue
        name = unicodedata.name(ch, "")
        _, _, rest = name.partition(" ")
        if " VOWEL SIGN " in f" {rest} ":
            out.append(_vowel(rest.removeprefix("VOWEL SIGN ")))
            pending = False
        elif rest.endswith("VIRAMA"):
            pending = False
        elif rest.endswith(("ANUSVARA", "CANDRABINDU")):
            if pending:
                out.append("a")
            out.append("n")
            pending = False
        elif rest.startswith("LETTER "):
            letter = rest.removeprefix("LETTER ")
            if pending:
                out.append("a")
            last = letter.split()[-1]
            if last in _VOWEL_NAMES or letter.startswith("VOCALIC"):
                out.append(_vowel(letter))
                pending = False
            else:
                base = _single(last[:-1] if last.endswith("A") and len(last) > 1 else last)
                # CA is the "ch" of "chai"; an English "c" alone is a "k" (`_folded`).
                out.append("ch" if base in ("c", "ch") else base)
                pending = True
    return "".join(out)


def _folded(latin: str) -> str:
    """Spellings of one sound written one way, so "phone", "fone" and the romanised
    Telugu "fon" compare equal: ph is f, a "c" that is not "ch" is k, q is k, x is ks, z is
    j, w is v, and an English word's silent final "e" goes."""
    out = latin.lower()
    out = out.replace("ph", "f").replace("ck", "k")
    out = re.sub(r"c(?!h)", "k", out)
    out = out.replace("q", "k").replace("x", "ks").replace("z", "j").replace("w", "v")
    out = re.sub(r"(?<=[^aeiou])e$", "", out) if len(out) > 3 else out
    return re.sub(r"[^a-z]", "", out)


def _key(text: str) -> str:
    return _folded("".join(romanised(part) for part in text.split()))


def sounds_like(said: str, label: str) -> bool:
    """Is `said` (one word, or the words of a multi-word label) the choice `label`, in any
    script or spelling? A catch-all label is never matched this way."""
    if catch_all(label) or not label.strip():
        return False
    heard, listed = _key(said), _key(label)
    if not heard or not listed:
        return False
    if heard == listed:
        return True
    if any(ch.isdigit() for ch in label):
        return False
    if _alike(heard, listed):
        return True
    # Telugu and the other Dravidian languages join a case ending to the word ("Telugulo",
    # in Telugu), so a word in an Indian script may carry a short ending past the choice.
    # Never an English word: "Cardiology" is not "Card".
    if said.isascii():
        return False
    return any(
        _alike(heard[:cut], listed) for cut in range(max(1, len(heard) - _MAX_ENDING), len(heard))
    )


def _alike(heard: str, listed: str) -> bool:
    """The same consonants, the same kind of first sound, and close letters."""
    skeleton = consonants(listed)
    return (
        bool(heard)
        and len(skeleton) >= _MIN_SKELETON
        and consonants(heard) == skeleton
        and (heard[0] in _VOWEL_LETTERS) == (listed[0] in _VOWEL_LETTERS)
        and SequenceMatcher(None, heard, listed).ratio() >= _LIKENESS
    )


def _is_word_char(ch: str) -> bool:
    # Indian-script vowel signs and viramas are marks (Mn, Mc), not letters, and split a
    # word under `\w`.
    return ch.isalnum() or unicodedata.category(ch).startswith("M")


def _words(text: str) -> list[tuple[int, int]]:
    """The (start, end) of each word of `text`."""
    spans: list[tuple[int, int]] = []
    start: int | None = None
    for i, ch in enumerate(text):
        if _is_word_char(ch):
            if start is None:
                start = i
        elif start is not None:
            spans.append((start, i))
            start = None
    if start is not None:
        spans.append((start, len(text)))
    return spans


def matching_choice(said: str, choices: Sequence[str]) -> str | None:
    """The one listed choice `said` is, in any script or spelling; None when it is none of
    them or sounds like more than one."""
    found = {choice for choice in choices if sounds_like(said, choice)}
    return found.pop() if len(found) == 1 else None


def named_choices(text: str, choices: Sequence[str]) -> str:
    """`text` with every word (or run of words, for a label of several) that is one of
    `choices` written as that choice's label, so a whole-word scan for the label finds it
    whatever script it was said in. Everything else, the negations included, is kept."""
    spans = _words(text)
    widths = sorted({len(c.split()) for c in choices if c.strip()} | {1}, reverse=True)
    out: list[str] = []
    cursor = 0
    i = 0
    while i < len(spans):
        taken = 0
        for width in widths:
            if i + width > len(spans):
                continue
            start, end = spans[i][0], spans[i + width - 1][1]
            choice = matching_choice(" ".join(text[s:e] for s, e in spans[i : i + width]), choices)
            if choice is not None:
                out.append(text[cursor:start])
                out.append(choice)
                cursor = end
                taken = width
                break
        i += taken or 1
    out.append(text[cursor:])
    return "".join(out)


__all__ = [
    "catch_all",
    "consonants",
    "matching_choice",
    "named_choices",
    "romanised",
    "sounds_like",
]
