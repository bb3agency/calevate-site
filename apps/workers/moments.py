"""Key moments in a call: the places in the recording a client jumps to instead of
re-listening.

A recording is linear and a reason to open one almost never is: "when did they agree the
slot", "where did they complain", "did they ask to be removed". The markers are computed
ONCE, in the post-call pipeline, and stored in `call_extractions.moments`.

## Two provenances

`derived` markers are computed here from facts the pipeline already holds: a captured
field's value found verbatim in a caller turn, and the opt-out detector's turn. They are
arithmetic, not a judgement, so a derived marker is never on the wrong TURN. `model` markers
are suggested by the extraction model in the same request that reads the call
(`calevate_shared.extraction.build_extraction_prompt(..., moments=...)`); they are fallible
and the screen calls them "Suggested" (D-36: the model's quality is unscored).

## Two kinds of time, and the second is the common one

A marker's `at_ms` is its turn's `start_ms`. On ENGINE=thinnest that is the vendor's turn
time, which is "when it was written down, not where it falls in the audio"
(thinnest-findings get-call-transcript.md:7), so the turn carries `start_approximate` and
the marker carries `precision: "approximate"`. The founder chose that over paying to
re-transcribe (11 Oct 2026): show "~0:21" and seek a couple of seconds early. A turn with no
time at all still cannot carry a marker.

## PII

A derived label names WHAT was given, never the value (hard rule 6): the value is on the
same screen under its own redaction. A model `field_captured` label is built here from the
client's field label for the same reason. Other model labels are the model's words, written
from the raw transcript, so they carry a raw and a redacted form and the redacted one is the
default view (hard rule 5). They are stored as data (the read path files a suggestion by
what its words say, `corrected_moment_kind`); the owner reads the kind's own sentence
(`crm/service._moments_out`).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from typing import Any, Final, Literal, Protocol

from calevate_shared.extraction import (
    MAX_CALL_MOMENTS,
    MOMENT_KINDS,
    MomentCandidate,
    MomentKind,
    whole_call_detail,
)
from calevate_shared.languages import LANGUAGES
from calevate_shared.spoken_guard import reads_as_romanised

from apps.api.crm.review_words import field_said

#: What produced a marker. Selects the wording and the trust a reader places in it.
MomentSource = Literal["derived", "model"]

#: Whether `at_ms` is a point in the audio or a rough position near it.
MomentPrecision = Literal["exact", "approximate"]

#: Below this a value is too short to anchor honestly: "5" appears in half the turns of any
#: call that mentions a time, and a marker on the wrong one is confidently wrong.
MIN_ANCHOR_CHARS: Final = 3

#: The most markers one call carries (`calevate_shared.extraction.MAX_CALL_MOMENTS`).
MAX_MOMENTS: Final = MAX_CALL_MOMENTS

_WHITESPACE = re.compile(r"\s+")

#: Choice values that answer any question ("Yes", "No"): found verbatim in a turn they
#: prove only that the caller said the word, about whatever was asked then.
ANSWER_WORDS: Final[frozenset[str]] = frozenset(
    {"yes", "no", "maybe", "not sure", "other", "none", "unknown", "ok", "okay"}
)
_YES_WORDS: Final[frozenset[str]] = frozenset({"yes", "true"})

#: Word splitting for `supporting_turn`: anything that is neither a letter, a digit nor an
#: Indic sign. `\w` alone would cut Telugu and Hindi words at every vowel sign (category Mn).
_TOKEN_SPLIT = re.compile(f"[^\\w{chr(0x900)}-{chr(0xDFF)}]+")
MIN_SUPPORT_TOKEN_CHARS: Final = 4
#: English words a summary-style value shares with any sentence.
_FUNCTION_WORDS: Final[frozenset[str]] = frozenset(
    {
        "that",
        "this",
        "with",
        "they",
        "them",
        "their",
        "have",
        "from",
        "will",
        "what",
        "when",
        "your",
        "about",
        "would",
        "there",
        "were",
        "been",
        "into",
        "only",
        "also",
        "caller",
        "agent",
    }
)

#: The model kinds that are something the CALLER did, and so can only sit on a caller line.
CALLER_ONLY_KINDS: Final[frozenset[str]] = frozenset(
    {
        "asked_for_person",
        "complaint",
        "frustrated",
        "strong_interest",
        "asked_delivery_or_payment",
        "will_buy_or_visit",
    }
)


class Turn(Protocol):
    """The fields a marker needs. Read-only properties so `TranscriptTurn`, whose `speaker`
    is a `Literal`, satisfies it, and so a test can drive it with a plain object."""

    @property
    def idx(self) -> int: ...

    @property
    def speaker(self) -> str: ...

    @property
    def text(self) -> str: ...

    @property
    def start_ms(self) -> int | None: ...

    @property
    def start_approximate(self) -> bool: ...


def _normalize(value: str) -> str:
    return _WHITESPACE.sub(" ", value).strip().casefold()


def _precision(turn: Turn) -> MomentPrecision:
    return "approximate" if turn.start_approximate else "exact"


def anchor_turn(value: Any, turns: Sequence[Turn]) -> Turn | None:
    """The LATEST timed turn containing `value` verbatim, or None.

    The latest rather than the earliest because the value stored is the caller's final
    answer: a value first named inside a refusal or a question ("not Gachibowli, Kondapur")
    and settled later is matched first by the turn that said otherwise. A value said once
    is the same turn either way.

    None rather than a guess: an extracted value is often a normalised form of what was said
    ("Tuesday 5pm" for "tuesday at five"), and a fuzzy match would put the marker on a
    plausible-looking wrong turn. The model's `field_captured` suggestion covers the values
    this misses, labelled as a suggestion.
    """
    if isinstance(value, bool) or value is None:
        # `True` is not a thing anyone said, and `"true"` would match the word.
        return None
    needle = _normalize(str(value))
    if len(needle) < MIN_ANCHOR_CHARS or needle in ANSWER_WORDS:
        return None
    for turn in sorted(turns, key=lambda t: t.idx, reverse=True):
        if turn.start_ms is None:
            continue
        if needle in _normalize(turn.text):
            return turn
    return None


#: Marks that sit inside a word and change nothing a person reads: a quote copied with a
#: zero-width joiner and a turn without one are the same words (`campaign_script_ask._plain`).
_IN_WORD_MARKS: Final = dict.fromkeys(map(ord, "\u200c\u200d\u00ad\u2060"))


def content_words(text: str) -> set[str]:
    """The words of `text` long enough to say what it is about, casefolded, composed (NFC)
    and without in-word marks."""
    plain = unicodedata.normalize("NFC", text.translate(_IN_WORD_MARKS)).casefold()
    return {
        token
        for token in _TOKEN_SPLIT.split(plain)
        if len(token) >= MIN_SUPPORT_TOKEN_CHARS and token not in _FUNCTION_WORDS
    }


def supporting_turn(value: Any, turns: Sequence[Turn]) -> Turn | None:
    """The timed turn sharing the most words with a text `value`, the latest on a tie, or
    None when no turn shares one. For checking a model's line, never for placing a derived
    marker: shared words show a turn is ABOUT the value, not that it says it."""
    if not isinstance(value, str):
        return None
    wanted = content_words(value)
    if not wanted:
        return None
    best: Turn | None = None
    best_score = 0
    for turn in sorted(turns, key=lambda t: t.idx):
        if turn.start_ms is None:
            continue
        score = len(wanted & content_words(turn.text))
        if score and score >= best_score:
            best, best_score = turn, score
    return best


#: The first code point past the Latin and IPA blocks. A value with a letter at or above it is
#: written in the call's own script (Telugu, Devanagari, ...), so it is the caller's words
#: copied out, not an English reading of them.
_NON_LATIN_FROM: Final = 0x370


def quotes_the_call(value: Any) -> bool:
    """Whether a captured value is a quote of the call's words rather than a reading of them:
    text holding a letter of a non-Latin script, or the call's language in Latin letters
    (`reads_as_romanised`: "repu udayam vastanu", the form a code-mixed transcript is in).
    "Expense tracking" read from a Telugu line shares no word with it and is still right; a
    Telugu sentence, or a romanised one, that shares none is a line nobody said on that
    turn."""
    if not isinstance(value, str):
        return False
    return any(ord(c) >= _NON_LATIN_FROM and c.isalpha() for c in value) or reads_as_romanised(
        value
    )


def said_on(value: Any, text: str) -> bool:
    """Whether a quoted value is found in a turn's words: one content word in common, compared
    casefolded and split so Indic vowel signs stay inside their word (`content_words`), or,
    for a value of short words only, the whole value inside the turn."""
    if not isinstance(value, str):
        return False
    wanted = content_words(value)
    if wanted:
        return bool(wanted & content_words(text))
    needle = _normalize(value).strip(" .,?!")
    return bool(needle) and needle in _normalize(text)


def _language_names() -> dict[str, tuple[str, ...]]:
    """Each language's names, casefolded: English ("Telugu", "English" for "English
    (India)") and its own ("తెలుగు")."""
    out: dict[str, tuple[str, ...]] = {}
    for lang in LANGUAGES.values():
        english = lang.english_name.casefold()
        out[lang.id] = tuple(
            dict.fromkeys((english, english.split("(")[0].strip(), lang.endonym.casefold()))
        )
    return out


