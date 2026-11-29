"""Words of a question, and the English words its Indian-language words stand for.

TWO THINGS EVERY KEYWORD SEARCH OVER A CLIENT'S KNOWLEDGE NEEDS, written once.

1. **A word, as a reader would split it** (`words`). Python's `\\w` is `str.isalnum`, and an
   Indic vowel sign or virama is a combining mark, not alphanumeric, so `\\w+` cuts a Telugu or
   Hindi word at every vowel sign: the Telugu for "dosa" became two one-letter fragments, both
   then dropped as noise, and the T0 ranker scored a Telugu question on whatever two-letter
   pieces survived. `WORD` keeps every Brahmic block (U+0900-U+0DFF, the dandas excepted) and
   the zero-width joiners inside one word.

2. **Query expansion** (`expansion`). A caller asks in Tenglish or Hinglish ("deluxe gadi
   entha", "kitne baje khulta hai") or in their own script, and a business writes its price
   list in English ("Deluxe room: Rs 2500"). The English gloss (`kb/gloss.py`) bridges a
   native-script PASSAGE to a romanised question; nothing bridged a romanised or native-script
   QUESTION to an English passage, so the keyword arm matched only the English nouns the caller
   happened to use. Each Indian-language question word found here adds the English words a
   business's knowledge uses for the same thing ("entha" adds price, cost, rate, charge, fee).

   This is dictionary query expansion, the standard deterministic form of query rewriting for
   lexical search, chosen over a model rewrite for three reasons: search runs on request
   handlers, which may not call a model provider (CLAUDE.md); it costs nothing and adds no
   latency; and it cannot invent a fact, because it only widens what a question may MATCH
   among the client's own approved words, never what is said. The words come from
   `call_words.json` (founder rule: no Indian-language word in code), entry
   `query_terms.EXPANSIONS`, a table by language of concept -> words; the English each concept
   adds is `CONCEPTS` below, because English stays in code.

   Matching: a word of four letters or more, or any word in a non-Latin script, also matches as
   a PREFIX, so an inflected form finds its stem (Telugu and Hindi join case endings onto the
   noun: the Telugu for "to the room" starts with the word for "room"). A shorter Latin word
   matches only whole, so "kal" does not fire inside "kala". An entry with a space is a phrase.

3. **Filler** (`content`). An English text-search configuration drops "is" and "the" but not
   the romanised Hindi "ko", "hai", "kya", which then match by accident and outrank the words
   that carry the question. Each language's filler words (`query_terms.FILLER`) are left out
   of what is ranked.

The searches rank on the question's own content words first and use the widening only to
order what those tie on and to find what they miss (`retrieval/pgvector._SEARCH_SQL`,
`compiled_facts._EXPANSION_WEIGHT`), so a question that names its subject ("zip entha") is
never outranked by every passage that merely mentions a price. Measured on the labelled set
in `tests/kb_retrieval_eval_test.py`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from calevate_shared import call_words

from apps.api.core.logging import get_logger

log = get_logger(__name__)

#: One word: letters and digits of any script, Brahmic combining marks and the joiners that
#: sit inside a word. The danda (U+0964) and double danda (U+0965) end a sentence and stay out.
#: Spelled as code points so no Indian-script letter is written in code.
_IN_WORD: Final = "".join(
    f"{chr(low)}-{chr(high)}"
    for low, high in (
        (0x0900, 0x0963),  # Devanagari, up to its vowel signs
        (0x0966, 0x0DFF),  # Devanagari digits through Sinhala
        (0x064B, 0x065F),  # Arabic-script vowel marks (Urdu)
        (0x0670, 0x0670),
        (0x200C, 0x200D),  # zero-width non-joiner and joiner
    )
)
WORD: Final = re.compile(rf"[\w{_IN_WORD}]+")

#: The call-words entry holding the Indian-language words, by language then concept.
EXPANSIONS_ENTRY: Final = "query_terms.EXPANSIONS"
#: The call-words entry holding each language's filler words, matched whole (`content`).
FILLER_ENTRY: Final = "query_terms.FILLER"

#: What each concept adds to a question, in the words a business's English knowledge uses.
#: A concept the data names and this table lacks is ignored (and logged once per build).
CONCEPTS: Final[dict[str, tuple[str, ...]]] = {
    "price": ("price", "cost", "rate", "charge", "fee"),
    "time": ("time", "timing", "hours", "open", "close"),
    "place": ("address", "location", "where"),
    "room": ("room",),
    "home": ("home",),
    "free": ("free",),
    "today": ("today",),
    "tomorrow": ("tomorrow",),
    "morning": ("morning",),
    "evening": ("evening",),
    "night": ("night",),
    "sunday": ("sunday",),
    "monday": ("monday",),
    "tuesday": ("tuesday",),
    "wednesday": ("wednesday",),
    "thursday": ("thursday",),
    "friday": ("friday",),
    "saturday": ("saturday",),
    "discount": ("discount", "offer"),
    "refund": ("refund",),
    "children": ("children", "child", "kids"),
    "food": ("food", "meal", "breakfast"),
    "payment": ("payment", "pay"),
    "booking": ("booking", "book", "appointment"),
    "delivery": ("delivery",),
    "class": ("class", "course", "batch"),
    "parking": ("parking",),
}

#: A Latin word this long or longer also matches as a prefix (see the module docstring).
_LATIN_PREFIX_MIN: Final = 4
#: A non-Latin word this long or longer (code points) also matches as a prefix.
_NATIVE_PREFIX_MIN: Final = 2


def words(value: str) -> list[str]:
    """`value`'s words in order, case-folded, split as a reader splits them in any script."""
    return [w.casefold() for w in WORD.findall(value)]


