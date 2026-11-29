"""The English gloss: what it is, which chunks need one, and when retrieval may read it.

WHY A GLOSS EXISTS AT ALL — MEASURED, NOT ASSUMED. `docs/evidence/telugu-embedding-quality.md`
(the model half of the D-28 gate, measured on this repo's own seeded verticals, n=24) found
that the query form production actually produces is the one retrieval is worst at. Sarvam's
Saaras STT returns **Tenglish** — Telugu grammar in Latin script, studded with English nouns
— and against a Telugu-script corpus that scored **recall@1 0.250** where an English control
on the same facts scored **0.958**. Storing the same fact in English as well took the worst
cell to **0.750**. The mitigation is bought at ingestion, once per chunk, and it is bought
now because retrofitting it means re-ingesting every client's knowledge base.

WHAT A GLOSS IS NOT, AND THIS IS THE LOAD-BEARING SENTENCE. **A gloss is a RETRIEVAL KEY,
never an utterance.** It is matched against a question and it is never returned, quoted,
compiled into a prompt, or pushed to the engine. `retrieval/compiled_facts.py` scores it and
then returns the ORIGINAL approved line. So a machine translation cannot widen what a
client's agent may say: the human approved Telugu, the agent still says Telugu, and the only
thing the gloss changes is whether a Tenglish question finds it. That is why the gloss does
not need an approval gate of its own — a mistranslation costs a WRONG MATCH (the client's
own approved words, retrieved for the wrong question), never a wrong SENTENCE. It is still
shown, marked, at the existing preview-and-approve screen, because a reviewer who can see it
can report a bad one.

THE SCRIPT GATE, AND THE TRAP IT AVOIDS. The same measurement found that the obvious
implementation BACKFIRES: an unconditional RRF hybrid over dense+lexical arms dropped
cross-script recall from 0.708 to 0.375, because an arm that matches essentially nothing
still averages its arbitrary ranking into the fused result. Its conclusion — *"a hybrid must
gate its lexical arm"* — is `gloss_applies` below, expressed for the ranker this repo
actually has (deterministic token overlap, `retrieval/compiled_facts.py`) rather than for the
dense+BM25 pair the spike measured: **the gloss arm runs only when the question and the
passage are in different scripts.** Same-script retrieval therefore cannot be perturbed at
all — the gloss is not consulted, so the score is byte-identical to the score before this
feature existed. `tests/kb_gloss_retrieval_test.py` measures all three arms over the spike's
own 24-fact corpus and pins the result.
"""

from __future__ import annotations

import re
from typing import Final

from calevate_shared.languages import built_languages

from apps.api.kb.figures import missing_figures

#: `kb_documents.gloss_state`. A CLOSED vocabulary, rendered verbatim into the CHECK
#: constraint by migration `a7f4c31d95e8`.
#:
#: The three states exist because "no gloss" has TWO causes that must never be confused:
#: a chunk nobody has looked at yet, and a chunk that was looked at and correctly needs
#: nothing. Collapsing them into `gloss IS NULL` would make the sweep re-select every
#: English chunk on every tick forever — it would re-pay a model call to reach the same
#: "no" — which is precisely the idempotency the worker is required to have.
GLOSS_PENDING: Final = "pending"
GLOSS_READY: Final = "ready"
GLOSS_NOT_NEEDED: Final = "not_needed"

GLOSS_STATES: Final[tuple[str, ...]] = (GLOSS_PENDING, GLOSS_READY, GLOSS_NOT_NEEDED)


def _span(*pairs: tuple[int, int]) -> str:
    """A regex character-class body for the given code-point ranges."""
    return "".join(f"{chr(lo)}-{chr(hi)}" for lo, hi in pairs)


#: Each script's Unicode letters, by ISO 15924 code (`calevate_shared.languages.Script`).
#: Named by block rather than by a language guess: this is a question about CHARACTERS,
#: which is decidable, and not about language, which is not. A romanised Telugu or Hindi
#: sentence is Latin script and is read as such — which is the whole point, because that is
#: the form speech-to-text returns and the form a native-script passage cannot match.
_BLOCKS: Final[dict[str, str]] = {
    "Latn": "A-Za-zÀ-ɏ",
    "Deva": _span((0x0900, 0x097F), (0xA8E0, 0xA8FF)),
    "Beng": _span((0x0980, 0x09FF)),
    "Guru": _span((0x0A00, 0x0A7F)),
    "Gujr": _span((0x0A80, 0x0AFF)),
    "Orya": _span((0x0B00, 0x0B7F)),
    "Taml": _span((0x0B80, 0x0BFF)),
    "Telu": _span((0x0C00, 0x0C7F)),
    "Knda": _span((0x0C80, 0x0CFF)),
    "Mlym": _span((0x0D00, 0x0D7F)),
    "Arab": _span((0x0600, 0x06FF), (0x0750, 0x077F), (0xFB50, 0xFDFF), (0xFE70, 0xFEFF)),
    "Olck": _span((0x1C50, 0x1C7F)),
    "Mtei": _span((0xABC0, 0xABFF)),
}
_SCRIPT_RE: Final[dict[str, re.Pattern[str]]] = {
    code: re.compile(f"[{chars}]") for code, chars in _BLOCKS.items()
}