_LANGUAGE_NAMES: Final = _language_names()


def _names_in(name: str, text: str) -> bool:
    """Whether casefolded `text` holds `name` as the start of a word: an Indian language joins
    its endings on ("Telugulo", "తెలుగులో")."""
    if name.isascii():
        return re.search(rf"(?<![a-z]){re.escape(name)}", text) is not None
    return name in text


def languages_named(value: Any) -> frozenset[str]:
    """The languages a captured value is ("Telugu", "Telugu and English"): every word of it
    that says anything is a language's name. A sentence that mentions one ("talks in Telugu
    about the app") is not a language value, so it is empty."""
    if not isinstance(value, str):
        return frozenset()
    words = content_words(value)
    found = {lang for lang, names in _LANGUAGE_NAMES.items() for word in words if word in names}
    known = {n for lang in found for n in _LANGUAGE_NAMES[lang]}
    return frozenset(found) if words and words <= known else frozenset()


def needs_its_line(value: Any) -> bool:
    """Whether a suggested marker for `value` may sit only on a caller line that says it: a
    quote of the call's words (`quotes_the_call`), or a language, which the model reads from
    how the whole call was spoken and so pinned on "Hello." (28 Nov 2026). Any other reading
    ("Expense tracking" from a Telugu line) may share no word with its line and still be
    right."""
    return quotes_the_call(value) or bool(languages_named(value))