@dataclass(frozen=True, slots=True)
class _Lexicon:
    exact: dict[str, frozenset[str]]
    prefixes: tuple[tuple[str, str], ...]
    phrases: tuple[tuple[str, str], ...]
    filler: frozenset[str]


def _is_latin(word: str) -> bool:
    return word.isascii()


def _build() -> _Lexicon:
    exact: dict[str, set[str]] = {}
    prefixes: list[tuple[str, str]] = []
    phrases: list[tuple[str, str]] = []
    unknown: set[str] = set()
    for by_concept in call_words.table(EXPANSIONS_ENTRY).values():
        for concept, entries in by_concept.items():
            if concept not in CONCEPTS:
                unknown.add(concept)
                continue
            for raw in entries:
                parts = words(str(raw))
                if not parts:
                    continue
                if len(parts) > 1:
                    phrases.append((" ".join(parts), concept))
                    continue
                word = parts[0]
                exact.setdefault(word, set()).add(concept)
                floor = _LATIN_PREFIX_MIN if _is_latin(word) else _NATIVE_PREFIX_MIN
                if len(word) >= floor:
                    prefixes.append((word, concept))
    if unknown:
        log.warning("query_terms_unknown_concepts", extra={"concepts": sorted(unknown)})
    filler = {
        word
        for listed in call_words.table(FILLER_ENTRY).values()
        for raw in listed
        for word in words(str(raw))
    }
    return _Lexicon(
        exact={w: frozenset(c) for w, c in exact.items()},
        # Longest first, so the most specific stem is tried before a shorter one.
        prefixes=tuple(sorted(prefixes, key=lambda p: -len(p[0]))),
        phrases=tuple(phrases),
        filler=frozenset(filler),
    )


_LEXICON: Final = call_words.Live(_build)


def concepts_in(question: str) -> frozenset[str]:
    """The concepts the question's Indian-language words name."""
    lexicon = _LEXICON()
    tokens = words(question)
    found: set[str] = set()
    for token in tokens:
        hit = lexicon.exact.get(token)
        if hit:
            found |= hit
            continue
        for prefix, concept in lexicon.prefixes:
            if token.startswith(prefix):
                found.add(concept)
                break
    if lexicon.phrases:
        joined = f" {' '.join(tokens)} "
        found |= {concept for phrase, concept in lexicon.phrases if f" {phrase} " in joined}
    return frozenset(found)


def expansion(question: str) -> tuple[str, ...]:
    """The English words to search for besides the question's own, in a stable order; empty
    when the question names no concept. Words the question already holds are left out."""
    named = concepts_in(question)
    if not named:
        return ()
    have = set(words(question))
    out: list[str] = []
    for concept in CONCEPTS:
        if concept in named:
            out.extend(w for w in CONCEPTS[concept] if w not in have and w not in out)
    return tuple(out)


def content(question: str) -> str:
    """The question without its Indian-language filler words (`FILLER_ENTRY`: particles,
    case endings and "is it there" words such as the romanised Hindi "ko", "hai", "kya").
    An English search engine knows none of them, so left in they match by accident and
    outrank the words that carry the question."""
    filler = _LEXICON().filler
    kept = [w for w in WORD.findall(question) if w.casefold() not in filler]
    return " ".join(kept)


def expanded(question: str) -> str:
    """The question's content words with its expansion appended, for a keyword search whose
    words are ORed."""
    extra = expansion(question)
    own = content(question)
    return f"{own} {' '.join(extra)}" if extra else own


__all__ = [
    "CONCEPTS",
    "EXPANSIONS_ENTRY",
    "FILLER_ENTRY",
    "WORD",
    "concepts_in",
    "content",
    "expanded",
    "expansion",
    "words",
]