#: The script names this module returns: an ISO 15924 code, or `other`. `other` is a real
#: answer, not a failure: digits, emoji, or a string mixed past `_DOMINANCE` is none of the
#: scripts this product's retrieval problem is about.
SCRIPT_TELUGU: Final = "Telu"
SCRIPT_LATIN: Final = "Latn"
SCRIPT_OTHER: Final = "other"

#: The scripts whose passages earn an English gloss: every non-Latin script an agent can
#: speak (`built_languages`), so a Hindi or Tamil business's knowledge is found by a
#: romanised question exactly as a Telugu one's is. Derived, so staging a language glosses
#: its script with no change here.
GLOSSED_SCRIPTS: Final[frozenset[str]] = frozenset(
    row.script.iso15924 for row in built_languages() if row.script.iso15924 != SCRIPT_LATIN
)
if not set(_BLOCKS) >= GLOSSED_SCRIPTS:
    raise ValueError(f"kb.gloss: no Unicode block for {sorted(GLOSSED_SCRIPTS - set(_BLOCKS))}")

#: How much of one script it takes to call a mixed string that script.
#:
#: A native-script passage naturally carries Latin fragments — "WhatsApp", "Star Health",
#: "9 am" — and a majority rule on raw counts would flip a genuinely Telugu chunk to Latin
#: the moment it quoted a brand name. Two-thirds of the *letters that carry script at all*
#: (digits, spaces and punctuation are in no block) is comfortably above the borrowing rate
#: of the seeded verticals' own text and comfortably below a genuine mix. A string that
#: reaches no share is `other` and is left alone.
_DOMINANCE: Final = 2 / 3


def dominant_script(value: str) -> str:
    """The ISO 15924 code of the script a reader would say this text is in, or `other`.

    Counts characters rather than words on purpose: Telugu and Tamil are agglutinative and
    written without spaces between many morphemes, so a word count is a different
    measurement in each script and would not compare.
    """
    counts = {code: len(pattern.findall(value)) for code, pattern in _SCRIPT_RE.items()}
    total = sum(counts.values())
    if total == 0:
        return SCRIPT_OTHER
    code, top = max(counts.items(), key=lambda item: item[1])
    return code if top / total >= _DOMINANCE else SCRIPT_OTHER


def needs_gloss(content: str) -> bool:
    """Does this chunk earn an English rendering?

    ONLY A NATIVE-SCRIPT PASSAGE DOES, and the asymmetry is the finding rather than a
    shortcut. The measurement's binding constraint is a Latin-script question against a
    Telugu-script passage; an English passage is ALREADY the thing a gloss would produce,
    so glossing it would pay a model call to store a second copy of the same string and
    then — because `gloss_applies` gates on a script DIFFERENCE that a copy does not create —
    never read it. The other scripts an agent speaks get the same treatment: the measured
    gap is between a romanised question and a native-script passage, and speech-to-text
    romanises Hindi or Tamil as it does Telugu. `other` is left alone.
    """
    return dominant_script(content) in GLOSSED_SCRIPTS


def gloss_applies(*, question: str, passage: str) -> bool:
    """THE SCRIPT GATE. May a passage's gloss be scored against this question?

    Only when the two are in DIFFERENT scripts — which is exactly the case the original
    passage cannot serve, and exactly the case the spike measured a 0.250 → 0.750 gain on.
    When they agree, the gate is shut and the gloss is never read, so a same-script question
    scores precisely what it scored before glosses existed. That is a structural guarantee
    rather than a measured one: there is no code path from a gloss to a same-script score.

    `other` on either side shuts the gate too. A question of pure digits ("8000") has no
    script to differ from, and letting it through would open the gloss arm on every passage
    at once — the ungated blend whose cost the spike put a number on.
    """
    q = dominant_script(question)
    if q == SCRIPT_OTHER:
        return False
    p = dominant_script(passage)
    if p == SCRIPT_OTHER:
        return False
    return q != p


def gloss_key(source: str, rendered: str, *, max_chars: int) -> str:
    """The gloss to store for `source`: the model's English, cut on a word to `max_chars`, with
    every number of `source` the English dropped appended in ASCII digits.

    The instruction says keep every number, and a model sometimes does not: a Telugu price
    list glossed without its prices is found by the dish's name and never by "950". The numbers are
    the client's own (the gloss is a retrieval key, never said), so restoring them cannot
    widen what an agent says; it only lets a question carrying the figure find the passage.
    A Telugu-digit price is also only findable by an ASCII question through this tail."""
    body = " ".join(rendered.split())
    tail = missing_figures(source, body)
    room = max(0, max_chars - (len(" ".join(tail)) + 1 if tail else 0))
    if len(body) > room:
        cut = body[: room + 1].rfind(" ")
        body = body[: cut if cut > room // 2 else room].rstrip()
        tail += [n for n in missing_figures(source, f"{body} {' '.join(tail)}") if n not in tail]
    return " ".join([body, *tail]).strip()


__all__ = [
    "GLOSSED_SCRIPTS",
    "GLOSS_NOT_NEEDED",
    "GLOSS_PENDING",
    "GLOSS_READY",
    "GLOSS_STATES",
    "SCRIPT_LATIN",
    "SCRIPT_OTHER",
    "SCRIPT_TELUGU",
    "dominant_script",
    "gloss_applies",
    "gloss_key",
    "needs_gloss",
]