def stated_on(value: Any, text: str) -> bool:
    """Whether a line says `value`: a language by any of its names, in any script, else
    `said_on`."""
    langs = languages_named(value)
    if langs:
        said = text.casefold()
        return any(_names_in(n, said) for lang in langs for n in _LANGUAGE_NAMES[lang])
    return said_on(value, text)


def _affirms(value: Any) -> bool:
    return value is True or (isinstance(value, str) and _normalize(value) in _YES_WORDS)


def anchor_of(value: Any, turns: Sequence[Turn]) -> int | None:
    """`anchor_turn`'s `start_ms`, or None."""
    turn = anchor_turn(value, turns)
    return turn.start_ms if turn is not None else None


def moment(
    *,
    turn: Turn,
    kind: MomentKind,
    label: str,
    source: MomentSource,
    importance: int,
    label_redacted: str | None = None,
    field: str | None = None,
) -> dict[str, Any]:
    """One marker, in the shape the column stores.

    `label_redacted` defaults to `label` because a derived or field label carries no value.
    Every marker has every key, so the read path never asks which kind it holds.
    """
    if turn.start_ms is None:
        raise ValueError("a moment needs a turn with a time")
    return {
        "at_ms": turn.start_ms,
        "turn_idx": turn.idx,
        "kind": kind,
        "category": MOMENT_KINDS[kind][0],
        "label": label,
        "label_redacted": label if label_redacted is None else label_redacted,
        "source": source,
        "precision": _precision(turn),
        "importance": importance,
        "field": field,
    }


def _field_label(key: str, field_labels: dict[str, str]) -> str:
    """The owner's sentence for a detail the caller gave ("Gave their phone type"), by the
    client's label; a blank label falls back to the key in words."""
    name = " ".join((field_labels.get(key) or "").split())
    return field_said(name or key.replace("_", " ").capitalize())


def derive_moments(
    *,
    turns: Sequence[Turn],
    extraction: dict[str, Any],
    field_labels: dict[str, str],
    opt_out_turn_idx: int | None = None,
    unheard: Collection[int] = (),
    claimed_not_done_turn_idx: int | None = None,
) -> list[dict[str, Any]]:
    """The markers provable from what the pipeline already has, in time order.

    `field_labels` maps an extraction key to the client's own label, so a marker reads
    "Gave their appointment slot", not "appointment_slot captured". `unheard` holds the
    agent turns the caller probably spoke over (`calevate_shared.cut_off`): no marker is
    placed on one, because what the caller may not have heard is not a moment of the call.

    A captured field anchors only on a CALLER turn. The agent often says the value first
    ("Kondapur or Gachibowli?"), and the earliest match would then put the marker on the
    question rather than on the answer that gave it.
    """
    out: list[dict[str, Any]] = []
    heard = [turn for turn in turns if turn.idx not in unheard]
    said_by_caller = [turn for turn in heard if turn.speaker == "caller"]
    for key, value in extraction.items():
        if whole_call_detail(key, field_labels.get(key) or ""):
            continue
        turn = anchor_turn(value, said_by_caller)
        if turn is None:
            continue
        out.append(
            moment(
                turn=turn,
                kind="field_captured",
                label=_field_label(key, field_labels),
                source="derived",
                importance=2,
                field=key,
            )
        )

    if opt_out_turn_idx is not None:
        # A compliance fact rather than a convenience: `consent_ledger` stores the matched
        # words but no place in the audio, and a reviewer asked why a number stopped being
        # dialled needs to hear the sentence.
        spoken = next((t for t in turns if t.idx == opt_out_turn_idx), None)
        if spoken is not None and spoken.start_ms is not None:
            out.append(
                moment(
                    turn=spoken,
                    kind="opt_out",
                    label=MOMENT_KINDS["opt_out"][1],
                    source="derived",
                    importance=3,
                )
            )

    if claimed_not_done_turn_idx is not None:
        # The agent told the caller something was done (an order noted, details saved)
        # that no action of the call did (D-749): the owner must follow it up or the
        # caller waits for something nobody started.
        claim = next((t for t in heard if t.idx == claimed_not_done_turn_idx), None)
        if claim is not None and claim.start_ms is not None:
            out.append(
                moment(
                    turn=claim,
                    kind="claimed_not_done",
                    label=MOMENT_KINDS["claimed_not_done"][1],
                    source="derived",
                    importance=3,
                )
            )
    return sorted(out, key=lambda m: m["at_ms"])


def prompt_line_turns(turns: Sequence[Any]) -> list[Any]:
    """The turn behind each line the extraction prompt numbers, 1-based line n at [n - 1].

    Mirrors `pipeline._persist_transcript` (one `speaker: text` line per turn with words)
    and `calevate_shared.extraction.numbered_lines` (non-blank physical lines), so a turn
    whose text holds a newline owns every line it spans.
    """
    out: list[Any] = []
    for turn in turns:
        if not turn.text.strip():
            continue
        rendered = f"{turn.speaker}: {turn.text}"
        out.extend(turn for line in rendered.split("\n") if line.strip())
    return out


def model_moments(
    candidates: Sequence[MomentCandidate],
    *,
    line_turns: Sequence[Turn],
    field_labels: dict[str, str],
    redact: Callable[[str], str],
    captured: Collection[str],
    unheard: Collection[int] = (),
    values: Mapping[str, Any] | None = None,
    denies: Callable[[str], bool] | None = None,
) -> list[dict[str, Any]]:
    """The model's suggestions, placed on their turns. Unplaceable ones are dropped.

    A line out of range or a turn with no time cannot be shown on the recording. A
    `field_captured` label is OURS, from the client's field label; any other label is the
    model's raw wording plus its redacted form (`redact`), falling back to the kind's plain
    label when the model wrote none.

    `captured` is the keys the final reading holds a value for. A `field_captured`
    suggestion is kept only for one of them and only on a caller turn (`field_backed`).

    `values` is the final reading, which a `field_captured` line is checked against
    (`_checked_field_turn`); `denies` says whether a caller line refuses or negates, so a
    "yes" is never pinned on one.
    """
    out: list[dict[str, Any]] = []
    caller_lines = _unique_turns(
        t for t in line_turns if t.speaker == "caller" and t.idx not in unheard
    )
    for candidate in candidates:
        if not 1 <= candidate.line <= len(line_turns):
            continue
        turn = line_turns[candidate.line - 1]
        if candidate.kind == "field_captured" and candidate.field and values is not None:
            checked = _checked_field_turn(
                turn, values.get(candidate.field), caller_lines, denies=denies
            )
            if checked is None:
                continue
            turn = checked
        if turn.start_ms is None or turn.idx in unheard:
            continue
        if candidate.kind in CALLER_ONLY_KINDS and turn.speaker != "caller":
            # What the caller said or felt, pinned on the agent's line, is the agent's own
            # offer or question read as the caller's answer.
            continue
        if candidate.kind == "field_captured" and candidate.field:
            label = _field_label(candidate.field, field_labels)
            redacted = label
        else:
            label = " ".join(candidate.label.split()) or MOMENT_KINDS[candidate.kind][1]
            redacted = redact(label)
            if not redacted.strip():
                # Redaction can leave nothing of a label that was all number or name; the
                # kind's own words say the same moment without the caller's data.
                redacted = MOMENT_KINDS[candidate.kind][1]
        out.append(
            moment(
                turn=turn,
                kind=candidate.kind,
                label=label,
                label_redacted=redacted,
                source="model",
                importance=candidate.importance,
                field=candidate.field,
            )
        )
    caller_turns = {t.idx for t in line_turns if t.speaker == "caller"}
    backed: list[dict[str, Any]] = field_backed(out, captured=captured, caller_turns=caller_turns)
    return backed


def _unique_turns(turns: Iterable[Turn]) -> list[Turn]:
    seen: set[int] = set()
    out: list[Turn] = []
    for turn in turns:
        if turn.idx not in seen:
            seen.add(turn.idx)
            out.append(turn)
    return out


def _checked_field_turn(
    turn: Turn,
    value: Any,
    caller_lines: Sequence[Turn],
    *,
    denies: Callable[[str], bool] | None,
) -> Turn | None:
    """The caller line a `field_captured` suggestion should sit on, or None to drop it.

    The model picks the line in the same answer as the value, and on a long call it picks
    the first line ABOUT the field: the caller's "I'm not using it" for a final "using it:
    yes", or a later unrelated line. What the code can check, it checks:

    - a text value moves to the caller line sharing the most of its words (the latest on a
      tie) when the line the model chose is the agent's or shares none and another shares
      some; with no line sharing any (a value written in other words) the model's line
      stands, and `field_backed` still drops it from an agent line;
    - a value that needs its own line (`needs_its_line`: a quote of the call's words, or a
      language) moves to the latest caller line that says it (`stated_on`), and is dropped
      when none does: the marker would pin on that turn what nobody said there;
    - a "yes" on a line that refuses or negates is dropped: that line said the opposite,
      and which later line settled it is not something a word match can tell.
    """
    if isinstance(value, str) and not _affirms(value):
        wanted = content_words(value)
        if wanted and (turn.speaker != "caller" or not wanted & content_words(turn.text)):
            better = supporting_turn(value, caller_lines)
            if better is not None:
                return better
        if needs_its_line(value) and not (turn.speaker == "caller" and stated_on(value, turn.text)):
            # A language named in its own script shares no word with its English name.
            return next(
                (t for t in reversed(caller_lines) if stated_on(value, t.text)),
                None,
            )
        return turn
    if _affirms(value) and denies is not None and turn.speaker == "caller" and denies(turn.text):
        return None
    return turn


def field_backed(
    stored: Any,
    *,
    captured: Collection[str],
    caller_turns: Collection[int] | None,
    values: Mapping[str, Any] | None = None,
    turn_texts: Mapping[int, str] | None = None,
) -> Any:
    """`stored` without any `field_captured` marker the reading does not back.

    The model suggests its moments in the same answer as the fields, and the two disagree:
    a field it flagged can come back null, be refused by validation, or be dropped as the
    agent's own name, and it can point at the agent's question instead of the caller's
    answer. Such a marker says "Location captured" beside "Not mentioned: Location". Kept:
    every other kind, and a field marker whose field `captured` holds, on a caller turn.

    A marker for a detail read from the whole call (`whole_call_detail`: a status, progress,
    an outcome) is dropped whatever its turn: no single line says it, and asking the model
    for the line that "settled" it still pinned "Installation Status" on "Android" (24 Nov
    2026). Judged by the field key and the stored label, so it needs no field list.
    `caller_turns=None` skips the turn check, for a reader that has no turns loaded; a
    stored marker with no `turn_idx` (written before it existed) is not turn-checked.

    With `values` (the reading) and `turn_texts` (each turn's RAW words, which a redacted
    name would no longer match), a suggested marker whose value needs its own line
    (`needs_its_line`: a quote of the call, or a language) is kept only on a turn that says it
    (`stated_on`); a derived one was found verbatim already. "Extra Details captured" sat on
    a caller line whose words were not the details' (27 Nov 2026), and "Language captured" on
    "Hello." (28 Nov 2026). Either missing skips this check.

    Applied where markers are written AND where they are read, so rows stored before this
    rule stop showing without a backfill. Anything that is not a list is returned as it is,
    for `_moments_out` to judge.
    """
    if not isinstance(stored, list):
        return stored
    kept: list[Any] = []
    for item in stored:
        if isinstance(item, dict) and item.get("kind") == "field_captured":
            if item.get("field") not in captured:
                continue
            if whole_call_detail(str(item.get("field") or ""), str(item.get("label") or "")):
                continue
            turn_idx = item.get("turn_idx")
            if caller_turns is not None and turn_idx is not None and turn_idx not in caller_turns:
                continue
            suggested = item.get("source") == "model"
            if (
                suggested
                and values is not None
                and turn_texts is not None
                and isinstance(turn_idx, int)
            ):
                value = values.get(str(item.get("field")))
                if needs_its_line(value) and not stated_on(value, turn_texts.get(turn_idx, "")):
                    continue
        kept.append(item)
    return kept


def _same_moment(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Two markers describing one thing: the same captured field, or the same kind on the
    same turn. Shown twice they read as two moments."""
    if a["kind"] != b["kind"]:
        return False
    if a["kind"] == "field_captured":
        return a.get("field") is not None and a.get("field") == b.get("field")
    return a.get("turn_idx") == b.get("turn_idx")


def merge_moments(
    derived: list[dict[str, Any]], model: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """One list in time order, at most `MAX_MOMENTS`, the most important kept.

    A model marker that repeats a derived one is dropped: the derived one is on a proven
    turn. When the cap bites, markers are ranked by importance, then derived before model
    (a provable turn beats a suggested one), then earlier first.
    """
    kept = list(derived)
    for candidate in model:
        if any(_same_moment(candidate, existing) for existing in kept):
            continue
        kept.append(candidate)
    ranked = sorted(
        kept,
        key=lambda m: (
            -int(m.get("importance") or 2),
            0 if m["source"] == "derived" else 1,
            m["at_ms"],
        ),
    )
    return sorted(ranked[:MAX_MOMENTS], key=lambda m: (m["at_ms"], m.get("turn_idx") or 0))


__all__ = [
    "ANSWER_WORDS",
    "CALLER_ONLY_KINDS",
    "MAX_MOMENTS",
    "MIN_ANCHOR_CHARS",
    "MomentKind",
    "MomentPrecision",
    "MomentSource",
    "Turn",
    "anchor_of",
    "anchor_turn",
    "content_words",
    "derive_moments",
    "field_backed",
    "languages_named",
    "merge_moments",
    "model_moments",
    "moment",
    "needs_its_line",
    "prompt_line_turns",
    "quotes_the_call",
    "said_on",
    "stated_on",
    "supporting_turn",
]
